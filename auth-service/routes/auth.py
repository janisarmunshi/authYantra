import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, Header, Query, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, or_, select, update

from config import get_settings
from database import get_db_session
from models import (
    ADMIN_ROLES, AppTenant, OrgInvite, PasswordResetToken, RefreshToken, RegisteredApp,
    User, UserOrganization,
)
from schemas import (
    ChangePasswordRequest, ForgotPasswordRequest, LoginResponse,
    OrgInviteAccept, OrgSummary, ResetPasswordRequest,
    ResetPasswordVerifyResponse, TokenRefreshRequest, TokenResponse,
    TokenVerifyRequest, TokenVerifyResponse, UserProfileUpdate, UserRegister, UserLogin,
    UserResponse,
)
from services.audit_service import AuditService
from services.email_service import send_password_reset_email, send_account_locked_email
from services.mfa_service import MfaService
from services.rate_limiter import limiter
from services.tenant_service import TenantService
from services.token_issuance import assert_session_still_open, assert_user_may_get_tokens, issue_app_tokens, sessions_end_now
from services.token_service import TokenService
from services.user_service import UserService
from services.webhook_service import WebhookService

settings = get_settings()
router = APIRouter(prefix="/auth", tags=["authentication"])

MAX_FAILED_ATTEMPTS = 5
LOCKOUT_MINUTES = 15
MFA_CHALLENGE_EXPIRE_MINUTES = 5


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _org_summaries(memberships) -> list[OrgSummary]:
    return [
        OrgSummary(
            id=str(m.org_id),
            name=m.organization.name if m.organization else "",
            role=m.role,
            is_default=m.is_default,
        )
        for m in memberships
        if m.is_active  # only show active memberships
    ]


async def _issue_tokens(db: AsyncSession, user: User, org_id) -> tuple[str, str]:
    assert_user_may_get_tokens(user)
    roles = await UserService.get_user_roles(db, user.id)
    access_token = TokenService.create_access_token(
        user.id, org_id, roles,
        name=user.display_name, picture=user.avatar_url,
        email_verified=bool(user.email_verified),
    )
    refresh_token = TokenService.create_refresh_token(user.id, org_id)
    db.add(RefreshToken(
        user_id=user.id,
        token_hash=TokenService.hash_token(refresh_token),
        expires_at=datetime.utcnow() + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
    ))
    await db.commit()
    return access_token, refresh_token


def _password_mark(password_hash: Optional[str]) -> str:
    """A short fingerprint of the stored password, so a two-step challenge is tied to the password it was
    issued under; it says nothing about the password itself."""
    return hashlib.sha256((password_hash or "").encode()).hexdigest()[:16]


async def _password_unchanged(db: AsyncSession, user: User, mark: str) -> bool:
    """Take the user's lock (a password change takes it too) and re-read the stored password: False when a
    change landed after the password was checked, so the sign-in must not hand out tokens."""
    await UserService.lock_user(db, user.id)
    # only the password is re-read: the sign-in's own unsaved changes (last sign-in, a lifted lock) stay
    await db.refresh(user, ["password_hash"])
    return _password_mark(user.password_hash) == mark


def _make_mfa_challenge_token(user_id: UUID, org_id, password_mark: str) -> str:
    return TokenService._create_token(
        data={
            "sub": str(user_id),
            "org_id": str(org_id) if org_id else None,
            "type": "mfa_challenge",
            "pwm": password_mark,
        },
        expires_delta=timedelta(minutes=MFA_CHALLENGE_EXPIRE_MINUTES),
    )


# ---------------------------------------------------------------------------
# Register
# ---------------------------------------------------------------------------

