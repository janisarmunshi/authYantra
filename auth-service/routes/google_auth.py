"""Google OAuth 2.0 routes — authorize, callback, link/unlink."""
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from config import get_settings
from database import get_db_session
from services.google_auth_service import GoogleAuthService
from services.token_service import TokenService

settings = get_settings()
router = APIRouter(prefix="/auth/google", tags=["google_oauth"])


@router.get("/authorize")
async def google_authorize(
    redirect_uri: str = Query(..., description="URI to redirect after Google login"),
    org_id: Optional[UUID] = Query(default=None, description="Organization to associate the user with"),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Start Google OAuth 2.0 PKCE authorization flow.

    Returns the authorization_url to redirect the browser to, plus a state token
    for CSRF protection.  The frontend should store the state and verify it on
    the callback.
    """
    auth_url, state, error = await GoogleAuthService.generate_authorization_url(
        db=db,
        redirect_uri=redirect_uri,
        org_id=org_id,
    )
    if error:
        raise HTTPException(status_code=400, detail=error)
    return {"authorization_url": auth_url, "state": state}


@router.get("/callback")
async def google_callback(
    code: str = Query(...),
    state: str = Query(...),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Handle the Google OAuth 2.0 callback.

    Exchanges the authorization code for user info, provisions the user if
    necessary, and returns a JWT access + refresh token pair.
    """
    user_info, session, error = await GoogleAuthService.exchange_code(db, code, state)
    if error:
        raise HTTPException(status_code=401, detail=error)

    if not user_info.get("email"):
        raise HTTPException(status_code=400, detail="Google did not return an email address")

    org_id = session.org_id if session else None

    user, error = await GoogleAuthService.get_or_create_google_user(
        db=db,
        google_id=user_info["id"],
        email=user_info["email"],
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

    access_token, refresh_token, error = await GoogleAuthService.create_tokens(db, user)
    if error:
        raise HTTPException(status_code=500, detail=error)

    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        "user_id": str(user.id),
        "email": user.email,
        "name": user_info.get("name"),
        "picture": user_info.get("picture"),
        "organization_id": str(org_id) if org_id else None,
    }


@router.post("/link")
async def link_google(
    code: str = Query(..., description="Authorization code from Google"),
    state: str = Query(..., description="State token from /auth/google/authorize"),
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Link a Google account to an already-authenticated user.

    The frontend first calls GET /auth/google/authorize (with the user's Bearer
    token in headers — not required here), stores the state, then redirects the
    user to Google.  Google redirects back to the frontend, which POSTs here
    with the code and state.
    """
    token = TokenService.get_token_from_header(authorization)
    if not token:
        raise HTTPException(status_code=401, detail="Invalid authorization header")
    payload = TokenService.verify_access_token(token)
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    user_id = UUID(payload["sub"])

    user_info, _session, error = await GoogleAuthService.exchange_code(db, code, state)
    if error:
        raise HTTPException(status_code=401, detail=error)

    ok, error = await GoogleAuthService.link_google_id(db, user_id, user_info["id"])
    if not ok:
        raise HTTPException(status_code=400, detail=error)

    return {"message": "Google account linked successfully", "email": user_info.get("email")}


@router.post("/unlink")
async def unlink_google(
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """Remove the Google account link from the authenticated user."""
    token = TokenService.get_token_from_header(authorization)
    if not token:
        raise HTTPException(status_code=401, detail="Invalid authorization header")
    payload = TokenService.verify_access_token(token)
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    user_id = UUID(payload["sub"])

    ok, error = await GoogleAuthService.unlink_google_id(db, user_id)
    if not ok:
        raise HTTPException(status_code=400, detail=error)

    return {"message": "Google account unlinked successfully"}
