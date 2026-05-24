"""
Generic social OAuth 2.0 routes — LinkedIn, Facebook (Meta), GitHub.

URL pattern:
  GET  /auth/social/{provider}/authorize   → start OAuth flow
  GET  /auth/social/{provider}/callback    → handle code exchange
  POST /auth/social/{provider}/link        → link to existing authenticated user
  POST /auth/social/{provider}/unlink      → remove provider link
"""
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query
from sqlalchemy.ext.asyncio import AsyncSession

from config import get_settings
from database import get_db_session
from services.social_auth_service import PROVIDERS, SocialAuthService
from services.token_service import TokenService

settings = get_settings()
router = APIRouter(prefix="/auth/social", tags=["social_oauth"])


def _validate_provider(provider: str) -> None:
    if provider not in PROVIDERS:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown provider '{provider}'. Supported: {', '.join(PROVIDERS)}",
        )


@router.get("/{provider}/authorize")
async def social_authorize(
    provider: str = Path(..., description="linkedin | facebook | github"),
    redirect_uri: Optional[str] = Query(default=None, description="Override default redirect URI"),
    org_id: Optional[UUID] = Query(default=None),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Start an OAuth 2.0 authorization flow for the given social provider.

    Returns the authorization_url (redirect the browser here) and a state
    token for CSRF protection.
    """
    _validate_provider(provider)

    auth_url, state, error = await SocialAuthService.generate_authorization_url(
        db=db,
        provider=provider,
        redirect_uri=redirect_uri,
        org_id=org_id,
    )
    if error:
        raise HTTPException(status_code=400, detail=error)

    return {"provider": provider, "authorization_url": auth_url, "state": state}


@router.get("/{provider}/callback")
async def social_callback(
    provider: str = Path(...),
    code: str = Query(...),
    state: str = Query(...),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Handle the OAuth callback for any configured social provider.

    Provisions the user if necessary and returns JWT tokens.
    """
    _validate_provider(provider)

    user_info, session, error = await SocialAuthService.exchange_code(db, provider, code, state)
    if error:
        raise HTTPException(status_code=401, detail=error)

    org_id = session.org_id if session else None

    user, error = await SocialAuthService.get_or_create_user(
        db=db,
        provider=provider,
        provider_user_id=user_info["id"],
        email=user_info.get("email"),
        name=user_info.get("name"),
        picture=user_info.get("picture"),
        org_id=org_id,
    )
    if error:
        raise HTTPException(status_code=400, detail=error)

    if user.is_blocked:
        raise HTTPException(status_code=403, detail="Account is blocked")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is inactive")

    access_token, refresh_token, error = await SocialAuthService.create_tokens(db, user)
    if error:
        raise HTTPException(status_code=500, detail=error)

    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        "provider": provider,
        "user_id": str(user.id),
        "email": user.email,
        "name": user_info.get("name"),
        "organization_id": str(org_id) if org_id else None,
    }


@router.post("/{provider}/link")
async def link_social(
    provider: str = Path(...),
    code: str = Query(..., description="Authorization code from provider"),
    state: str = Query(..., description="State token from /authorize"),
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Link a social provider account to the currently authenticated user.

    Flow: call GET /authorize first (without auth header — just to get state),
    redirect user to provider, provider sends code+state to callback endpoint,
    then POST here with that code+state plus the user's Bearer token.
    """
    _validate_provider(provider)

    token = TokenService.get_token_from_header(authorization)
    if not token:
        raise HTTPException(status_code=401, detail="Invalid authorization header")
    payload = TokenService.verify_access_token(token)
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    user_id = UUID(payload["sub"])

    user_info, _session, error = await SocialAuthService.exchange_code(db, provider, code, state)
    if error:
        raise HTTPException(status_code=401, detail=error)

    ok, error = await SocialAuthService.link_provider(db, user_id, provider, user_info["id"])
    if not ok:
        raise HTTPException(status_code=400, detail=error)

    return {
        "message": f"{provider.capitalize()} account linked successfully",
        "email": user_info.get("email"),
    }


@router.post("/{provider}/unlink")
async def unlink_social(
    provider: str = Path(...),
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """Remove a social provider link from the authenticated user."""
    _validate_provider(provider)

    token = TokenService.get_token_from_header(authorization)
    if not token:
        raise HTTPException(status_code=401, detail="Invalid authorization header")
    payload = TokenService.verify_access_token(token)
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    user_id = UUID(payload["sub"])

    ok, error = await SocialAuthService.unlink_provider(db, user_id, provider)
    if not ok:
        raise HTTPException(status_code=400, detail=error)

    return {"message": f"{provider.capitalize()} account unlinked successfully"}
