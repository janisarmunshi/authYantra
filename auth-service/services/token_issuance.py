"""Token issuance for registered apps (audience = the app's client_id)."""
from datetime import datetime, timedelta, timezone
from typing import Optional, Sequence
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from models import RefreshToken, RegisteredApp, User
from services.permission_service import PermissionService
from services.token_service import TokenService
from services.user_service import UserService


async def issue_app_tokens(
    db: AsyncSession,
    *,
    app: RegisteredApp,
    user: User,
    org_id: Optional[UUID],
    scopes: Optional[Sequence[str]] = None,
) -> dict:
    """Mint an access/refresh token pair for ``user`` acting in ``org_id`` on ``app``.

    Adds the app-bound ``RefreshToken`` row but never commits; the caller owns
    the transaction. ``scope`` is included in the result only when ``scopes`` is given.
    """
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
