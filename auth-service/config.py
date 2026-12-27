from functools import lru_cache
from urllib.parse import quote_plus
from typing import Any, Optional
from pydantic import field_validator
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
    ENV: str = "production"  # a missing settings file must not mean a relaxed developer setup

    @field_validator("DEBUG", mode="before")
    @classmethod
    def parse_debug(cls, value: Any) -> Any:
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"release", "prod", "production"}:
                return False
            if normalized in {"debug", "dev", "development"}:
                return True
        return value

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
    # Legacy symmetric key — used when JWT_PRIVATE_KEY_B64 is not set (HS256 mode)
    JWT_SECRET_KEY: str = "change-me-in-production-must-be-at-least-32-chars"  # refused in production
    JWT_ALGORITHM: str = "HS256"   # overridden automatically to RS256 when keys are set
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # ── RS256 asymmetric keys (recommended for production) ────────────────────
    # Generate: openssl genrsa -out priv.pem 2048 && openssl rsa -in priv.pem -pubout -out pub.pem
    # Encode:   base64 -w0 priv.pem → JWT_PRIVATE_KEY_B64
    #           base64 -w0 pub.pem  → JWT_PUBLIC_KEY_B64
    # When both are set the service switches to RS256 automatically; HS256 is
    # kept as fallback so old tokens remain valid during a rolling deploy.
    JWT_PRIVATE_KEY_B64: str = ""   # base64-encoded RSA-2048 private key PEM
    JWT_PUBLIC_KEY_B64: str = ""    # base64-encoded RSA-2048 public key PEM
    JWT_KEY_ID: str = "v1"          # key ID embedded in token header for rotation

    @property
    def JWT_PRIVATE_KEY(self) -> str:
        if not self.JWT_PRIVATE_KEY_B64:
            return ""
        import base64 as _b64
        return _b64.b64decode(self.JWT_PRIVATE_KEY_B64).decode()

    @property
    def JWT_PUBLIC_KEY(self) -> str:
        if not self.JWT_PUBLIC_KEY_B64:
            return ""
        import base64 as _b64
        return _b64.b64decode(self.JWT_PUBLIC_KEY_B64).decode()

    @property
    def EFFECTIVE_JWT_ALGORITHM(self) -> str:
        return "RS256" if self.JWT_PRIVATE_KEY_B64 else self.JWT_ALGORITHM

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
    ENTRA_ID_RESPONSE_TYPE: str = "code"
    ENTRA_ID_RESPONSE_MODE: str = "query"
    ENTRA_ID_SCOPE: str = "openid profile email User.Read"

    # ── Google OAuth 2.0 ─────────────────────────────────────────────────────
    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""
    # Override this in .env to match the redirect URI registered in Google Cloud Console
    GOOGLE_REDIRECT_URI: str = "http://localhost:8000/auth/google/callback"
    GOOGLE_AUTH_URL: str = "https://accounts.google.com/o/oauth2/v2/auth"
    GOOGLE_TOKEN_URL: str = "https://oauth2.googleapis.com/token"
    GOOGLE_USERINFO_URL: str = "https://www.googleapis.com/oauth2/v2/userinfo"
    GOOGLE_SCOPES: str = "openid email profile"
    OAUTH_STATE_EXPIRY: int = 600  # 10 minutes

    # ── LinkedIn OAuth 2.0 ────────────────────────────────────────────────────
    LINKEDIN_CLIENT_ID: str = ""
    LINKEDIN_CLIENT_SECRET: str = ""
    LINKEDIN_REDIRECT_URI: str = "http://localhost:8000/auth/social/linkedin/callback"

    # ── Facebook / Meta OAuth 2.0 ─────────────────────────────────────────────
    FACEBOOK_CLIENT_ID: str = ""
    FACEBOOK_CLIENT_SECRET: str = ""
    FACEBOOK_REDIRECT_URI: str = "http://localhost:8000/auth/social/facebook/callback"

    # ── GitHub OAuth 2.0 ──────────────────────────────────────────────────────
    GITHUB_CLIENT_ID: str = ""
    GITHUB_CLIENT_SECRET: str = ""
    GITHUB_REDIRECT_URI: str = "http://localhost:8000/auth/social/github/callback"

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
    # ISSUER: the fixed `iss` claim on every token this service issues, and the
    # OIDC discovery `issuer`. Resource servers (WorthWise, docParse, ...) hardcode
    # this string and compare it exactly — keep it fixed, not derived per-request.
    ISSUER: str = "http://localhost:8000"

    # PLATFORM_ORG_ID: the organization whose `super_user` role makes a user a
    # platform super user (console admin on every org, `product_admin` in app
    # tokens). Unset means nobody is a super user (fail closed).
    PLATFORM_ORG_ID: Optional[str] = None
    # CORS_ORIGINS: comma-separated list of allowed origins.
    # In production, set explicitly — never use "*".
    CORS_ORIGINS: str = "http://localhost:5173,http://localhost:3000"

    @property
    def CORS_ORIGINS_LIST(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    # ── Database pool mode ────────────────────────────────────────────────────
    # "queue" = QueuePool (VPS, long-running service) | "null" = NullPool (PgBouncer/serverless)
    DB_POOL_MODE: str = "queue"

    # ── Password Reset ─────────────────────────────────────────────────────────
    PASSWORD_RESET_EXPIRE_MINUTES: int = 60


@lru_cache()
def get_settings() -> Settings:
    return Settings()


_BUILT_IN_JWT_SECRET = "change-me-in-production-must-be-at-least-32-chars"
_BUILT_IN_ENCRYPTION_KEY = "change-me-in-production-32-chars-key"


def check_production_secrets(settings: Settings) -> None:
    """Refuse to start outside development with the keys written in this file: anyone could read them
    and sign tokens or decrypt two-step secrets."""
    if settings.ENV.strip().lower() in {"development", "dev", "test"}:
        return
    if settings.ENCRYPTION_KEY == _BUILT_IN_ENCRYPTION_KEY:
        raise RuntimeError("ENCRYPTION_KEY is the built-in value; set your own in .env before starting")
    # also with RS256 keys: token checks still accept HS256 tokens signed with JWT_SECRET_KEY
    if settings.JWT_SECRET_KEY == _BUILT_IN_JWT_SECRET:
        raise RuntimeError("JWT_SECRET_KEY is the built-in value; set your own in .env before starting")
