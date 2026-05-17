from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from contextlib import asynccontextmanager
from pathlib import Path
from sqlalchemy import text
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from config import get_settings
from middleware import TenantIsolationMiddleware, ErrorHandlerMiddleware
from routes import auth, health, entra_id, roles, organizations
from routes import oauth, mfa, admin, permissions
from services.rate_limiter import limiter
from database import async_engine
from models import Base
import logging

settings = get_settings()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)

# Suppress SQLAlchemy query noise unless DEBUG is True
if not get_settings().DEBUG:
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)


async def _run_safe_migrations(conn):
    """
    Add new columns to existing tables without dropping data.
    Uses IF NOT EXISTS so it is idempotent — safe to run on every startup.
    """
    migrations = [
        # Fix old NOT NULL constraints — users/tokens start without an org
        "ALTER TABLE users ALTER COLUMN organization_id DROP NOT NULL",
        "ALTER TABLE password_reset_tokens ALTER COLUMN organization_id DROP NOT NULL",
        # organizations
        "ALTER TABLE organizations ADD COLUMN IF NOT EXISTS slug VARCHAR(255) UNIQUE",
        "ALTER TABLE organizations ADD COLUMN IF NOT EXISTS description TEXT",
        "ALTER TABLE organizations ADD COLUMN IF NOT EXISTS logo_url VARCHAR(500)",
        "ALTER TABLE organizations ADD COLUMN IF NOT EXISTS mfa_required BOOLEAN DEFAULT FALSE",
        "ALTER TABLE organizations ADD COLUMN IF NOT EXISTS allowed_email_domains JSON DEFAULT '[]'",
        # users
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS email_verified BOOLEAN DEFAULT FALSE",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS display_name VARCHAR(255)",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS avatar_url VARCHAR(500)",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_locked BOOLEAN DEFAULT FALSE",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS failed_login_attempts INTEGER DEFAULT 0",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS locked_until TIMESTAMP",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS last_login_at TIMESTAMP",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS mfa_enabled BOOLEAN DEFAULT FALSE",
        # roles
        "ALTER TABLE roles ADD COLUMN IF NOT EXISTS description VARCHAR(500)",
        "ALTER TABLE roles ADD COLUMN IF NOT EXISTS is_system BOOLEAN DEFAULT FALSE",
        # registered_apps
        "ALTER TABLE registered_apps ADD COLUMN IF NOT EXISTS client_id VARCHAR(255) UNIQUE",
        "ALTER TABLE registered_apps ADD COLUMN IF NOT EXISTS client_secret_hash VARCHAR(255)",
        "ALTER TABLE registered_apps ADD COLUMN IF NOT EXISTS allowed_scopes JSON DEFAULT '[]'",
        "ALTER TABLE registered_apps ADD COLUMN IF NOT EXISTS allowed_grant_types JSON DEFAULT '[]'",
        "ALTER TABLE registered_apps ADD COLUMN IF NOT EXISTS access_token_lifetime INTEGER DEFAULT 900",
        "ALTER TABLE registered_apps ADD COLUMN IF NOT EXISTS refresh_token_lifetime INTEGER DEFAULT 604800",
        "ALTER TABLE registered_apps ADD COLUMN IF NOT EXISTS is_confidential BOOLEAN DEFAULT TRUE",
        "ALTER TABLE registered_apps ADD COLUMN IF NOT EXISTS logo_url VARCHAR(500)",
        "ALTER TABLE registered_apps ADD COLUMN IF NOT EXISTS slug VARCHAR(255)",
        "ALTER TABLE registered_apps ADD COLUMN IF NOT EXISTS description TEXT",
        # registered_endpoints — application link + new metadata
        "ALTER TABLE registered_endpoints ADD COLUMN IF NOT EXISTS application_id UUID REFERENCES registered_apps(id) ON DELETE CASCADE",
        "ALTER TABLE registered_endpoints ADD COLUMN IF NOT EXISTS name VARCHAR(255)",
        "ALTER TABLE registered_endpoints ADD COLUMN IF NOT EXISTS code VARCHAR(255)",
        "ALTER TABLE registered_endpoints ADD COLUMN IF NOT EXISTS method VARCHAR(10)",
        "ALTER TABLE registered_endpoints ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE",
        # user_organizations — membership enhancements
        "ALTER TABLE user_organizations ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE NOT NULL",
        "ALTER TABLE user_organizations ADD COLUMN IF NOT EXISTS invited_by UUID REFERENCES users(id) ON DELETE SET NULL",
        "ALTER TABLE user_organizations ADD COLUMN IF NOT EXISTS invited_at TIMESTAMP",
        # org_invites — invite type
        "ALTER TABLE org_invites ADD COLUMN IF NOT EXISTS invite_type VARCHAR(20) DEFAULT 'membership'",
    ]
    for sql in migrations:
        try:
            await conn.execute(text(sql))
        except Exception as e:
            logger.warning("Migration skipped (%s): %s", sql[:60], e)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting authYantra IAM Service")
    async with async_engine.begin() as conn:
        # Create all new tables
        await conn.run_sync(Base.metadata.create_all)
        # Add new columns to existing tables
        await _run_safe_migrations(conn)
    yield
    logger.info("Shutting down authYantra IAM Service")
    await async_engine.dispose()


app = FastAPI(
    title="authYantra IAM",
    version="2.0.0",
    description=(
        "Multi-tenant Identity and Access Management service. "
        "Supports OAuth 2.0, OIDC, SAML, MFA, RBAC, and SSO."
    ),
    lifespan=lifespan,
)

# SlowAPI rate-limiter state — must be set before routes are called
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# ── Middleware (order matters: last added = outermost = runs first) ───────────
# TenantIsolation is innermost (added first)
app.add_middleware(TenantIsolationMiddleware)
# ErrorHandler wraps it
app.add_middleware(ErrorHandlerMiddleware)
# CORS is outermost (added last) — guarantees headers on ALL responses,
# including 5xx error responses from ErrorHandlerMiddleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS_LIST,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Routers ──────────────────────────────────────────────────────────────────
app.include_router(auth.router)
app.include_router(health.router)
app.include_router(entra_id.router)
app.include_router(roles.router)
app.include_router(organizations.router)
app.include_router(oauth.router)       # OAuth 2.0 / OIDC
app.include_router(mfa.router)         # MFA management
app.include_router(admin.router)       # Audit logs
app.include_router(permissions.router) # Direct endpoint permissions

# ── Static UI ────────────────────────────────────────────────────────────────
# Registered AFTER all API routers — Route("/{_path:path}") gets Match.FULL but
# runs last, so all specific API routes registered above still take priority.
#
# This approach avoids the Starlette Match.PARTIAL vs Match.FULL ordering bug:
#   - Mount("/assets") → Match.PARTIAL (overridden by catch-all Route)
#   - Instead: one Route checks if the path exists as a static file; if yes serve
#     it, otherwise fall back to index.html (SPA mode).
_STATIC_DIR = Path(__file__).parent / "static"

if _STATIC_DIR.exists():
    @app.get("/{_path:path}", include_in_schema=False)
    async def serve_spa(_path: str = ""):
        # Resolve the requested path inside the static directory
        requested = (_STATIC_DIR / _path).resolve()
        # Security: reject any path that escapes the static directory
        try:
            requested.relative_to(_STATIC_DIR.resolve())
        except ValueError:
            from fastapi.responses import Response
            return Response(status_code=403)

        if requested.is_file():
            return FileResponse(requested)

        # Unknown path → SPA fallback
        return FileResponse(_STATIC_DIR / "index.html")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=settings.DEBUG)
