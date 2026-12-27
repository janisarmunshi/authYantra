"""Token issuance for registered apps (audience = the app's client_id)."""
import calendar
from datetime import datetime, timedelta, timezone
from typing import Optional, Sequence
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from models import RefreshToken, RegisteredApp, User
from services.permission_service import PermissionService
from services.token_service import TokenService
from services.user_service import UserService


def assert_user_may_get_tokens(user: Optional[User]) -> None:
    """Refuse token issuance to a missing, deactivated or admin-blocked user (R32).

    A lockout after wrong passwords (``is_locked``) is deliberately NOT checked here: it is a brake on
    password and two-step-code guessing only, enforced on /auth/login and /auth/mfa-challenge. Refresh,
    Microsoft (Entra) sign-in, switching organisation and accepting an invite keep working, so someone
    typing wrong passwords for another person's email cannot sign them out everywhere (decided 2026-12-27).
    """
    if user is None or not user.is_active or user.is_blocked:
        raise HTTPException(status_code=403, detail="Account is deactivated or blocked")


def assert_session_still_open(user: Optional[User], issued_at) -> None:
    """Refuse an access token issued before the user's sessions were ended (a password change or "sign
    out everywhere"): it may live a few more minutes, but it can't start a new session or read the account.
    Tokens from the same second still pass, so a sign-in right after a change is never refused."""
    ended = getattr(user, "sessions_ended_at", None)
    if ended is None:
        return
    iat = int(issued_at.timestamp()) if hasattr(issued_at, "timestamp") else int(issued_at or 0)
    if iat < calendar.timegm(ended.utctimetuple()):
        raise HTTPException(status_code=401, detail="Sign in again")


def sessions_end_now() -> datetime:
    """The value to store in ``users.sessions_ended_at`` when every session ends."""
    return datetime.utcnow().replace(microsecond=0)


async def issue_app_tokens(
    db: AsyncSession,
    *,
    app: RegisteredApp,
    user: User,
    org_id: Optional[UUID],
    scopes: Optional[Sequence[str]] = None,
    auth_time: Optional[int] = None,
) -> dict:
    """Mint an access/refresh token pair for ``user`` acting in ``org_id`` on ``app``.

    Adds the app-bound ``RefreshToken`` row but never commits; the caller owns
    the transaction. ``scope`` is included in the result only when ``scopes`` is given.
    Raises 403 when the user is deactivated or blocked.
    """
    assert_user_may_get_tokens(user)
    roles = await UserService.get_user_roles(db, user.id)
    org_role, permissions, product_admin = await PermissionService.resolve(
        db, app_id=app.id, user_id=user.id, org_id=org_id
    )
    access_token = TokenService.create_access_token(
        user.id,
        org_id,
        roles,
        email=user.email,
        aud=app.client_id,
        name=user.display_name,
        picture=user.avatar_url,
        email_verified=bool(user.email_verified),
        org_role=org_role,
        permissions=permissions,
        product_admin=product_admin,
        expires_delta=timedelta(seconds=app.access_token_lifetime),
        auth_time=auth_time,
    )
    refresh_token = TokenService.create_refresh_token(user.id, org_id, aud=app.client_id)
    # RefreshToken.expires_at is a tz-naive UTC column.
    db.add(RefreshToken(
        user_id=user.id,
        app_id=app.id,
        token_hash=TokenService.hash_token(refresh_token),
        expires_at=datetime.now(timezone.utc).replace(tzinfo=None)
        + timedelta(seconds=app.refresh_token_lifetime),
    ))
    result = {
        "access_token": access_token,
        "token_type": "Bearer",
        "expires_in": app.access_token_lifetime,
        "refresh_token": refresh_token,
    }
    if scopes is not None:
        result["scope"] = " ".join(scopes)
    return result
