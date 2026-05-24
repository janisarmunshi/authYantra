from sqlalchemy.ext.asyncio import (
    AsyncSession,
    AsyncEngine,
    create_async_engine,
    async_sessionmaker,
)
from sqlalchemy.pool import AsyncAdaptedQueuePool, NullPool
from config import get_settings

settings = get_settings()

# ── Connection pool ───────────────────────────────────────────────────────────
# NullPool: no connection reuse — ideal for serverless / PgBouncer (external pooler).
# AsyncAdaptedQueuePool: persistent connections per worker — best for long-running
# VPS deployments where the service stays up.  Switch via DB_POOL_MODE env var.

_POOL_MODE = getattr(settings, "DB_POOL_MODE", "queue")  # "queue" | "null"

if _POOL_MODE == "null":
    _pool_kwargs: dict = {"poolclass": NullPool}
else:
    _pool_kwargs = {
        "poolclass": AsyncAdaptedQueuePool,
        "pool_size": 10,          # persistent connections kept open
        "max_overflow": 20,       # extra connections allowed under burst load
        "pool_timeout": 30,       # seconds to wait for a connection before error
        "pool_recycle": 1800,     # recycle connections after 30 min to avoid stale sockets
        "pool_pre_ping": True,    # verify connection liveness before use
    }

async_engine: AsyncEngine = create_async_engine(
    settings.DATABASE_URL,
    echo=settings.DEBUG,
    future=True,
    **_pool_kwargs,
)

AsyncSessionLocal = async_sessionmaker(
    async_engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)


async def get_db_session() -> AsyncSession:
    """FastAPI dependency — yields a session per request."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


async def get_db_session_raw():
    """Async generator for background tasks (outside FastAPI DI)."""
    async with AsyncSessionLocal() as session:
        yield session
