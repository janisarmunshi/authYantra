"""
Generic social OAuth 2.0 service — pluggable provider config.

Supported providers: linkedin, facebook (Meta), github, and any future
provider that follows the standard authorization-code + userinfo pattern.
Google uses its own dedicated service (google_auth_service.py) because it
supports PKCE natively; the providers here use a plain state token.
"""
import secrets
from datetime import datetime, timedelta
from typing import Any, Dict, Optional, Tuple
from urllib.parse import quote
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from config import get_settings
from models import RefreshToken, SocialOAuthSession, User
from services.token_service import TokenService
from services.user_service import UserService

settings = get_settings()


# ---------------------------------------------------------------------------
# Provider definitions
# ---------------------------------------------------------------------------

PROVIDERS: Dict[str, Dict[str, Any]] = {
    "linkedin": {
        "auth_url": "https://www.linkedin.com/oauth/v2/authorization",
        "token_url": "https://www.linkedin.com/oauth/v2/accessToken",
        "userinfo_url": "https://api.linkedin.com/v2/userinfo",  # OIDC endpoint (scope: openid profile email)
        "scopes": "openid profile email",
        "client_id_setting": "LINKEDIN_CLIENT_ID",
        "client_secret_setting": "LINKEDIN_CLIENT_SECRET",
        "redirect_uri_setting": "LINKEDIN_REDIRECT_URI",
        "id_field": "sub",
        "email_field": "email",
        "name_field": "name",
        "picture_field": "picture",
    },
    "facebook": {
        "auth_url": "https://www.facebook.com/v20.0/dialog/oauth",
        "token_url": "https://graph.facebook.com/v20.0/oauth/access_token",
        "userinfo_url": "https://graph.facebook.com/me?fields=id,name,email,picture.type(large)",
        "scopes": "email public_profile",
        "client_id_setting": "FACEBOOK_CLIENT_ID",
        "client_secret_setting": "FACEBOOK_CLIENT_SECRET",
        "redirect_uri_setting": "FACEBOOK_REDIRECT_URI",
        "id_field": "id",
        "email_field": "email",
        "name_field": "name",
        "picture_field": None,  # nested under picture.data.url
    },
    "github": {
        "auth_url": "https://github.com/login/oauth/authorize",
        "token_url": "https://github.com/login/oauth/access_token",
        "userinfo_url": "https://api.github.com/user",
        "scopes": "user:email read:user",
        "client_id_setting": "GITHUB_CLIENT_ID",
        "client_secret_setting": "GITHUB_CLIENT_SECRET",
        "redirect_uri_setting": "GITHUB_REDIRECT_URI",
        "id_field": "id",
        "email_field": "email",
        "name_field": "name",
        "picture_field": "avatar_url",
    },
}


