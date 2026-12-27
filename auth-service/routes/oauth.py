"""
OAuth 2.0 Authorization Server + OIDC endpoints.

Supported flows:
  • Authorization Code (+ PKCE)
  • Client Credentials
  • Refresh Token

OIDC:
  • /.well-known/openid-configuration
  • /.well-known/jwks.json
  • /oauth/userinfo
  • /oauth/introspect
  • /oauth/revoke
"""
import base64
import hashlib
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Optional
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, Depends, Form, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
import asyncio
from passlib.context import CryptContext
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from config import get_settings
from database import get_db_session
from models import OAuth2AuthCode, RegisteredApp, RefreshToken, User, UserOrganization
from services.auth_service import AuthService
from services.tenant_service import TenantService
from services.token_issuance import assert_session_still_open, issue_app_tokens
from services.token_service import TokenService
from services.user_service import UserService

router = APIRouter(tags=["oauth", "oidc"])
settings = get_settings()
_pwd = CryptContext(schemes=["bcrypt"], deprecated="auto")

STANDARD_SCOPES = {"openid", "profile", "email", "offline_access"}
# a session counts as a fresh sign-in for prompt=login within this long of signing in
FRESH_LOGIN_SECONDS = 120
CODE_EXPIRE_SECONDS = 600   # 10 minutes


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _hash_code(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def _verify_pkce(verifier: str, challenge: str, method: str) -> bool:
    if method == "S256":
        digest = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode()).digest()
        ).rstrip(b"=").decode()
        return digest == challenge
    return verifier == challenge   # plain


async def _get_app_by_client_id(db: AsyncSession, client_id: str) -> Optional[RegisteredApp]:
    r = await db.execute(
        select(RegisteredApp).where(
            RegisteredApp.client_id == client_id,
            RegisteredApp.is_active == True,
        )
    )
    return r.scalar_one_or_none()


