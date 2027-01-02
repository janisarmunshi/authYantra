from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from contextlib import asynccontextmanager
from pathlib import Path
from sqlalchemy import text
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
import asyncio
import logging

from config import check_production_secrets, get_settings
from middleware import (
    TenantIsolationMiddleware,
    ErrorHandlerMiddleware,
    RequestIDMiddleware,
    configure_json_logging,
)
from routes import auth, health, entra_id, roles, organizations
from routes import app_roles
from routes import platform_announcements
from routes import oauth, mfa, admin, permissions, catalogs, google_auth, social_auth, api_keys, webhooks
from services.rate_limiter import limiter
from database import async_engine
from models import Base

settings = get_settings()
check_production_secrets(settings)  # also at import: a worker must not serve one request with them

# Switch to structured JSON logging immediately at import time
configure_json_logging(debug=settings.DEBUG)
logger = logging.getLogger(__name__)


async def _run_compat_migrations(conn):
    """
    Idempotent column additions for pre-007 schema.

    All changes from Phase 1 onwards are handled by Alembic migration 008.
    This function remains only for environments that have never run Alembic
    and still have the original schema from the very first deployment.
    Run `alembic upgrade head` to bring the DB fully up to date.
    """
    legacy = [
        # Pre-007: fix NOT NULL constraints
        "ALTER TABLE users ALTER COLUMN organization_id DROP NOT NULL",
        "ALTER TABLE password_reset_tokens ALTER COLUMN organization_id DROP NOT NULL",
        # Pre-007: column additions covered by migrations 001-007
        "ALTER TABLE organizations ADD COLUMN IF NOT EXISTS slug VARCHAR(255) UNIQUE",
        "ALTER TABLE organizations ADD COLUMN IF NOT EXISTS description TEXT",
        "ALTER TABLE organizations ADD COLUMN IF NOT EXISTS logo_url VARCHAR(500)",
        "ALTER TABLE organizations ADD COLUMN IF NOT EXISTS mfa_required BOOLEAN DEFAULT FALSE",
        "ALTER TABLE organizations ADD COLUMN IF NOT EXISTS allowed_email_domains JSON DEFAULT '[]'",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS email_verified BOOLEAN DEFAULT FALSE",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS display_name VARCHAR(255)",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS avatar_url VARCHAR(500)",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_locked BOOLEAN DEFAULT FALSE",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS failed_login_attempts INTEGER DEFAULT 0",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS locked_until TIMESTAMP",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS last_login_at TIMESTAMP",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS mfa_enabled BOOLEAN DEFAULT FALSE",
        "ALTER TABLE roles ADD COLUMN IF NOT EXISTS description VARCHAR(500)",
        "ALTER TABLE roles ADD COLUMN IF NOT EXISTS is_system BOOLEAN DEFAULT FALSE",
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
        "ALTER TABLE registered_endpoints ADD COLUMN IF NOT EXISTS application_id UUID REFERENCES registered_apps(id) ON DELETE CASCADE",
        "ALTER TABLE registered_endpoints ADD COLUMN IF NOT EXISTS name VARCHAR(255)",
        "ALTER TABLE registered_endpoints ADD COLUMN IF NOT EXISTS code VARCHAR(255)",
        "ALTER TABLE registered_endpoints ADD COLUMN IF NOT EXISTS method VARCHAR(10)",
        "ALTER TABLE registered_endpoints ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE",
    ]
    for sql in legacy:
        try:
            await conn.execute(text(sql))
        except Exception as e:
            logger.warning("Compat migration skipped (%s): %s", sql[:60], e)


async def _purge_deleted_accounts_hourly():
    """Erase accounts whose deletion grace period is over."""
    from database import AsyncSessionLocal
    from services import account_deletion

    while True:
        await asyncio.sleep(60)
        try:
            async with AsyncSessionLocal() as db:
                n = await account_deletion.purge_due(db)
            if n:
                logger.info("Erased %d account(s) after their deletion grace period", n)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Account purge failed; will retry")
        await asyncio.sleep(3600 - 60)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting authYantra IAM Service")
    check_production_secrets(settings)
    async with async_engine.begin() as conn:
        # Create all tables declared in models (new tables only; existing ones are no-ops)
        await conn.run_sync(Base.metadata.create_all)
        # Apply pre-007 compat shims for legacy deployments that haven't run Alembic
        await _run_compat_migrations(conn)
    purge_task = asyncio.create_task(_purge_deleted_accounts_hourly())
    yield
    purge_task.cancel()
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