def _provider_credentials(provider: str) -> Tuple[str, str, str]:
    """Return (client_id, client_secret, redirect_uri) from settings."""
    cfg = PROVIDERS[provider]
    client_id = getattr(settings, cfg["client_id_setting"], "")
    client_secret = getattr(settings, cfg["client_secret_setting"], "")
    redirect_uri = getattr(settings, cfg["redirect_uri_setting"], "")
    return client_id, client_secret, redirect_uri


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class SocialAuthService:

    @staticmethod
    def supported_providers() -> list[str]:
        return list(PROVIDERS.keys())

    # ── Authorization URL ─────────────────────────────────────────────────────

    @staticmethod
    async def generate_authorization_url(
        db: AsyncSession,
        provider: str,
        redirect_uri: Optional[str] = None,
        org_id: Optional[UUID] = None,
        link_user_id: Optional[UUID] = None,
    ) -> Tuple[Optional[str], Optional[str], Optional[str]]:
        """
        Build the provider's authorization URL and persist a state token.
        Returns (authorization_url, state, error).
        """
        if provider not in PROVIDERS:
            return None, None, f"Unknown provider: {provider}"

        cfg = PROVIDERS[provider]
        client_id, _, provider_redirect_uri = _provider_credentials(provider)
        if not client_id:
            return None, None, f"{provider} OAuth is not configured ({cfg['client_id_setting']} missing)"

        effective_redirect_uri = redirect_uri or provider_redirect_uri
        state = secrets.token_urlsafe(32)
        expires_at = datetime.utcnow() + timedelta(seconds=settings.OAUTH_STATE_EXPIRY)

        session = SocialOAuthSession(
            provider=provider,
            state=state,
            redirect_uri=effective_redirect_uri,
            org_id=org_id,
            user_id=link_user_id,
            expires_at=expires_at,
        )
        db.add(session)
        try:
            await db.commit()
        except Exception as exc:
            await db.rollback()
            return None, None, f"Failed to store OAuth session: {exc}"

        auth_url = (
            f"{cfg['auth_url']}"
            f"?client_id={quote(client_id, safe='')}"
            f"&redirect_uri={quote(effective_redirect_uri, safe='')}"
            f"&response_type=code"
            f"&scope={quote(cfg['scopes'], safe='')}"
            f"&state={state}"
        )
        return auth_url, state, None

    # ── Code exchange ─────────────────────────────────────────────────────────

    @staticmethod
    async def exchange_code(
        db: AsyncSession,
        provider: str,
        code: str,
        state: str,
    ) -> Tuple[Optional[Dict[str, Any]], Optional["SocialOAuthSession"], Optional[str]]:
        """Exchange authorization code for user info."""
        if provider not in PROVIDERS:
            return None, None, f"Unknown provider: {provider}"

        result = await db.execute(
            select(SocialOAuthSession).where(
                SocialOAuthSession.state == state,
                SocialOAuthSession.provider == provider,
            )
        )
        session = result.scalar_one_or_none()

        if not session:
            return None, None, "Invalid or expired state"
        if session.expires_at < datetime.utcnow():
            await db.delete(session)
            await db.commit()
            return None, None, "OAuth state has expired"

        cfg = PROVIDERS[provider]
        client_id, client_secret, _ = _provider_credentials(provider)

        # Token exchange (GitHub requires Accept: application/json)
        headers = {"Accept": "application/json"}
        async with httpx.AsyncClient() as client:
            token_resp = await client.post(
                cfg["token_url"],
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "code": code,
                    "redirect_uri": session.redirect_uri,
                    "grant_type": "authorization_code",
                },
                headers=headers,
                timeout=10,
            )

        if token_resp.status_code != 200:
            return None, None, f"{provider} token exchange failed: {token_resp.text}"

        tokens = token_resp.json()
        access_token = tokens.get("access_token")
        if not access_token:
            return None, None, f"No access_token in {provider} response"

        user_info_raw = await SocialAuthService._get_userinfo(provider, access_token)
        if not user_info_raw:
            return None, None, f"Failed to retrieve user info from {provider}"

        # Normalize to standard shape
        user_info = SocialAuthService._normalize_userinfo(provider, user_info_raw)

        await db.delete(session)
        await db.commit()
        return user_info, session, None

    @staticmethod
    async def _get_userinfo(provider: str, access_token: str) -> Optional[Dict[str, Any]]:
        cfg = PROVIDERS[provider]
        try:
            async with httpx.AsyncClient() as client:
                resp = await client.get(
                    cfg["userinfo_url"],
                    headers={
                        "Authorization": f"Bearer {access_token}",
                        "Accept": "application/json",
                    },
                    timeout=10,
                )
            if resp.status_code == 200:
                return resp.json()
        except Exception:
            pass
        return None

    @staticmethod
    def _normalize_userinfo(provider: str, raw: Dict[str, Any]) -> Dict[str, Any]:
        """Map provider-specific fields to a standard dict."""
        cfg = PROVIDERS[provider]
        picture = None
        if cfg["picture_field"]:
            picture = raw.get(cfg["picture_field"])
        elif provider == "facebook":
            # Facebook nests picture: {"data": {"url": "..."}}
            picture = (raw.get("picture") or {}).get("data", {}).get("url")

        # GitHub may not include email directly; caller should handle None
        return {
            "provider": provider,
            "id": str(raw.get(cfg["id_field"], "")),
            "email": raw.get(cfg["email_field"]),
            "name": raw.get(cfg["name_field"]),
            "picture": picture,
        }

    # ── User provisioning ─────────────────────────────────────────────────────

    @staticmethod
    async def get_or_create_user(
        db: AsyncSession,
        provider: str,
        provider_user_id: str,
        email: Optional[str],
        name: Optional[str] = None,
        picture: Optional[str] = None,
        org_id: Optional[UUID] = None,
    ) -> Tuple[Optional[User], Optional[str]]:
        """
        Find or create a user for the given provider identity.
        Social provider IDs are stored in `social_connections` table.
        Falls back to email matching if no existing connection exists.
        """
        from models import SocialConnection

        # 1. Existing social connection
        result = await db.execute(
            select(SocialConnection).where(
                SocialConnection.provider == provider,
                SocialConnection.provider_user_id == provider_user_id,
            )
        )
        conn = result.scalar_one_or_none()
        if conn:
            result = await db.execute(select(User).where(User.id == conn.user_id))
            return result.scalar_one_or_none(), None

        # 2. Email match
        if email:
            result = await db.execute(select(User).where(User.email == email))
            user = result.scalar_one_or_none()
            if user:
                await SocialAuthService._create_social_connection(db, user.id, provider, provider_user_id)
                return user, None

        if not email:
            return None, f"{provider} did not return an email address — cannot provision user"

        # 3. Create new user
        username = (name or email.split("@")[0]).replace(" ", "_").lower()
        new_user = User(
            email=email,
            username=username,
            display_name=name,
            avatar_url=picture,
            email_verified=True,
            is_active=True,
            organization_id=org_id,
        )
        db.add(new_user)
        try:
            await db.flush()  # get new_user.id before creating connection
            await SocialAuthService._create_social_connection(db, new_user.id, provider, provider_user_id)
            await db.commit()
            await db.refresh(new_user)
            return new_user, None
        except Exception as exc:
            await db.rollback()
            return None, f"User provisioning failed: {exc}"

    @staticmethod
    async def _create_social_connection(
        db: AsyncSession,
        user_id: UUID,
        provider: str,
        provider_user_id: str,
    ) -> None:
        from models import SocialConnection
        db.add(SocialConnection(
            user_id=user_id,
            provider=provider,
            provider_user_id=provider_user_id,
        ))
        # Caller commits

    # ── Token creation ────────────────────────────────────────────────────────

    @staticmethod
    async def create_tokens(
        db: AsyncSession,
        user: User,
    ) -> Tuple[Optional[str], Optional[str], Optional[str]]:
        from services.token_issuance import assert_user_may_get_tokens  # local: avoid cycles
        assert_user_may_get_tokens(user)  # never mint for deactivated/blocked users (R32/R35)
        try:
            roles = await UserService.get_user_roles(db, user.id)
            access_token = TokenService.create_access_token(user.id, user.organization_id, roles)
            refresh_token = TokenService.create_refresh_token(user.id, user.organization_id)
            token_hash = TokenService.hash_token(refresh_token)
            expires_at = datetime.utcnow() + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
            db.add(RefreshToken(user_id=user.id, token_hash=token_hash, expires_at=expires_at))
            await db.commit()
            return access_token, refresh_token, None
        except Exception as exc:
            await db.rollback()
            return None, None, f"Token creation failed: {exc}"

    # ── Link / unlink ─────────────────────────────────────────────────────────

    @staticmethod
    async def link_provider(
        db: AsyncSession,
        user_id: UUID,
        provider: str,
        provider_user_id: str,
    ) -> Tuple[bool, Optional[str]]:
        from models import SocialConnection
        # Collision check
        result = await db.execute(
            select(SocialConnection).where(
                SocialConnection.provider == provider,
                SocialConnection.provider_user_id == provider_user_id,
                SocialConnection.user_id != user_id,
            )
        )
        if result.scalar_one_or_none():
            return False, f"This {provider} account is already linked to another user"

        # Already linked?
        result = await db.execute(
            select(SocialConnection).where(
                SocialConnection.provider == provider,
                SocialConnection.user_id == user_id,
            )
        )
        if result.scalar_one_or_none():
            return False, f"A {provider} account is already linked to your profile"

        await SocialAuthService._create_social_connection(db, user_id, provider, provider_user_id)
        try:
            await db.commit()
            return True, None
        except Exception as exc:
            await db.rollback()
            return False, f"Failed to link {provider}: {exc}"

    @staticmethod
    async def unlink_provider(
        db: AsyncSession,
        user_id: UUID,
        provider: str,
    ) -> Tuple[bool, Optional[str]]:
        from models import SocialConnection

        result = await db.execute(
            select(SocialConnection).where(
                SocialConnection.user_id == user_id,
                SocialConnection.provider == provider,
            )
        )
        conn = result.scalar_one_or_none()
        if not conn:
            return False, f"No {provider} account linked"

        # Safety check — ensure another login method exists
        user_result = await db.execute(select(User).where(User.id == user_id))
        user = user_result.scalar_one_or_none()
        if user and not user.password_hash and not user.entra_id and not user.google_id:
            # Count remaining social connections
            cnt_result = await db.execute(
                select(SocialConnection).where(SocialConnection.user_id == user_id)
            )
            if len(cnt_result.scalars().all()) <= 1:
                return False, "Cannot unlink — no other login method is configured"

        await db.delete(conn)
        try:
            await db.commit()
            return True, None
        except Exception as exc:
            await db.rollback()
            return False, f"Failed to unlink {provider}: {exc}"