def _now_utc() -> datetime:
    """Return current UTC time as tz-naive — matches TIMESTAMP WITHOUT TIME ZONE columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _build_id_token(user: User, org_id: Optional[UUID], nonce: Optional[str], client_id: str) -> str:
    """Build a minimal OIDC ID token. Issuer is the fixed ``settings.ISSUER`` —
    resource servers hardcode this value and compare it exactly, so it must not
    vary with the request's Host header (e.g. behind a proxy or alternate domain).
    """
    now = _now_utc()
    issuer = settings.ISSUER
    claims: dict = {
        "iss": issuer,
        "sub": str(user.id),
        "aud": client_id,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=1)).timestamp()),
        "email": user.email,
        "email_verified": user.email_verified if hasattr(user, "email_verified") else False,
        "name": user.display_name or user.username or user.email,
    }
    if org_id:
        claims["org_id"] = str(org_id)
    if nonce:
        claims["nonce"] = nonce
    return TokenService._create_token(claims, timedelta(hours=1))


# ---------------------------------------------------------------------------
# OIDC Discovery
# ---------------------------------------------------------------------------

@router.get("/.well-known/openid-configuration", include_in_schema=False)
async def openid_configuration(request: Request):
    base = str(request.base_url).rstrip("/")
    alg = settings.EFFECTIVE_JWT_ALGORITHM
    return JSONResponse({
        "issuer": settings.ISSUER,
        "authorization_endpoint": f"{base}/oauth/authorize",
        "token_endpoint": f"{base}/oauth/token",
        "userinfo_endpoint": f"{base}/oauth/userinfo",
        "jwks_uri": f"{base}/.well-known/jwks.json",
        "introspection_endpoint": f"{base}/oauth/introspect",
        "revocation_endpoint": f"{base}/oauth/revoke",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "client_credentials", "refresh_token"],
        "subject_types_supported": ["public"],
        "id_token_signing_alg_values_supported": [alg],
        "scopes_supported": list(STANDARD_SCOPES),
        "token_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post"],
        "claims_supported": ["sub", "iss", "aud", "exp", "iat", "email", "email_verified", "name", "org_id"],
        "code_challenge_methods_supported": ["S256", "plain"],
    })


@router.get("/.well-known/jwks.json", include_in_schema=False)
async def jwks():
    """
    RS256 mode: expose the public key so resource servers can verify tokens
    without sharing any secret.
    HS256 mode (legacy): return empty set — use /oauth/introspect instead.
    """
    from services.token_service import build_jwk
    jwk = build_jwk()
    keys = [jwk] if jwk else []
    return JSONResponse({"keys": keys})


# ---------------------------------------------------------------------------
# App name for the access page  GET /oauth/client-info
# ---------------------------------------------------------------------------

@router.get("/oauth/client-info")
async def client_info(client_id: str, redirect_uri: str, db: AsyncSession = Depends(get_db_session)):
    """The name the access page shows ("CountPanda is requesting access"). Answered only for a
    registered return address, the same check /oauth/authorize makes, so names cannot be listed."""
    app = await _get_app_by_client_id(db, client_id)
    if not app or redirect_uri not in (app.redirect_uris or []):
        raise HTTPException(status_code=404, detail="Unknown app")
    return {"app_name": app.app_name}


# ---------------------------------------------------------------------------
# Authorization endpoint  GET /oauth/authorize
# ---------------------------------------------------------------------------

@router.get("/oauth/authorize")
async def authorize(
    request: Request,
    client_id: str,
    redirect_uri: str,
    response_type: str = "code",
    scope: str = "openid profile email",
    state: Optional[str] = None,
    code_challenge: Optional[str] = None,
    code_challenge_method: Optional[str] = "S256",
    nonce: Optional[str] = None,
    screen_hint: Optional[str] = None,
    prompt: Optional[str] = None,
    authorization: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db_session),
):
    """
    OAuth 2.0 Authorization Code endpoint. ``screen_hint=signup`` opens the sign-in page on "Register".

    Two modes:
    1. Browser redirect (no Authorization header): validates the client then
       redirects to the authYantra frontend consent/login page, which will POST
       the user's token back here after they authenticate.
    2. API call (Authorization: Bearer <token>): issues the code immediately and
       redirects to redirect_uri — used by the frontend consent page.
    """
    # Always validate the client first (before any redirect)
    app = await _get_app_by_client_id(db, client_id)
    if not app:
        raise HTTPException(status_code=400, detail="Unknown client_id")
    if response_type != "code":
        raise HTTPException(status_code=400, detail="Only response_type=code is supported")
    if redirect_uri not in (app.redirect_uris or []):
        raise HTTPException(status_code=400, detail="redirect_uri not registered")
    if "authorization_code" not in (app.allowed_grant_types or []):
        raise HTTPException(status_code=400, detail="Grant type not allowed for this client")

    # No token → redirect browser to the authYantra consent/login SPA page
    if not authorization:
        consent_params = urlencode({
            k: v for k, v in {
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "response_type": response_type,
                "scope": scope,
                "state": state or "",
                "code_challenge": code_challenge or "",
                "code_challenge_method": code_challenge_method or "S256",
                "nonce": nonce or "",
                "screen_hint": "signup" if screen_hint == "signup" else "",
                "prompt": "login" if prompt == "login" else "",
            }.items() if v
        })
        return RedirectResponse(
            f"{settings.FRONTEND_URL}/oauth/consent?{consent_params}",
            status_code=302,
        )

    # Token present → authenticate and issue code immediately
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Invalid token")

    user_id = UUID(user_info["user_id"])
    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if not user or not user.is_active or user.is_blocked:
        raise HTTPException(status_code=401, detail="Invalid token")
    assert_session_still_open(user, user_info.get("iat"))

    # prompt=login: the app wants proof the person just signed in (e.g. before showing a secret).
    # The console session presented here must be fresh, and its sign-in time travels in the token.
    auth_time: Optional[int] = None
    if prompt == "login":
        payload = TokenService.verify_access_token(TokenService.get_token_from_header(authorization)) or {}
        iat = payload.get("iat")
        iat = int(iat.timestamp()) if hasattr(iat, "timestamp") else int(iat or 0)
        if not iat or time.time() - iat > FRESH_LOGIN_SECONDS:
            raise HTTPException(status_code=401, detail="login_required")
        auth_time = iat

    # The session's org is honoured only when it is one of this app's tenants and
    # the user actively belongs to it. Otherwise pick (or provision) a tenant org.
    # The platform org that owns the app registration is never a fallback.
    org_id_str = user_info.get("org_id")
    session_org_id = UUID(org_id_str) if org_id_str else None
    if session_org_id is not None and await TenantService.is_linked_member(
        db, app_id=app.id, user_id=user_id, org_id=session_org_id,
    ):
        org_id = session_org_id
    else:
        org_id = await TenantService.ensure_tenant_org(db, app=app, user=user)

    raw_code = secrets.token_urlsafe(32)
    code_hash = _hash_code(raw_code)

    entry = OAuth2AuthCode(
        app_id=app.id,
        user_id=user_id,
        org_id=org_id,
        code_hash=code_hash,
        redirect_uri=redirect_uri,
        scopes=scope.split(),
        code_challenge=code_challenge,
        code_challenge_method=code_challenge_method,
        nonce=nonce,
        auth_time=auth_time,
        expires_at=_now_utc() + timedelta(seconds=CODE_EXPIRE_SECONDS),
    )
    db.add(entry)
    await db.commit()

    params = {"code": raw_code}
    if state:
        params["state"] = state
    redirect_url = f"{redirect_uri}?{urlencode(params)}"
    # Return JSON so the SPA consent page can navigate without the Vite proxy
    # swallowing the 302 redirect server-side.
    return JSONResponse({"redirect_url": redirect_url})


# ---------------------------------------------------------------------------
# Token endpoint  POST /oauth/token
# ---------------------------------------------------------------------------

@router.post("/oauth/token")
async def token(
    request: Request,
    grant_type: str = Form(...),
    code: Optional[str] = Form(default=None),
    redirect_uri: Optional[str] = Form(default=None),
    client_id: Optional[str] = Form(default=None),
    client_secret: Optional[str] = Form(default=None),
    refresh_token: Optional[str] = Form(default=None),
    code_verifier: Optional[str] = Form(default=None),
    scope: Optional[str] = Form(default=None),
    authorization: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db_session),
):
    # Support HTTP Basic Auth for client authentication
    if authorization and authorization.lower().startswith("basic "):
        try:
            decoded = base64.b64decode(authorization[6:]).decode()
            client_id, client_secret = decoded.split(":", 1)
        except Exception:
            raise HTTPException(status_code=401, detail="Invalid Basic auth")

    if not client_id:
        raise HTTPException(status_code=400, detail="client_id required")

    app = await _get_app_by_client_id(db, client_id)
    if not app:
        raise HTTPException(status_code=401, detail="Unknown client_id")

    # Verify client secret for confidential clients
    if app.is_confidential:
        if not app.client_secret_hash:
            raise HTTPException(status_code=401, detail="Client is confidential but has no configured client_secret")
        if not client_secret:
            raise HTTPException(status_code=401, detail="client_secret required")
        if not await asyncio.to_thread(_pwd.verify, client_secret, app.client_secret_hash):
            raise HTTPException(status_code=401, detail="Invalid client_secret")

    # ── Authorization Code ────────────────────────────────────────────
    if grant_type == "authorization_code":
        if not code:
            raise HTTPException(status_code=400, detail="code required")

        code_hash = _hash_code(code)
        result = await db.execute(
            select(OAuth2AuthCode).where(
                OAuth2AuthCode.code_hash == code_hash,
                OAuth2AuthCode.app_id == app.id,
            )
        )
        auth_code = result.scalar_one_or_none()
        if not auth_code:
            raise HTTPException(status_code=400, detail="Invalid or expired code")
        if auth_code.used_at:
            raise HTTPException(status_code=400, detail="Code already used")
        if auth_code.expires_at < _now_utc():
            raise HTTPException(status_code=400, detail="Code expired")
        if auth_code.redirect_uri != redirect_uri:
            raise HTTPException(status_code=400, detail="redirect_uri mismatch")

        # PKCE verification
        if auth_code.code_challenge:
            if not code_verifier:
                raise HTTPException(status_code=400, detail="code_verifier required")
            if not _verify_pkce(code_verifier, auth_code.code_challenge, auth_code.code_challenge_method or "S256"):
                raise HTTPException(status_code=400, detail="PKCE verification failed")

        # Mark code used
        auth_code.used_at = _now_utc()

        # Load user
        user_result = await db.execute(select(User).where(User.id == auth_code.user_id))
        user = user_result.scalar_one_or_none()
        if not user or not user.is_active or user.is_blocked:
            raise HTTPException(status_code=400, detail="User not found, inactive or blocked")

        scopes = auth_code.scopes or []
        tokens = await issue_app_tokens(
            db, app=app, user=user, org_id=auth_code.org_id, scopes=scopes, auth_time=auth_code.auth_time,
        )
        await db.commit()

        id_token = None
        if "openid" in scopes:
            id_token = _build_id_token(user, auth_code.org_id, auth_code.nonce, client_id)

        return JSONResponse({**tokens, **({"id_token": id_token} if id_token else {})})

    # ── Client Credentials ────────────────────────────────────────────
    elif grant_type == "client_credentials":
        if "client_credentials" not in (app.allowed_grant_types or []):
            raise HTTPException(status_code=400, detail="Grant type not allowed")

        # Issue a token scoped to the app's org, no user subject
        access_tok = TokenService.create_access_token(
            app.organization_id, app.organization_id, ["service"], aud=app.client_id,
            expires_delta=timedelta(seconds=app.access_token_lifetime),
        )
        return JSONResponse({
            "access_token": access_tok,
            "token_type": "Bearer",
            "expires_in": app.access_token_lifetime,
        })

    # ── Refresh Token ─────────────────────────────────────────────────
    elif grant_type == "refresh_token":
        if not refresh_token:
            raise HTTPException(status_code=400, detail="refresh_token required")

        token_hash = TokenService.hash_token(refresh_token)
        result = await db.execute(
            select(RefreshToken).where(
                RefreshToken.token_hash == token_hash,
                RefreshToken.is_revoked == False,
            )
        )
        rt = result.scalar_one_or_none()
        if not rt or rt.expires_at < datetime.utcnow():
            raise HTTPException(status_code=400, detail="Invalid or expired refresh token")
        if rt.app_id is None:
            # First-party (console) refresh tokens are never exchangeable for app
            # tokens; legacy unbound sessions must sign in again (R33).
            raise HTTPException(
                status_code=400,
                detail="invalid_grant: refresh token was not issued to an OAuth client; sign in again",
            )
        if rt.app_id != app.id:
            raise HTTPException(status_code=400, detail="refresh token was not issued to this client")
        # take the user's lock, then read the token again: a password change that finished meanwhile has
        # revoked it
        await UserService.lock_user(db, rt.user_id)
        rt = (await db.execute(
            select(RefreshToken).where(RefreshToken.id == rt.id, RefreshToken.is_revoked == False)  # noqa: E712
            .with_for_update().execution_options(populate_existing=True)
        )).scalar_one_or_none()
        if rt is None:
            raise HTTPException(status_code=400, detail="Invalid or expired refresh token")

        payload = TokenService.verify_refresh_token(refresh_token)
        if not payload:
            raise HTTPException(status_code=400, detail="Invalid refresh token")

        user_id = UUID(payload["sub"])
        org_id_raw = payload.get("org_id")
        org_id = UUID(org_id_raw) if org_id_raw else None

        user_result = await db.execute(select(User).where(User.id == user_id))
        user = user_result.scalar_one_or_none()
        if not user or not user.is_active or user.is_blocked:
            raise HTTPException(status_code=400, detail="User not found, inactive or blocked")

        # The token's org is honoured only while it is one of this app's tenants
        # and the user still actively belongs to it; otherwise re-resolve exactly
        # as /oauth/authorize does (never the platform org, R33).
        if org_id is None or not await TenantService.is_linked_member(
            db, app_id=app.id, user_id=user.id, org_id=org_id,
        ):
            org_id = await TenantService.ensure_tenant_org(db, app=app, user=user)

        # Rotate tokens
        rt.is_revoked = True
        tokens = await issue_app_tokens(db, app=app, user=user, org_id=org_id)
        await db.commit()
        return JSONResponse(tokens)

    raise HTTPException(status_code=400, detail=f"Unsupported grant_type: {grant_type}")


# ---------------------------------------------------------------------------
# UserInfo  GET /oauth/userinfo
# ---------------------------------------------------------------------------

@router.get("/oauth/userinfo")
@router.post("/oauth/userinfo")
async def userinfo(
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Invalid token")

    user_result = await db.execute(
        select(User).where(User.id == UUID(user_info["user_id"]))
    )
    user = user_result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    return JSONResponse({
        "sub": str(user.id),
        "email": user.email,
        "email_verified": user.email_verified if hasattr(user, "email_verified") else False,
        "name": user.display_name or user.username or user.email,
        "preferred_username": user.username,
        "org_id": user_info.get("org_id"),
    })


# ---------------------------------------------------------------------------
# Introspection  POST /oauth/introspect
# ---------------------------------------------------------------------------

@router.post("/oauth/introspect")
async def introspect(
    token: str = Form(...),
    client_id: str = Form(...),
    client_secret: Optional[str] = Form(default=None),
    db: AsyncSession = Depends(get_db_session),
):
    app = await _get_app_by_client_id(db, client_id)
    if not app:
        raise HTTPException(status_code=401, detail="Unknown client_id")
    if app.is_confidential and (not client_secret or not await asyncio.to_thread(_pwd.verify, client_secret, app.client_secret_hash or "")):
        raise HTTPException(status_code=401, detail="Invalid client credentials")

    payload = TokenService.verify_access_token(token)
    if not payload:
        return JSONResponse({"active": False})

    return JSONResponse({
        "active": True,
        "sub": payload.get("sub"),
        "org_id": payload.get("org_id"),
        "roles": payload.get("roles", []),
        "exp": payload.get("exp"),
        "iat": payload.get("iat"),
        "iss": payload.get("iss"),
        "aud": payload.get("aud"),
        "token_type": "access_token",
    })


# ---------------------------------------------------------------------------
# Revocation  POST /oauth/revoke
# ---------------------------------------------------------------------------

@router.post("/oauth/revoke")
async def revoke(
    token: str = Form(...),
    client_id: str = Form(...),
    db: AsyncSession = Depends(get_db_session),
):
    app = await _get_app_by_client_id(db, client_id)
    if not app:
        raise HTTPException(status_code=401, detail="Unknown client_id")

    token_hash = TokenService.hash_token(token)
    result = await db.execute(
        select(RefreshToken).where(RefreshToken.token_hash == token_hash)
    )
    rt = result.scalar_one_or_none()
    if rt:
        rt.is_revoked = True
        await db.commit()

    # Always return 200 per RFC 7009
    return Response(status_code=200)