@router.post("/register", response_model=dict)
@limiter.limit("10/minute")
async def register(
    request: Request,
    user_data: UserRegister,
    invite_token: Optional[str] = Query(default=None, description="Invite token to auto-join an org"),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Register a new user.
    If invite_token is provided (from email link), the user is automatically
    added to the inviting organization after registration. An expired invitation is refused
    before anything is created, so the person can ask for a new link instead of ending up
    with an account that belongs nowhere.
    """
    raw_invite = invite_token or user_data.invite_token
    if raw_invite:
        pending = (await db.execute(select(OrgInvite).where(
            OrgInvite.token_hash == hashlib.sha256(raw_invite.encode()).hexdigest(),
            OrgInvite.accepted_at.is_(None),
        ))).scalar_one_or_none()
        if pending is not None and pending.expires_at <= datetime.utcnow():
            raise HTTPException(status_code=410, detail="invite_expired")

    user, error = await UserService.register_user(
        db=db,
        email=user_data.email,
        password=user_data.password,
        username=user_data.username,
    )
    if error:
        raise HTTPException(status_code=400, detail=error)

    # If invite token provided, auto-accept the org invite
    if invite_token or user_data.invite_token:
        token = invite_token or user_data.invite_token
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        result = await db.execute(
            select(OrgInvite).where(
                OrgInvite.token_hash == token_hash,
                OrgInvite.accepted_at.is_(None),
                OrgInvite.invite_type == "signup",
            )
        )
        invite = result.scalar_one_or_none()
        if invite and invite.expires_at > datetime.utcnow():
            if invite.invited_email.lower() == user_data.email.lower():
                _, err = await UserService.add_user_to_org(
                    db, user.id, invite.org_id,
                    role=invite.role,
                    set_default=True,
                    invited_by=invite.invited_by_user_id,
                    invited_at=invite.created_at,
                )
                if not err:
                    invite.accepted_at = datetime.utcnow()
                    await db.commit()

    await AuditService.log(
        db, "user.register",
        user_id=user.id,
        resource_type="user",
        resource_id=str(user.id),
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()

    return {"message": "User registered successfully", "user_id": str(user.id)}


# ---------------------------------------------------------------------------
# Login
# ---------------------------------------------------------------------------

def _locked(user: User) -> Optional[HTTPException]:
    """The answer for an account under a lockout, the same whatever password or code was sent (so a
    locked account gives nothing away). An expired lock is lifted here and the count starts again."""
    if not user.is_locked:
        return None
    now = datetime.utcnow()
    if user.locked_until and user.locked_until > now:
        wait = int((user.locked_until - now).total_seconds() // 60) + 1
        return HTTPException(status_code=423, detail=f"Account locked. Try again in {wait} minute(s).")
    user.is_locked = False
    user.locked_until = None
    user.failed_login_attempts = 0
    return None


async def _count_failure(db: AsyncSession, user: User, reason: str, ip, ua) -> None:
    """A wrong password or two-step code: counts toward the lockout; the email goes once, when it starts.

    The count goes up in the database (parallel guesses each hold an old copy), and only the request whose
    update actually sets the lock sends the email."""
    count = (await db.execute(
        update(User).where(User.id == user.id)
        .values(failed_login_attempts=func.coalesce(User.failed_login_attempts, 0) + 1)
        .returning(User.failed_login_attempts)
        .execution_options(synchronize_session=False)
    )).scalar_one()
    if count >= MAX_FAILED_ATTEMPTS:
        locked = await db.execute(
            update(User).where(User.id == user.id, or_(User.is_locked.is_(False), User.is_locked.is_(None)))
            .values(is_locked=True, locked_until=datetime.utcnow() + timedelta(minutes=LOCKOUT_MINUTES))
            .execution_options(synchronize_session=False)
        )
        if locked.rowcount == 1:
            import asyncio as _asyncio
            _asyncio.create_task(send_account_locked_email(user.email, LOCKOUT_MINUTES))
    await AuditService.log(
        db, "user.login", status="failure", user_id=user.id, ip_address=ip, user_agent=ua,
        details={"reason": reason},
    )
    await db.commit()
    await db.refresh(user)


@router.post("/login", response_model=LoginResponse)
@limiter.limit("5/minute")
async def login(
    request: Request,
    credentials: UserLogin,
    db: AsyncSession = Depends(get_db_session),
):
    """
    Login with email + password (+ optional MFA code).
    NO auto-org creation — user must explicitly create or join an org.
    """
    ip = request.client.host if request.client else None
    ua = request.headers.get("User-Agent")

    # the same lookup as the password check below, so an email stored with capitals is locked like any other
    found = (await db.execute(
        select(User).where(User.email == str(credentials.email))
    )).scalar_one_or_none()
    if found:
        # a locked account is refused before the password is looked at: right or wrong, the same answer
        refusal = _locked(found)
        if refusal:
            raise refusal

    user, error = await UserService.authenticate_user(
        db=db, email=str(credentials.email), password=credentials.password
    )

    if error or not user:
        if found:
            await _count_failure(db, found, error or "invalid_credentials", ip, ua)
        raise HTTPException(status_code=401, detail="Invalid email or password")
    checked = _password_mark(user.password_hash)  # the password this sign-in proved
    refusal = _locked(user)  # a second look, in case another request locked it meanwhile
    if refusal:
        raise refusal

    # Check account active
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is deactivated. Contact an administrator.")

    # Check manual admin block — does not auto-expire
    if getattr(user, "is_blocked", False):
        reason = getattr(user, "blocked_reason", None)
        detail = "Account has been blocked by an administrator."
        if reason:
            detail += f" Reason: {reason}"
        raise HTTPException(status_code=403, detail=detail)

    user.last_login_at = datetime.utcnow()

    # Only show active memberships
    memberships = await UserService.get_user_memberships(db, user.id)
    active_memberships = [m for m in memberships if m.is_active]

    # Resolve active org — NO auto-creation
    active_org_id = None
    needs_selection = False

    if len(active_memberships) == 1:
        active_org_id = active_memberships[0].org_id
        if not active_memberships[0].is_default:
            active_memberships[0].is_default = True
            user.organization_id = active_org_id
            await db.commit()
    elif len(active_memberships) > 1:
        default = next((m for m in active_memberships if m.is_default), None)
        if default:
            active_org_id = default.org_id
        else:
            needs_selection = True
    # else: no orgs yet — user needs to create one

    # MFA challenge
    if user.mfa_enabled:
        if not credentials.mfa_code:
            mfa_token = _make_mfa_challenge_token(user.id, active_org_id, checked)
            await AuditService.log(db, "user.mfa_challenge_issued", user_id=user.id, ip_address=ip)
            await db.commit()
            return LoginResponse(
                access_token="", refresh_token="", expires_in=0,
                org_id=str(active_org_id) if active_org_id else None,
                needs_org_selection=needs_selection,
                organizations=_org_summaries(active_memberships) if needs_selection else [],
                mfa_required=True, mfa_token=mfa_token,
            )
        mfa_ok = await MfaService.verify_totp_code(db, user.id, credentials.mfa_code)
        if not mfa_ok:
            await _count_failure(db, user, "invalid_mfa_code", ip, ua)
            raise HTTPException(status_code=401, detail="Invalid MFA code")

    # a password change that landed after the check ends this sign-in too
    if not await _password_unchanged(db, user, checked):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    # the count is cleared only when the whole sign-in succeeds: a right password alone does not reset
    # the guesses at a two-step code
    user.failed_login_attempts = 0
    access_token, refresh_token = await _issue_tokens(db, user, active_org_id)

    await AuditService.log(
        db, "user.login", user_id=user.id,
        org_id=active_org_id, ip_address=ip, user_agent=ua,
    )
    await db.commit()

    return LoginResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        org_id=str(active_org_id) if active_org_id else None,
        needs_org_selection=needs_selection,
        organizations=_org_summaries(active_memberships) if needs_selection else [],
    )


# ---------------------------------------------------------------------------
# MFA Challenge
# ---------------------------------------------------------------------------

@router.post("/mfa-challenge", response_model=LoginResponse)
@limiter.limit("5/minute")
async def mfa_challenge(
    request: Request,
    mfa_token: str,
    code: str,
    db: AsyncSession = Depends(get_db_session),
):
    ip = request.client.host if request.client else None
    ua = request.headers.get("User-Agent")

    payload = TokenService.verify_token(mfa_token)
    if not payload or payload.get("type") != "mfa_challenge":
        raise HTTPException(status_code=401, detail="Invalid or expired MFA token")

    user_id = UUID(payload["sub"])
    org_id_raw = payload.get("org_id")
    org_id = UUID(org_id_raw) if org_id_raw else None

    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=401, detail="Invalid or expired MFA token")
    # a challenge from before a password change is refused before the code is looked at, so the old
    # password can't be used to try codes or lock the account
    stored = (await db.execute(select(User.password_hash).where(User.id == user_id))).scalar_one_or_none()
    if _password_mark(stored) != (payload.get("pwm") or ""):
        raise HTTPException(status_code=401, detail="Invalid or expired MFA token")
    refusal = _locked(user)
    if refusal:
        raise refusal

    mfa_ok = await MfaService.verify_totp_code(db, user_id, code)
    if not mfa_ok:
        await _count_failure(db, user, "invalid_mfa_code", ip, ua)
        raise HTTPException(status_code=401, detail="Invalid MFA code")

    # the challenge was issued under the password then: a change since ends it
    if not await _password_unchanged(db, user, payload.get("pwm") or ""):
        raise HTTPException(status_code=401, detail="Invalid or expired MFA token")

    user.failed_login_attempts = 0
    access_token, refresh_token = await _issue_tokens(db, user, org_id)
    await AuditService.log(db, "user.login", user_id=user_id, org_id=org_id, ip_address=ip)
    await db.commit()

    return LoginResponse(
        access_token=access_token, refresh_token=refresh_token,
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        org_id=str(org_id) if org_id else None,
    )


# ---------------------------------------------------------------------------
# My orgs / Switch / Default
# ---------------------------------------------------------------------------

@router.get("/my-orgs", response_model=list[OrgSummary])
async def my_orgs(
    client_id: Optional[str] = Query(None),
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """The caller's active memberships; with ``client_id``, only active orgs that are
    tenants of that app (so an app's org switcher never offers an org it cannot use)."""
    user_info = TokenService.verify_access_token(
        TokenService.get_token_from_header(authorization)
    )
    if not user_info:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    memberships = await UserService.get_user_memberships(db, UUID(user_info["sub"]))
    if client_id:
        app = (await db.execute(
            select(RegisteredApp).where(RegisteredApp.client_id == client_id)
        )).scalar_one_or_none()
        if app is None:
            raise HTTPException(status_code=404, detail="Unknown client_id")
        tenant_ids = set((await db.execute(
            select(AppTenant.org_id).where(AppTenant.app_id == app.id)
        )).scalars().all())
        memberships = [
            m for m in memberships
            if m.org_id in tenant_ids and m.organization is not None and m.organization.is_active
        ]
    return _org_summaries(memberships)


@router.get("/console-access")
async def console_access(
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """Whether the caller may use the admin console: platform super user, or an active owner/admin of
    the organization they are signed in to. (Everyone owns the personal organization made for them,
    so "admin anywhere" would let nearly everyone in.) Each admin screen still checks its own org."""
    from services.auth_service import AuthService  # local import: avoid cycles
    user_info = TokenService.verify_access_token(TokenService.get_token_from_header(authorization))
    if not user_info:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    user_id = user_info["sub"]
    if await AuthService.is_super_user(db, user_id):
        return {"allowed": True, "admin_orgs": [], "super_user": True}
    org_id = user_info.get("org_id")
    memberships = await UserService.get_user_memberships(db, UUID(user_id))
    managed = [m for m in memberships if m.is_active and m.role in ADMIN_ROLES]
    if org_id and any(str(m.org_id) == str(org_id) for m in managed):
        return {"allowed": True, "admin_orgs": [], "super_user": False}
    # organizations they could switch to and manage instead
    return {"allowed": False, "super_user": False, "admin_orgs": [
        {"id": str(m.org_id), "name": m.organization.name if m.organization else str(m.org_id)} for m in managed
    ]}


class SwitchOrgRequest(BaseModel):
    client_id: Optional[str] = None


@router.post("/switch-org/{org_id}")
async def switch_org(
    org_id: UUID,
    body: Optional[SwitchOrgRequest] = Body(None),
    client_id: Optional[str] = Query(None),
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    payload = TokenService.verify_access_token(
        TokenService.get_token_from_header(authorization)
    )
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    user_id = UUID(payload["sub"])
    client_id = client_id or (body.client_id if body else None)

    # The presented token must be first-party (aud = ISSUER) or already belong to
    # the app being switched into; a token for app X never mints tokens for app Y
    # nor first-party tokens (R33).
    aud = payload.get("aud")
    auds = set(aud) if isinstance(aud, (list, tuple)) else {aud}
    allowed = {settings.ISSUER} | ({client_id} if client_id else set())
    if not auds or not auds <= allowed:
        raise HTTPException(status_code=403, detail="Token audience not allowed for this switch")

    if client_id:
        app = (await db.execute(
            select(RegisteredApp).where(
                RegisteredApp.client_id == client_id,
                RegisteredApp.is_active == True,
            )
        )).scalar_one_or_none()
        if not app:
            raise HTTPException(status_code=400, detail="Unknown client_id")
        if not await TenantService.is_linked_member(db, app_id=app.id, user_id=user_id, org_id=org_id):
            raise HTTPException(
                status_code=403,
                detail="You are not an active member of this organization for this application",
            )
        user = await UserService.get_user_by_id(db, user_id)
        if not user:
            raise HTTPException(status_code=401, detail="User not found")
        assert_session_still_open(user, payload.get("iat"))
        tokens = await issue_app_tokens(db, app=app, user=user, org_id=org_id)
        await db.commit()
        return tokens

    m = await db.execute(
        select(UserOrganization).where(
            UserOrganization.user_id == user_id,
            UserOrganization.org_id == org_id,
            UserOrganization.is_active == True,
        )
    )
    if not m.scalar_one_or_none():
        raise HTTPException(status_code=403, detail="You are not an active member of this organization")

    user = await UserService.get_user_by_id(db, user_id)
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    assert_session_still_open(user, payload.get("iat"))

    access_token, refresh_token = await _issue_tokens(db, user, org_id)
    return TokenResponse(
        access_token=access_token, refresh_token=refresh_token,
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )


@router.patch("/default-org/{org_id}")
async def set_default_org(
    org_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    payload = TokenService.verify_access_token(
        TokenService.get_token_from_header(authorization)
    )
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    success, error = await UserService.set_default_org(db, UUID(payload["sub"]), org_id)
    if not success:
        raise HTTPException(status_code=400, detail=error)
    return {"message": "Default organization updated"}


# ---------------------------------------------------------------------------
# Accept invite
# ---------------------------------------------------------------------------

@router.post("/accept-invite")
@limiter.limit("10/minute")
async def accept_invite(
    request: Request,
    body: OrgInviteAccept,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    payload = TokenService.verify_access_token(
        TokenService.get_token_from_header(authorization)
    )
    if not payload:
        raise HTTPException(status_code=401, detail="Must be logged in to accept an invite")

    token_hash = hashlib.sha256(body.token.encode()).hexdigest()
    result = await db.execute(
        select(OrgInvite).where(
            OrgInvite.token_hash == token_hash,
            OrgInvite.accepted_at.is_(None),
        )
    )
    invite = result.scalar_one_or_none()
    if not invite:
        raise HTTPException(status_code=400, detail="Invalid or already-used invite token")
    if invite.expires_at < datetime.utcnow():
        raise HTTPException(status_code=410, detail="invite_expired")
    if invite.invite_type == "signup":
        raise HTTPException(status_code=400, detail="This invite requires account registration first.")

    user_id = UUID(payload["sub"])
    user_result = await db.execute(select(User).where(User.id == user_id))
    user = user_result.scalar_one_or_none()
    if not user or user.email.lower() != invite.invited_email.lower():
        raise HTTPException(status_code=403, detail="This invite was sent to a different email address")

    _, error = await UserService.add_user_to_org(
        db, user_id, invite.org_id, role=invite.role, set_default=True,
        invited_by=invite.invited_by_user_id, invited_at=invite.created_at,
    )
    if error:
        raise HTTPException(status_code=400, detail=error)

    invite.accepted_at = datetime.utcnow()
    await AuditService.log(
        db, "org.invite_accepted", user_id=user_id, org_id=invite.org_id,
        resource_type="org", resource_id=str(invite.org_id),
    )
    await db.commit()
    return {"message": "You have joined the organization", "org_id": str(invite.org_id)}


class NewInviteLinkRequest(BaseModel):
    token: str


@router.post("/invites/request-new-link")
@limiter.limit("10/minute")
async def request_new_invite_link(
    request: Request,
    body: NewInviteLinkRequest,
    db: AsyncSession = Depends(get_db_session),
):
    """The person holding an expired (or replaced) invitation link asks for a fresh one.

    The new link goes only to the address the invitation was sent to, and the answer is the same
    whether or not the token was known, so nothing about the invitation is revealed.
    """
    from services import invite_service  # local import: avoid cycles
    old = (await db.execute(select(OrgInvite).where(
        OrgInvite.token_hash == invite_service.token_hash(body.token)))).scalar_one_or_none()
    if old is None:
        return {"sent": True}
    joined = (await db.execute(
        select(UserOrganization).join(User, User.id == UserOrganization.user_id).where(
            UserOrganization.org_id == old.org_id,
            User.email == old.invited_email,
            UserOrganization.is_active == True,  # noqa: E712
        )
    )).first()
    if joined is not None:
        return {"sent": True}
    if await invite_service.recent_count(db, old.org_id, old.invited_email) >= invite_service.NEW_LINKS_PER_HOUR:
        raise HTTPException(status_code=429, detail="Too many requests for this invitation. Try again in an hour.")
    invite, raw = await invite_service.issue(
        db, org_id=old.org_id, email=old.invited_email, role=old.role,
        invite_type=old.invite_type or "membership", invited_by=old.invited_by_user_id,
    )
    await invite_service.email_invite(db, invite, raw)
    await AuditService.log(
        db, "org.invite_link_requested", org_id=old.org_id, resource_type="org",
        resource_id=str(old.org_id), details={"invited_email": old.invited_email},
    )
    await db.commit()
    return {"sent": True}


# ---------------------------------------------------------------------------
# Token operations
# ---------------------------------------------------------------------------

@router.post("/token/refresh", response_model=TokenResponse)
async def refresh_token(
    token_data: TokenRefreshRequest,
    db: AsyncSession = Depends(get_db_session),
):
    payload = TokenService.verify_refresh_token(token_data.refresh_token)
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid or expired refresh token")

    user_id = UUID(payload.get("sub"))
    org_id_raw = payload.get("org_id")
    org_id = UUID(org_id_raw) if org_id_raw else None

    # taken before the token is read: a password change holding it finishes ending every session first
    await UserService.lock_user(db, user_id)
    user = await UserService.get_user_by_id(db, user_id)
    if not user or not user.is_active or user.is_blocked:
        raise HTTPException(status_code=401, detail="User not found, deactivated or blocked")

    token_hash = TokenService.hash_token(token_data.refresh_token)
    # SELECT FOR UPDATE prevents a concurrent request from using the same token
    # twice before the first request marks it revoked (token-reuse race condition).
    result = await db.execute(
        select(RefreshToken)
        .where(
            RefreshToken.token_hash == token_hash,
            RefreshToken.is_revoked == False,
        )
        .with_for_update()
    )
    db_token = result.scalar_one_or_none()
    if not db_token or db_token.expires_at < datetime.utcnow():
        raise HTTPException(status_code=401, detail="Refresh token expired or revoked")
    if db_token.app_id is not None:
        raise HTTPException(
            status_code=400,
            detail="refresh token belongs to an OAuth client; refresh it via /oauth/token",
        )

    roles = await UserService.get_user_roles(db, user.id)
    new_access = TokenService.create_access_token(
        user.id, org_id, roles,
        name=user.display_name, picture=user.avatar_url,
        email_verified=bool(user.email_verified),
    )
    new_refresh = TokenService.create_refresh_token(user.id, org_id)

    db_token.is_revoked = True
    db.add(RefreshToken(
        user_id=user.id,
        token_hash=TokenService.hash_token(new_refresh),
        expires_at=datetime.utcnow() + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
    ))
    await db.commit()

    return TokenResponse(
        access_token=new_access, refresh_token=new_refresh,
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )


@router.post("/token/verify", response_model=TokenVerifyResponse)
async def verify_token(token_data: TokenVerifyRequest):
    payload = TokenService.verify_access_token(token_data.token)
    if not payload:
        return TokenVerifyResponse(valid=False)
    org_id_raw = payload.get("org_id")
    return TokenVerifyResponse(
        valid=True,
        user_id=UUID(payload.get("sub")),
        organization_id=UUID(org_id_raw) if org_id_raw else None,
        roles=payload.get("roles", []),
    )


@router.post("/token/revoke")
async def revoke_token(
    token_data: TokenRefreshRequest,
    db: AsyncSession = Depends(get_db_session),
):
    token_hash = TokenService.hash_token(token_data.refresh_token)
    result = await db.execute(select(RefreshToken).where(RefreshToken.token_hash == token_hash))
    db_token = result.scalar_one_or_none()
    if not db_token:
        raise HTTPException(status_code=401, detail="Token not found")
    db_token.is_revoked = True
    await db.commit()
    return {"message": "Token revoked successfully"}


# ---------------------------------------------------------------------------
# Logout  (Phase 1.4)
# ---------------------------------------------------------------------------

@router.post("/logout")
async def logout(
    token_data: TokenRefreshRequest,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """Revoke the supplied refresh token (single-device logout)."""
    payload = TokenService.verify_access_token(TokenService.get_token_from_header(authorization))
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid or expired access token")

    token_hash = TokenService.hash_token(token_data.refresh_token)
    result = await db.execute(
        select(RefreshToken).where(
            RefreshToken.token_hash == token_hash,
            RefreshToken.user_id == UUID(payload["sub"]),
        )
    )
    db_token = result.scalar_one_or_none()
    if db_token:
        db_token.is_revoked = True
        await AuditService.log(db, "user.logout", user_id=UUID(payload["sub"]))
        await db.commit()
    return {"message": "Logged out successfully"}


@router.post("/logout-all")
async def logout_all(
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """Revoke ALL active refresh tokens for the current user (all-device logout)."""
    payload = TokenService.verify_access_token(TokenService.get_token_from_header(authorization))
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid or expired access token")

    user_id = UUID(payload["sub"])
    await UserService.lock_user(db, user_id)  # same order as a refresh: user first, then its tokens
    me = await UserService.get_user_by_id(db, user_id)
    if me is not None:
        me.sessions_ended_at = sessions_end_now()
    tokens_result = await db.execute(
        select(RefreshToken).where(
            RefreshToken.user_id == user_id,
            RefreshToken.is_revoked == False,
        )
    )
    revoked = 0
    for t in tokens_result.scalars().all():
        t.is_revoked = True
        revoked += 1

    await AuditService.log(
        db, "user.logout_all", user_id=user_id,
        details={"tokens_revoked": revoked},
    )
    await db.commit()
    return {"message": f"Logged out from all {revoked} active session(s)"}


# ---------------------------------------------------------------------------
# Profile
# ---------------------------------------------------------------------------

@router.get("/me", response_model=UserResponse)
async def get_current_user(
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    token = TokenService.get_token_from_header(authorization)
    if not token:
        raise HTTPException(status_code=401, detail="Invalid authorization header")
    payload = TokenService.verify_access_token(token)
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    user = await UserService.get_user_by_id(db, UUID(payload.get("sub")))
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    assert_session_still_open(user, payload.get("iat"))
    return user


@router.patch("/me", response_model=UserResponse)
async def update_profile(
    profile: UserProfileUpdate,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """Update the authenticated user's own profile (display name, username, avatar)."""
    token = TokenService.get_token_from_header(authorization)
    payload = TokenService.verify_access_token(token) if token else None
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    user = await UserService.get_user_by_id(db, UUID(payload.get("sub")))
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if profile.display_name is not None:
        user.display_name = profile.display_name
    if profile.username is not None:
        user.username = profile.username
    if profile.avatar_url is not None:
        user.avatar_url = profile.avatar_url

    await AuditService.log(db, "user.profile_update", user_id=user.id,
                           resource_type="user", resource_id=str(user.id))
    await db.commit()
    await db.refresh(user)
    return user


@router.delete("/me")
async def delete_account(
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Permanently delete the current user's account (GDPR right-to-erasure).
    Anonymises PII fields and deactivates the account.  Hard deletes are
    handled by a scheduled cleanup job after a 30-day grace period.
    """
    token = TokenService.get_token_from_header(authorization)
    payload = TokenService.verify_access_token(token) if token else None
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    user_id = UUID(payload.get("sub"))
    user = await UserService.get_user_by_id(db, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    targets = await WebhookService.resolve_user_targets(db, user_id)

    # Anonymise PII — preserve the row for audit-log FK integrity
    import secrets as _sec
    anon_suffix = _sec.token_hex(8)
    user.email = f"deleted_{anon_suffix}@deleted.invalid"
    user.username = None
    user.display_name = None
    user.avatar_url = None
    user.password_hash = None
    user.is_active = False

    # Revoke all tokens
    tokens_result = await db.execute(
        select(RefreshToken).where(RefreshToken.user_id == user_id, RefreshToken.is_revoked == False)
    )
    for t in tokens_result.scalars().all():
        t.is_revoked = True

    await AuditService.log(db, "user.gdpr_delete", user_id=user_id,
                           resource_type="user", resource_id=str(user_id))
    await db.commit()
    WebhookService.dispatch_app_event(targets, "user.deleted", {"user_id": str(user_id)})
    return {"message": "Account deleted. Your personal data has been anonymised."}


@router.post("/me/deletion")
async def request_account_deletion(
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """Close the account now and erase it after the grace period, unless kept with the emailed link.
    Refused while the person owns organizations that other people use."""
    from services import account_deletion

    token = TokenService.get_token_from_header(authorization)
    payload = TokenService.verify_access_token(token) if token else None
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    user = await UserService.get_user_by_id(db, UUID(payload.get("sub")))
    if not user or not user.is_active:
        raise HTTPException(status_code=404, detail="User not found")
    blocking = await account_deletion.orgs_to_hand_over(db, user.id)
    if blocking:
        raise HTTPException(status_code=409, detail={"code": "hand_over_first", "organizations": blocking})
    erase_on = await account_deletion.request(db, user)
    return {"erase_on": erase_on.isoformat() + "Z", "grace_days": account_deletion.GRACE_DAYS}


class KeepAccountRequest(BaseModel):
    token: str


@router.post("/deletion/cancel")
@limiter.limit("10/minute")
async def cancel_account_deletion(
    request: Request,
    body: KeepAccountRequest,
    db: AsyncSession = Depends(get_db_session),
):
    """Keep an account whose deletion was asked for, using the emailed link."""
    from services import account_deletion

    user = await account_deletion.cancel(db, body.token)
    if user is None:
        raise HTTPException(status_code=400, detail="This link is not valid or has expired")
    # keeping the account never lifts a block an administrator placed
    if user.is_blocked:
        return {"message": "Your account is kept, but an administrator has blocked it, so you cannot sign in yet.",
                "blocked": True}
    return {"message": "Your account is kept. You can sign in again.", "blocked": False}


@router.patch("/me/deactivate")
async def deactivate_account(
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """Deactivate the current user's account (soft delete). Sets is_active=False."""
    token = TokenService.get_token_from_header(authorization)
    if not token:
        raise HTTPException(status_code=401, detail="Invalid authorization header")
    payload = TokenService.verify_access_token(token)
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    user_id = UUID(payload.get("sub"))
    user = await UserService.get_user_by_id(db, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    targets = await WebhookService.resolve_user_targets(db, user_id)
    user.is_active = False
    # Revoke all refresh tokens
    tokens_result = await db.execute(
        select(RefreshToken).where(RefreshToken.user_id == user_id, RefreshToken.is_revoked == False)
    )
    for t in tokens_result.scalars().all():
        t.is_revoked = True

    await AuditService.log(db, "user.deactivated", user_id=user_id, resource_type="user", resource_id=str(user_id))
    await db.commit()
    WebhookService.dispatch_app_event(targets, "user.deleted", {"user_id": str(user_id)})
    return {"message": "Account deactivated. You have been signed out of all sessions."}


@router.post("/change-password")
async def change_password(
    password_data: ChangePasswordRequest,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    token = TokenService.get_token_from_header(authorization)
    payload = TokenService.verify_access_token(token) if token else None
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    user = await UserService.get_user_by_id(db, UUID(payload.get("sub")))
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    if not user.password_hash:
        raise HTTPException(status_code=400, detail="Cannot change password for SSO users")
    if not await UserService.averify_password(password_data.old_password, user.password_hash):
        raise HTTPException(status_code=401, detail="Incorrect current password")
    targets = await WebhookService.resolve_user_targets(db, user.id)
    success, error = await UserService.update_password(db, user.id, password_data.new_password)
    if not success:
        raise HTTPException(status_code=400, detail=error or "Failed to update password")
    await AuditService.log(db, "user.password_changed", user_id=user.id)
    await db.commit()
    # apps refuse the person's current tokens now, so a stolen session ends with the old password
    WebhookService.dispatch_app_event(targets, "user.sessions_revoked", {"user_id": str(user.id)})
    return {"message": "Password changed. Sign in again with your new password on every device."}


# ---------------------------------------------------------------------------
# Password reset
# ---------------------------------------------------------------------------

@router.post("/forgot-password")
@limiter.limit("5/minute")
async def forgot_password(
    request: Request,
    body: ForgotPasswordRequest,
    db: AsyncSession = Depends(get_db_session),
):
    user = await UserService.get_user_by_email(db, str(body.email))
    if user is not None and user.password_hash is not None:
        old_tokens = await db.execute(
            select(PasswordResetToken).where(
                PasswordResetToken.user_id == user.id,
                PasswordResetToken.is_used.is_(False),
            )
        )
        for t in old_tokens.scalars().all():
            t.is_used = True

        raw_token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
        db.add(PasswordResetToken(
            user_id=user.id,
            token_hash=token_hash,
            expires_at=datetime.utcnow() + timedelta(minutes=settings.PASSWORD_RESET_EXPIRE_MINUTES),
        ))
        await db.commit()

        reset_link = f"{settings.FRONTEND_URL}/reset-password?token={raw_token}"
        try:
            await send_password_reset_email(
                to_email=str(user.email),
                reset_link=reset_link,
                org_name="",
            )
        except Exception as email_err:
            import logging as _log
            _log.getLogger(__name__).warning("Failed to send reset email: %s", email_err)

    return {"message": "If an account with that email exists, a reset link has been sent."}


@router.get("/reset-password/verify/{token}", response_model=ResetPasswordVerifyResponse)
async def verify_reset_token(token: str, db: AsyncSession = Depends(get_db_session)):
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    result = await db.execute(
        select(PasswordResetToken).where(
            PasswordResetToken.token_hash == token_hash,
            PasswordResetToken.is_used.is_(False),
        )
    )
    db_token = result.scalar_one_or_none()
    if not db_token or db_token.expires_at < datetime.utcnow():
        return ResetPasswordVerifyResponse(valid=False, message="This reset link is invalid or has expired.")
    user_result = await db.execute(select(User).where(User.id == db_token.user_id))
    user = user_result.scalar_one_or_none()
    return ResetPasswordVerifyResponse(valid=True, email=str(user.email) if user else None)


@router.post("/reset-password")
@limiter.limit("5/minute")
async def reset_password(
    request: Request,
    body: ResetPasswordRequest,
    db: AsyncSession = Depends(get_db_session),
):
    token_hash = hashlib.sha256(body.token.encode()).hexdigest()
    result = await db.execute(
        select(PasswordResetToken).where(
            PasswordResetToken.token_hash == token_hash,
            PasswordResetToken.is_used.is_(False),
        )
    )
    db_token = result.scalar_one_or_none()
    if not db_token or db_token.expires_at < datetime.utcnow():
        raise HTTPException(status_code=400, detail="This reset link is invalid or has expired.")
    db_token.is_used = True
    targets = await WebhookService.resolve_user_targets(db, db_token.user_id)
    success, error = await UserService.update_password(db, db_token.user_id, body.new_password)
    if not success:
        raise HTTPException(status_code=400, detail=error or "Failed to reset password.")
    await AuditService.log(db, "user.password_reset", user_id=db_token.user_id)
    await db.commit()
    WebhookService.dispatch_app_event(targets, "user.sessions_revoked", {"user_id": str(db_token.user_id)})
    return {"message": "Password reset successfully. You can now log in with your new password."}


