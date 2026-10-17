"""Google OAuth 2.0 authentication service — mirrors EntraIDService pattern."""
import base64
import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Any, Dict, Optional, Tuple
from urllib.parse import quote
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from config import get_settings
from models import GoogleOAuthSession, RefreshToken, User
from services.token_service import TokenService
from services.user_service import UserService

settings = get_settings()


class GoogleAuthService:

    # ── PKCE helpers ──────────────────────────────────────────────────────────

    @staticmethod
    def _generate_pkce_pair() -> Tuple[str, str]:
        code_verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
        digest = hashlib.sha256(code_verifier.encode()).digest()
        code_challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
        return code_verifier, code_challenge

    @staticmethod
    def _generate_state() -> str:
        return secrets.token_urlsafe(32)

    # ── Authorization URL ─────────────────────────────────────────────────────

    @staticmethod
    async def generate_authorization_url(
        db: AsyncSession,
        redirect_uri: str,
        org_id: Optional[UUID] = None,
        link_user_id: Optional[UUID] = None,
    ) -> Tuple[Optional[str], Optional[str], Optional[str]]:
        """
        Build the Google OAuth2 authorization URL (PKCE, S256).
        Returns (authorization_url, state, error).
        """
        if not settings.GOOGLE_CLIENT_ID:
            return None, None, "Google OAuth is not configured (GOOGLE_CLIENT_ID missing)"

        code_verifier, code_challenge = GoogleAuthService._generate_pkce_pair()
        state = GoogleAuthService._generate_state()
        expires_at = datetime.utcnow() + timedelta(seconds=settings.OAUTH_STATE_EXPIRY)

        session = GoogleOAuthSession(
            state=state,
            code_verifier=code_verifier,
            redirect_uri=redirect_uri,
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
            f"{settings.GOOGLE_AUTH_URL}"
            f"?client_id={quote(settings.GOOGLE_CLIENT_ID, safe='')}"
            f"&redirect_uri={quote(redirect_uri, safe='')}"
            f"&response_type=code"
            f"&scope={quote(settings.GOOGLE_SCOPES, safe='')}"
            f"&state={state}"
            f"&code_challenge={code_challenge}"
            f"&code_challenge_method=S256"
            f"&access_type=offline"
            f"&prompt=select_account"
        )
        return auth_url, state, None

    # ── Code exchange ─────────────────────────────────────────────────────────

    @staticmethod
    async def exchange_code(
        db: AsyncSession,
        code: str,
        state: str,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[GoogleOAuthSession], Optional[str]]:
        """
        Exchange authorization code for user info.
        Returns (user_info, session, error).
        """
        result = await db.execute(
            select(GoogleOAuthSession).where(GoogleOAuthSession.state == state)
        )
        session = result.scalar_one_or_none()

        if not session:
            return None, None, "Invalid or expired state"
        if session.expires_at < datetime.utcnow():
            await db.delete(session)
            await db.commit()
            return None, None, "OAuth state has expired"

        # Exchange code for tokens
        async with httpx.AsyncClient() as client:
            token_resp = await client.post(
                settings.GOOGLE_TOKEN_URL,
                data={
                    "client_id": settings.GOOGLE_CLIENT_ID,
                    "client_secret": settings.GOOGLE_CLIENT_SECRET,
                    "code": code,
                    "redirect_uri": session.redirect_uri,
                    "grant_type": "authorization_code",
                    "code_verifier": session.code_verifier,
                },
                timeout=10,
            )

        if token_resp.status_code != 200:
            error = token_resp.json().get("error_description", token_resp.text)
            return None, None, f"Google token exchange failed: {error}"

        tokens = token_resp.json()
        access_token = tokens.get("access_token")
        if not access_token:
            return None, None, "No access_token in Google response"

        user_info = await GoogleAuthService._get_userinfo(access_token)
        if not user_info:
            return None, None, "Failed to retrieve user info from Google"

        await db.delete(session)
        await db.commit()
        return user_info, session, None

    @staticmethod
    async def _get_userinfo(access_token: str) -> Optional[Dict[str, Any]]:
        try:
            async with httpx.AsyncClient() as client:
                resp = await client.get(
                    settings.GOOGLE_USERINFO_URL,
                    headers={"Authorization": f"Bearer {access_token}"},
                    timeout=10,
                )
            if resp.status_code == 200:
                data = resp.json()
                return {
                    "id": data.get("id"),
                    "email": data.get("email"),
                    "name": data.get("name"),
                    "picture": data.get("picture"),
                    "email_verified": data.get("verified_email", False),
                }
        except Exception:
            pass
        return None

    # ── User provisioning ─────────────────────────────────────────────────────

    @staticmethod
    async def get_or_create_google_user(
        db: AsyncSession,
        google_id: str,
        email: str,
        name: Optional[str] = None,
        picture: Optional[str] = None,
        org_id: Optional[UUID] = None,
    ) -> Tuple[Optional[User], Optional[str]]:
        """
        Find user by google_id; fall back to email match; create if new.
        Returns (user, error).
        """
        try:
            # 1. Match by google_id
            result = await db.execute(
                select(User).where(User.google_id == google_id)
            )
            user = result.scalar_one_or_none()
            if user:
                return user, None

            # 2. Match by email
            result = await db.execute(select(User).where(User.email == email))
            user = result.scalar_one_or_none()
            if user:
                user.google_id = google_id
                if picture and not user.avatar_url:
                    user.avatar_url = picture
                await db.commit()
                await db.refresh(user)
                return user, None

            # 3. Create new user
            username = (name or email.split("@")[0]).replace(" ", "_").lower()
            new_user = User(
                email=email,
                google_id=google_id,
                username=username,
                display_name=name,
                avatar_url=picture,
                email_verified=True,
                is_active=True,
                organization_id=org_id,
            )
            db.add(new_user)
            await db.commit()
            await db.refresh(new_user)
            return new_user, None

        except Exception as exc:
            await db.rollback()
            return None, f"User provisioning failed: {exc}"

    # ── Token creation ────────────────────────────────────────────────────────

    @staticmethod
    async def create_tokens(
        db: AsyncSession,
        user: User,
    ) -> Tuple[Optional[str], Optional[str], Optional[str]]:
        """Create JWT access + refresh tokens for a Google-authenticated user."""
        from services.token_issuance import assert_user_may_get_tokens  # local: avoid cycles
        assert_user_may_get_tokens(user)  # never mint for deactivated/blocked users (R32/R35)
        try:
            roles = await UserService.get_user_roles(db, user.id)
            access_token = TokenService.create_access_token(
                user.id, user.organization_id, roles
            )
            refresh_token = TokenService.create_refresh_token(
                user.id, user.organization_id
            )
            token_hash = TokenService.hash_token(refresh_token)
            expires_at = datetime.utcnow() + timedelta(
                days=settings.REFRESH_TOKEN_EXPIRE_DAYS
            )
            db.add(
                RefreshToken(
                    user_id=user.id,
                    token_hash=token_hash,
                    expires_at=expires_at,
                )
            )
            await db.commit()
            return access_token, refresh_token, None
        except Exception as exc:
            await db.rollback()
            return None, None, f"Token creation failed: {exc}"

    # ── Account linking ───────────────────────────────────────────────────────

    @staticmethod
    async def link_google_id(
        db: AsyncSession,
        user_id: UUID,
        google_id: str,
    ) -> Tuple[bool, Optional[str]]:
        """Attach a google_id to an existing user account."""
        # Check collision
        result = await db.execute(
            select(User).where(User.google_id == google_id, User.id != user_id)
        )
        if result.scalar_one_or_none():
            return False, "This Google account is already linked to another user"

        result = await db.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        if not user:
            return False, "User not found"

        user.google_id = google_id
        try:
            await db.commit()
            return True, None
        except Exception as exc:
            await db.rollback()
            return False, f"Failed to link Google account: {exc}"

    @staticmethod
    async def unlink_google_id(
        db: AsyncSession,
        user_id: UUID,
    ) -> Tuple[bool, Optional[str]]:
        """Remove google_id from a user account."""
        result = await db.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        if not user:
            return False, "User not found"
        if not user.google_id:
            return False, "Account is not linked to Google"
        # Ensure user still has a way to log in
        if not user.password_hash and not user.entra_id:
            return False, "Cannot unlink Google — no other login method is set"
        user.google_id = None
        try:
            await db.commit()
            return True, None
        except Exception as exc:
            await db.rollback()
            return False, f"Failed to unlink Google account: {exc}"