# ── Prometheus metrics (/metrics) ────────────────────────────────────────────
try:
    from prometheus_fastapi_instrumentator import Instrumentator
    Instrumentator(
        should_group_status_codes=True,
        should_ignore_untemplated=True,
        should_respect_env_var=False,
        excluded_handlers=["/metrics", "/health"],
    ).instrument(app).expose(app, include_in_schema=False, tags=["monitoring"])
except ImportError:
    logger.warning("prometheus-fastapi-instrumentator not installed — /metrics unavailable")

# SlowAPI rate-limiter state — must be set before routes are called
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# ── Middleware (order matters: last added = outermost = runs first) ───────────
# TenantIsolation is innermost (added first)
app.add_middleware(TenantIsolationMiddleware)
# ErrorHandler wraps TenantIsolation
app.add_middleware(ErrorHandlerMiddleware)
# RequestID injects trace ID before ErrorHandler so errors also carry it
app.add_middleware(RequestIDMiddleware)
# CORS is outermost (added last) — guarantees headers on ALL responses,
# including 5xx error responses from ErrorHandlerMiddleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS_LIST,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# compress responses (the console's script is ~580 KB uncompressed)
from starlette.middleware.gzip import GZipMiddleware
app.add_middleware(GZipMiddleware, minimum_size=1024)

# ── Routers ──────────────────────────────────────────────────────────────────
app.include_router(auth.router)
app.include_router(health.router)
app.include_router(entra_id.router)
app.include_router(roles.router)
app.include_router(organizations.router)
app.include_router(app_roles.router)   # per-app role -> permission catalog
app.include_router(oauth.router)       # OAuth 2.0 / OIDC
app.include_router(mfa.router)         # MFA management
app.include_router(platform_announcements.router)  # Platform announcements (super users only)
app.include_router(platform_announcements.apps_router)
app.include_router(admin.router)       # Audit logs
app.include_router(permissions.router)  # Direct endpoint permissions
app.include_router(catalogs.router)    # Role & endpoint catalogs, per-org rate limits
app.include_router(google_auth.router)  # Google OAuth 2.0 social login
app.include_router(social_auth.router)  # LinkedIn / Facebook / GitHub OAuth
app.include_router(api_keys.router)    # API key rotation, scoping, usage
app.include_router(webhooks.router)    # Org webhook subscriptions + delivery log

# ── Static UI ────────────────────────────────────────────────────────────────
# Registered AFTER all API routers — Route("/{_path:path}") gets Match.FULL but
# runs last, so all specific API routes registered above still take priority.
#
# This approach avoids the Starlette Match.PARTIAL vs Match.FULL ordering bug:
#   - Mount("/assets") → Match.PARTIAL (overridden by catch-all Route)
#   - Instead: one Route checks if the path exists as a static file; if yes serve
#     it, otherwise fall back to index.html (SPA mode).
_STATIC_DIR = Path(__file__).parent / "static"

@app.get("/", include_in_schema=False)
async def root():
    index_file = _STATIC_DIR / "index.html"
    if index_file.is_file():
        return FileResponse(index_file, headers={"Cache-Control": "no-cache"})
    return {
        "name": settings.APP_NAME,
        "service": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "docs": "/docs",
        "health": "/health",
    }


if (_STATIC_DIR / "index.html").is_file():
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
            # built files carry a hash in their name, so they can be kept for a year
            if _path.startswith("assets/"):
                return FileResponse(requested, headers={"Cache-Control": "public, max-age=31536000, immutable"})
            return FileResponse(requested)

        # Unknown path → SPA fallback (always re-checked, so a new release is picked up)
        return FileResponse(_STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=settings.DEBUG)
