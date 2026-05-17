from functools import lru_cache
from urllib.parse import quote_plus
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── Application ────────────────────────────────────────────────────────────
    APP_NAME: str = "authYantra"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = False
    ENV: str = "development"

    # ── Database ───────────────────────────────────────────────────────────────
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_USER: str = "postgres"
    POSTGRES_PASSWORD: str = "postgres"
    POSTGRES_DB: str = "authYantra"

    @property
    def DATABASE_URL(self) -> str:
        return (
            f"postgresql+asyncpg://{self.POSTGRES_USER}:{quote_plus(self.POSTGRES_PASSWORD)}"
            f"@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
        )

    # ── JWT ────────────────────────────────────────────────────────────────────
    JWT_SECRET_KEY: str = "change-me-in-production-must-be-at-least-32-chars"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # ── Encryption (Fernet — field-level secrets) ──────────────────────────────
    ENCRYPTION_KEY: str = "change-me-in-production-32-chars-key"

    # ── Rate Limiting ──────────────────────────────────────────────────────────
    RATE_LIMIT_REQUESTS: int = 100
    RATE_LIMIT_PERIOD: int = 60
    LOGIN_RATE_LIMIT: int = 5

    # ── Microsoft Entra ID ────────────────────────────────────────────────────
    ENTRA_ID_TENANT_ID: str = ""
    ENTRA_ID_CLIENT_ID: str = ""
    ENTRA_ID_CLIENT_SECRET: str = ""
    ENTRA_ID_AUTHORITY: str = "https://login.microsoftonline.com"

    # ── Email / SMTP ───────────────────────────────────────────────────────────
    SMTP_HOST: str = "smtpout.secureserver.net"
    SMTP_PORT: int = 465
    SMTP_USE_SSL: bool = True
    SMTP_USE_TLS: bool = False
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: str = ""
    EMAIL_FROM: str = "noreply@authyantra.app"
    EMAIL_FROM_NAME: str = "authYantra"

    # ── Frontend & CORS ────────────────────────────────────────────────────────
    # FRONTEND_URL: the authYantra UI (Vite dev: 5173, prod: your domain)
    FRONTEND_URL: str = "http://localhost:5173"
    # CORS_ORIGINS: comma-separated list of allowed origins.
    # In production, set explicitly — never use "*".
    CORS_ORIGINS: str = "http://localhost:5173,http://localhost:3000"

    @property
    def CORS_ORIGINS_LIST(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    # ── Password Reset ─────────────────────────────────────────────────────────
    PASSWORD_RESET_EXPIRE_MINUTES: int = 60


@lru_cache()
def get_settings() -> Settings:
    return Settings()
