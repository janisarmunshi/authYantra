"""Organization, membership, application, endpoint, and SSO management routes."""
import asyncio
import logging

import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Optional
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from config import get_settings
from database import get_db_session
from models import (
    AppTenant, ApplicationSSOProvider, IdentityProvider, OrgInvite,
    Organization, RegisteredApp, RefreshToken, User,
    UserOrganization,
)
from schemas import (
    ApplicationSSOProviderCreate, ApplicationSSOProviderResponse,
    ApplicationSSOProviderUpdate,
    BlockUserRequest,
    IdentityProviderCreate, IdentityProviderResponse, IdentityProviderUpdate,
    MembershipUpdateRequest,
    OrgInviteCreate, OrgInviteResponse,
    OrgMemberAdd, OrgMemberResponse,
    OrganizationCreate, OrganizationUpdate,
    RegisteredAppCreate, RegisteredAppResponse, RegisteredAppUpdate,
)
from services.auth_service import AuthService
from services.audit_service import AuditService
from services.crypto_service import encrypt_json, decrypt_json, encrypt, decrypt

from services import invite_service
from services.background import in_background as _in_background  # noqa: E402
from services.tenant_service import TenantService
from services.token_issuance import assert_session_still_open, assert_user_may_get_tokens
from services.token_service import TokenService
from services.user_service import LAST_OWNER_ERROR, UserService
from services.webhook_service import WebhookService

router = APIRouter(tags=["organizations", "apps", "sso"])
settings = get_settings()

INVITE_EXPIRE_HOURS = invite_service.INVITE_EXPIRE_HOURS


# ── Inline request bodies (too small to warrant a schemas.py entry) ───────────

class EntraIdUpdate(BaseModel):
    tenant_id: str
    client_id: str
    client_secret: str


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _org_dict(org: Organization) -> dict:
    return {
        "id": str(org.id),
        "name": org.name,
        "slug": org.slug,
        "description": org.description,
        "entra_id_tenant_id": org.entra_id_tenant_id,
        "entra_id_client_id": org.entra_id_client_id,
        "is_active": org.is_active,
        "mfa_required": org.mfa_required or False,
        "created_at": org.created_at,
        "updated_at": org.updated_at,
    }


def _app_dict(app: RegisteredApp) -> dict:
    return {
        "id": str(app.id),
        "organization_id": str(app.organization_id),
        "app_name": app.app_name,
        "app_type": app.app_type,
        "slug": app.slug,
        "description": app.description,
        "client_id": app.client_id,
        "api_key": app.api_key,
        "redirect_uris": app.redirect_uris or [],
        "allowed_scopes": app.allowed_scopes or [],
        "allowed_grant_types": app.allowed_grant_types or [],
        "access_token_lifetime": app.access_token_lifetime or 900,
        "refresh_token_lifetime": app.refresh_token_lifetime or 604800,
        "is_active": app.is_active,
        "is_confidential": app.is_confidential if app.is_confidential is not None else True,
        "webhook_url": app.webhook_url,
        "has_webhook_secret": bool(app.webhook_secret_encrypted),
        "created_at": app.created_at,
        "updated_at": app.updated_at,
    }


def _require_admin(user_info: dict | None) -> str:
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    return user_info["user_id"]


async def _assert_org_admin(db, user_id: str, org_id: UUID):
    # platform super user = super_user role of settings.PLATFORM_ORG_ID (R31)
    is_super = await AuthService.is_super_user(db, user_id)
    is_admin = await AuthService.is_org_admin(db, user_id, org_id)
    if not is_super and not is_admin:
        raise HTTPException(status_code=403, detail="Organization admin access required")


async def _assert_super_user(db, user_id: str):
    """Blocking reaches the whole account (every organization and app), so only the platform super user may."""
    if not await AuthService.is_super_user(db, user_id):
        raise HTTPException(status_code=403, detail="Super-admin access required")


PLATFORM_OWNER_ERROR = "This person runs the platform; remove their super_user role first"


async def _refuse_platform_super_user(db, org_id: UUID, user_id: UUID) -> None:
    """In the platform organization, the member screens never remove, deactivate or change the role of a
    platform super user, so the platform cannot lose its owner by accident."""
    if str(org_id) == str(get_settings().PLATFORM_ORG_ID or "").strip() and await AuthService.is_super_user(db, str(user_id)):
        raise HTTPException(status_code=409, detail=PLATFORM_OWNER_ERROR)


async def _assert_tenant_role(db, org_id: UUID, role: Optional[str]) -> None:
    """Orgs that are tenants of an app with a role catalog only accept roles from it (built-in or their own)."""
    if role is None:
        return
    allowed = await TenantService.assignable_roles(db, org_id)
    if allowed is not None and role not in allowed:
        raise HTTPException(status_code=400, detail="role must be one of " + ", ".join(sorted(allowed)))


# ===========================================================================
# Organizations CRUD
# ===========================================================================

@router.post("/orgs")
async def create_organization(
    data: OrganizationCreate,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """Create a new org. Creator becomes owner. Returns new JWT tokens."""
    user_info = AuthService.verify_and_get_user(authorization)
    _require_admin(user_info)

    # The JWT is stateless: re-check the account before creating anything or
    # re-minting first-party tokens (R35).
    creator = (await db.execute(
        select(User).where(User.id == UUID(user_info["user_id"]))
    )).scalar_one_or_none()
    assert_user_may_get_tokens(creator)
    assert_session_still_open(creator, user_info.get("iat"))

    try:
        user_id = UUID(user_info["user_id"])
        slug = data.name.lower().replace(" ", "-")[:50] + "-" + secrets.token_hex(3)
        org = await TenantService._create_org_with_owner(
            db, user_id=user_id, name=data.name, slug=slug, description=data.description,
        )
        org_id = org.id

        await db.commit()
        await db.refresh(org)

        # Issue tokens scoped to this org
        roles = await UserService.get_user_roles(db, user_id)
        access_token = TokenService.create_access_token(user_id, org_id, roles)
        new_refresh = TokenService.create_refresh_token(user_id, org_id)
        db.add(RefreshToken(
            user_id=user_id,
            token_hash=TokenService.hash_token(new_refresh),
            expires_at=datetime.utcnow() + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
        ))
        await AuditService.log(db, "org.create", org_id=org_id, user_id=user_id,
                               resource_type="org", resource_id=str(org_id))
        await db.commit()

        return {
            **_org_dict(org),
            "access_token": access_token,
            "refresh_token": new_refresh,
            "expires_in": settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        }
    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        logging.getLogger(__name__).exception("request failed")
        raise HTTPException(status_code=400, detail="Could not create organization. Try again.")


@router.get("/orgs/{org_id}")
async def get_organization(
    org_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    is_authorized, error = await AuthService.verify_org_ownership_or_admin(
        db, user_info["user_id"], user_info.get("org_id"), org_id
    )
    if not is_authorized:
        raise HTTPException(status_code=403, detail=error or "Access denied")
    result = await db.execute(select(Organization).where(Organization.id == org_id))
    org = result.scalar_one_or_none()
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")
    data = _org_dict(org)
    data["return_to_origins"] = await _return_to_origins(db, org_id)
    return data


async def _return_to_origins(db: AsyncSession, org_id: UUID) -> list[str]:
    """Sorted, de-duplicated http(s) origins of redirect_uris of active apps linked to the org."""
    rows = await db.execute(
        select(RegisteredApp.redirect_uris)
        .join(AppTenant, AppTenant.app_id == RegisteredApp.id)
        .where(AppTenant.org_id == org_id, RegisteredApp.is_active.is_(True))
    )
    origins: set[str] = set()
    for (uris,) in rows.all():
        for uri in uris or []:
            if not isinstance(uri, str):
                continue
            try:
                parts = urlsplit(uri)
                if parts.scheme in ("http", "https") and parts.hostname:
                    origins.add(f"{parts.scheme}://{parts.netloc.rsplit('@', 1)[-1]}")
            except ValueError:
                continue
    return sorted(origins)


@router.patch("/orgs/{org_id}")
async def update_organization(
    org_id: UUID,
    data: OrganizationUpdate,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    await _assert_org_admin(db, user_info["user_id"], org_id)

    result = await db.execute(select(Organization).where(Organization.id == org_id))
    org = result.scalar_one_or_none()
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")

    if data.name is not None:
        org.name = data.name
    if data.description is not None:
        org.description = data.description
    if data.mfa_required is not None:
        org.mfa_required = data.mfa_required
    if data.allowed_email_domains is not None:
        org.allowed_email_domains = data.allowed_email_domains
    if data.session_timeout_minutes is not None:
        org.session_timeout_minutes = data.session_timeout_minutes
    if data.invite_expire_hours is not None:
        org.invite_expire_hours = data.invite_expire_hours

    await AuditService.log(db, "org.update", org_id=org_id, user_id=UUID(user_info["user_id"]),
                           resource_type="org", resource_id=str(org_id))
    await db.commit()
    await db.refresh(org)
    return _org_dict(org)


@router.patch("/orgs/{org_id}/entra")
async def update_entra_id(
    org_id: UUID,
    data: EntraIdUpdate,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    await _assert_org_admin(db, user_info["user_id"], org_id)

    result = await db.execute(select(Organization).where(Organization.id == org_id))
    org = result.scalar_one_or_none()
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")

    org.entra_id_tenant_id = data.tenant_id
    org.entra_id_client_id = data.client_id
    org.entra_id_client_secret = data.client_secret.encode()
    try:
        await db.commit()
        await db.refresh(org)
        return _org_dict(org)
    except Exception as e:
        await db.rollback()
        logging.getLogger(__name__).exception("request failed")
        raise HTTPException(status_code=400, detail="Could not update Entra ID config. Try again.")


@router.delete("/orgs/{org_id}")
async def delete_organization(
    org_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    await _assert_org_admin(db, user_info["user_id"], org_id)

    result = await db.execute(select(Organization).where(Organization.id == org_id))
    org = result.scalar_one_or_none()
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")
    # Resolve before delete: the cascade removes the app_tenants links.
    targets = await WebhookService.resolve_app_targets(db, org_id)
    try:
        await db.delete(org)
        await db.commit()
        WebhookService.dispatch_app_event(targets, "org.deleted", {"org_id": str(org_id)})
        return {"message": "Organization deleted"}
    except Exception as e:
        await db.rollback()
        logging.getLogger(__name__).exception("request failed")
        raise HTTPException(status_code=400, detail="Could not delete organization. Try again.")


# ===========================================================================
# Members
# ===========================================================================

@router.get("/orgs/{org_id}/members", response_model=list[OrgMemberResponse])
async def list_members(
    org_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    await _assert_org_admin(db, user_info["user_id"], org_id)

    result = await db.execute(
        select(UserOrganization)
        .options(selectinload(UserOrganization.user))
        .where(UserOrganization.org_id == org_id)
    )
    return [
        OrgMemberResponse(
            user_id=str(m.user_id),
            email=m.user.email,
            username=m.user.username,
            display_name=m.user.display_name,
            role=m.role,
            is_active=m.is_active,
            is_default=m.is_default,
            invited_by=str(m.invited_by) if m.invited_by else None,
            invited_at=m.invited_at,
            joined_at=m.joined_at,
        )
        for m in result.scalars().all()
    ]


@router.post("/orgs/{org_id}/members")
async def add_member(
    org_id: UUID,
    data: OrgMemberAdd,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """Directly add an existing user to the org (admin only)."""
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    await _assert_org_admin(db, user_info["user_id"], org_id)
    await _assert_tenant_role(db, org_id, data.role)

    user = await UserService.get_user_by_email(db, str(data.email))
    if not user:
        raise HTTPException(status_code=404, detail="No user found with that email. Use invite to send a signup link.")

    is_first = len(await UserService.get_user_memberships(db, user.id)) == 0
    _, error = await UserService.add_user_to_org(
        db, user.id, org_id, role=data.role, set_default=is_first,
        invited_by=UUID(user_info["user_id"]), invited_at=datetime.utcnow(),
    )
    if error:
        raise HTTPException(status_code=400, detail=error)
    return {"message": f"{data.email} added to organization", "user_id": str(user.id)}


@router.patch("/orgs/{org_id}/members/{user_id}")
async def update_membership(
    org_id: UUID,
    user_id: UUID,
    data: MembershipUpdateRequest,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """Promote/demote or activate/deactivate a membership (admin only)."""
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    await _assert_org_admin(db, user_info["user_id"], org_id)
    await _refuse_platform_super_user(db, org_id, user_id)
    await _assert_tenant_role(db, org_id, data.role)

    result = await db.execute(
        select(UserOrganization).where(
            UserOrganization.user_id == user_id,
            UserOrganization.org_id == org_id,
        )
    )
    membership = result.scalar_one_or_none()
    if not membership:
        raise HTTPException(status_code=404, detail="Membership not found")

    leaves_owner = data.role is not None and data.role != "owner"
    if (leaves_owner or data.is_active is False) and await UserService.is_last_active_owner(db, membership):
        raise HTTPException(status_code=409, detail=LAST_OWNER_ERROR)

    was_active = membership.is_active
    role_changed = data.role is not None and data.role != membership.role
    if data.role is not None:
        membership.role = data.role
    if data.is_active is not None:
        membership.is_active = data.is_active
    deactivated = was_active and data.is_active is False

    await AuditService.log(
        db, "org.membership_updated", org_id=org_id, user_id=UUID(user_info["user_id"]),
        resource_type="user", resource_id=str(user_id),
        details={"new_role": data.role, "is_active": data.is_active},
    )
    await db.commit()
    if deactivated:
        # Access is gone either way, so a deactivation is a removal for the app.
        await WebhookService.fire_app_event(
            db, org_id, "member.removed", {"org_id": str(org_id), "user_id": str(user_id)})
    elif role_changed and membership.is_active:
        await WebhookService.fire_app_event(
            db, org_id, "member.role_changed",
            {"org_id": str(org_id), "user_id": str(user_id), "role": data.role})
    return {"message": "Membership updated"}


@router.delete("/orgs/{org_id}/members/{user_id}")
async def remove_member(
    org_id: UUID,
    user_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    requester_id = user_info["user_id"]
    is_super = await AuthService.is_super_user(db, requester_id, user_info.get("org_id"))
    is_admin = await AuthService.is_org_admin(db, requester_id, org_id)
    if not is_super and not is_admin and str(user_id) != requester_id:
        raise HTTPException(status_code=403, detail="Admin access required")

    await _refuse_platform_super_user(db, org_id, user_id)
    # Removing locks the person out and keeps the account, the membership row and their data;
    # an admin restores them with PATCH is_active=true.
    targets = await WebhookService.resolve_app_targets(db, org_id)
    success, error = await UserService.deactivate_membership(db, user_id, org_id)
    if not success:
        code = 409 if error == LAST_OWNER_ERROR else 404 if "not a member" in (error or "") else 400
        raise HTTPException(status_code=code, detail=error)
    await AuditService.log(
        db, "org.member_removed", org_id=org_id, user_id=UUID(requester_id),
        resource_type="user", resource_id=str(user_id), details={},
    )
    await db.commit()
    WebhookService.dispatch_app_event(
        targets, "member.removed", {"org_id": str(org_id), "user_id": str(user_id)})
    return {"message": "Member removed from organization"}


@router.post("/orgs/{org_id}/users/{user_id}/block")
async def block_user(
    org_id: UUID,
    user_id: UUID,
    data: BlockUserRequest,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """Block a user's whole account (platform super user only). Revokes all their active tokens."""
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    await _assert_super_user(db, user_info["user_id"])

    # Verify the target user is a member of this org
    m = await db.execute(
        select(UserOrganization).where(
            UserOrganization.user_id == user_id,
            UserOrganization.org_id == org_id,
        )
    )
    if not m.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="User is not a member of this organization")

    user_result = await db.execute(select(User).where(User.id == user_id))
    target = user_result.scalar_one_or_none()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")

    targets = await WebhookService.resolve_user_targets(db, user_id)
    target.is_blocked = True
    target.blocked_reason = data.reason
    target.blocked_at = datetime.utcnow()
    target.blocked_by_id = UUID(user_info["user_id"])

    # Revoke all active refresh tokens immediately
    tokens = await db.execute(
        select(RefreshToken).where(
            RefreshToken.user_id == user_id,
            RefreshToken.is_revoked == False,
        )
    )
    for t in tokens.scalars().all():
        t.is_revoked = True

    await AuditService.log(
        db, "user.blocked", org_id=org_id, user_id=UUID(user_info["user_id"]),
        resource_type="user", resource_id=str(user_id),
        details={"reason": data.reason},
    )
    await db.commit()
    WebhookService.dispatch_app_event(targets, "user.blocked", {"user_id": str(user_id)})
    return {"message": f"User {user_id} has been blocked"}


@router.post("/orgs/{org_id}/users/{user_id}/unblock")
async def unblock_user(
    org_id: UUID,
    user_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """Lift a block on a user's account (platform super user only)."""
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    await _assert_super_user(db, user_info["user_id"])

    user_result = await db.execute(select(User).where(User.id == user_id))
    target = user_result.scalar_one_or_none()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")

    target.is_blocked = False
    target.blocked_reason = None
    target.blocked_at = None
    target.blocked_by_id = None

    await AuditService.log(
        db, "user.unblocked", org_id=org_id, user_id=UUID(user_info["user_id"]),
        resource_type="user", resource_id=str(user_id),
    )
    await db.commit()
    return {"message": f"User {user_id} has been unblocked"}


# ===========================================================================
# Invites  (supports both existing & new users)
# ===========================================================================

@router.post("/orgs/{org_id}/invite", response_model=OrgInviteResponse)
async def invite_member(
    org_id: UUID,
    data: OrgInviteCreate,
    request: Request,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Invite a user by email.
    - If user exists → membership invite (invite_type='membership')
    - If user does not exist → signup invite (invite_type='signup')
    """
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    await _assert_org_admin(db, user_info["user_id"], org_id)

    org_result = await db.execute(select(Organization).where(Organization.id == org_id))
    org = org_result.scalar_one_or_none()
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")
    await _assert_tenant_role(db, org_id, data.role)

    email = str(data.email).lower()
    existing_user = await UserService.get_user_by_email(db, email)

    # Check if already a member
    if existing_user:
        m = await db.execute(
            select(UserOrganization).where(
                UserOrganization.user_id == existing_user.id,
                UserOrganization.org_id == org_id,
            )
        )
        existing_membership = m.scalar_one_or_none()
        if existing_membership and not existing_membership.is_active:
            raise HTTPException(status_code=400, detail="This person was removed from the organization. Use Restore in Members.")
        if existing_membership:
            raise HTTPException(status_code=400, detail="User is already a member of this organization")

    invite_type = "membership" if existing_user else "signup"
    invite, raw_token = await invite_service.issue(
        db, org_id=org_id, email=email, role=data.role, invite_type=invite_type,
        invited_by=UUID(user_info["user_id"]),
    )
    # the mail server can take seconds: the email goes out in the background
    await invite_service.email_invite(db, invite, raw_token)

    await AuditService.log(
        db, "org.invite_sent", org_id=org_id, user_id=UUID(user_info["user_id"]),
        resource_type="org", resource_id=str(org_id),
        details={"invited_email": email, "invite_type": invite_type, "role": data.role},
    )
    await db.commit()

    return OrgInviteResponse(
        id=str(invite.id), invited_email=invite.invited_email,
        role=invite.role, invite_type=invite.invite_type,
        expires_at=invite.expires_at, accepted_at=invite.accepted_at,
    )


@router.get("/orgs/{org_id}/invites", response_model=list[OrgInviteResponse])
async def list_invites(
    org_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    await _assert_org_admin(db, user_info["user_id"], org_id)

    result = await db.execute(
        select(OrgInvite).where(
            OrgInvite.org_id == org_id,
            OrgInvite.accepted_at.is_(None),
        ).order_by(OrgInvite.created_at.desc())
    )
    now = datetime.utcnow()
    # expired ones stay listed so an admin can resend them
    return [
        OrgInviteResponse(
            id=str(i.id), invited_email=i.invited_email, role=i.role,
            invite_type=i.invite_type or "membership",
            expires_at=i.expires_at, accepted_at=i.accepted_at, expired=i.expires_at <= now,
        )
        for i in result.scalars().all()
    ]


@router.post("/orgs/{org_id}/invites/{invite_id}/resend", response_model=OrgInviteResponse)
async def resend_invite(
    org_id: UUID,
    invite_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """Send a pending invitation again with a fresh link; the previous link stops working."""
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    await _assert_org_admin(db, user_info["user_id"], org_id)
    old = (await db.execute(select(OrgInvite).where(
        OrgInvite.id == invite_id, OrgInvite.org_id == org_id, OrgInvite.accepted_at.is_(None),
    ))).scalar_one_or_none()
    if old is None:
        raise HTTPException(status_code=404, detail="No pending invitation to resend")
    invite, raw = await invite_service.issue(
        db, org_id=org_id, email=old.invited_email, role=old.role,
        invite_type=old.invite_type or "membership", invited_by=UUID(user_info["user_id"]),
    )
    await invite_service.email_invite(db, invite, raw)
    await AuditService.log(
        db, "org.invite_resent", org_id=org_id, user_id=UUID(user_info["user_id"]),
        resource_type="org", resource_id=str(org_id), details={"invited_email": invite.invited_email},
    )
    await db.commit()
    return OrgInviteResponse(
        id=str(invite.id), invited_email=invite.invited_email, role=invite.role,
        invite_type=invite.invite_type, expires_at=invite.expires_at, accepted_at=None,
    )


# ===========================================================================
# Registered Apps
# ===========================================================================

@router.post("/orgs/{org_id}/apps")
async def create_app(
    org_id: UUID,
    data: RegisteredAppCreate,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    await _assert_org_admin(db, user_info["user_id"], org_id)

    org_result = await db.execute(select(Organization).where(Organization.id == org_id))
    if not org_result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Organization not found")

    slug = data.slug or (data.app_name.lower().replace(" ", "-")[:50] + "-" + secrets.token_hex(3))
    app = RegisteredApp(
        organization_id=org_id,
        app_name=data.app_name,
        app_type=data.app_type,
        slug=slug,
        description=data.description,
        client_id=data.client_id or f"client_{secrets.token_urlsafe(16)}",
        api_key=secrets.token_urlsafe(32),
        redirect_uris=data.redirect_uris,
        allowed_scopes=data.allowed_scopes,
        allowed_grant_types=data.allowed_grant_types,
        is_confidential=data.is_confidential,
    )
    db.add(app)
    try:
        await db.commit()
        await db.refresh(app)
        await AuditService.log(db, "app.create", org_id=org_id, user_id=UUID(user_info["user_id"]),
                               resource_type="app", resource_id=str(app.id))
        await db.commit()
        return _app_dict(app)
    except Exception as e:
        await db.rollback()
        logging.getLogger(__name__).exception("request failed")
        raise HTTPException(status_code=400, detail="Could not create app. Try again.")


@router.get("/orgs/{org_id}/apps")
async def list_apps(
    org_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    is_authorized, error = await AuthService.verify_org_ownership_or_admin(
        db, user_info["user_id"], user_info.get("org_id"), org_id
    )
    if not is_authorized:
        raise HTTPException(status_code=403, detail=error or "Access denied")
    result = await db.execute(
        select(RegisteredApp).where(RegisteredApp.organization_id == org_id).order_by(RegisteredApp.created_at)
    )
    return [_app_dict(a) for a in result.scalars().all()]


@router.patch("/orgs/{org_id}/apps/{app_id}")
async def update_app(
    org_id: UUID,
    app_id: UUID,
    data: RegisteredAppUpdate,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    await _assert_org_admin(db, user_info["user_id"], org_id)

    result = await db.execute(
        select(RegisteredApp).where(RegisteredApp.id == app_id, RegisteredApp.organization_id == org_id)
    )
    app = result.scalar_one_or_none()
    if not app:
        raise HTTPException(status_code=404, detail="App not found")

    if data.app_name is not None:
        app.app_name = data.app_name
    if data.description is not None:
        app.description = data.description
    if data.client_id is not None:
        app.client_id = data.client_id
    if data.redirect_uris is not None:
        app.redirect_uris = data.redirect_uris
    if data.allowed_scopes is not None:
        app.allowed_scopes = data.allowed_scopes
    if data.allowed_grant_types is not None:
        app.allowed_grant_types = data.allowed_grant_types
    if data.is_active is not None:
        app.is_active = data.is_active
    if data.is_confidential is not None:
        app.is_confidential = data.is_confidential
    if data.webhook_url is not None:
        app.webhook_url = data.webhook_url or None   # "" clears it
    if data.webhook_secret is not None:
        app.webhook_secret_encrypted = encrypt(data.webhook_secret)

    await db.commit()
    await db.refresh(app)
    return _app_dict(app)


@router.delete("/orgs/{org_id}/apps/{app_id}")
async def delete_app(
    org_id: UUID, app_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    await _assert_org_admin(db, user_info["user_id"], org_id)

    result = await db.execute(
        select(RegisteredApp).where(RegisteredApp.id == app_id, RegisteredApp.organization_id == org_id)
    )
    app = result.scalar_one_or_none()
    if not app:
        raise HTTPException(status_code=404, detail="App not found")
    await db.delete(app)
    await db.commit()
    return {"message": "App deleted"}


@router.get("/orgs/{org_id}/apps/{app_id}")
async def get_app(
    org_id: UUID, app_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    is_authorized, error = await AuthService.verify_org_ownership_or_admin(
        db, user_info["user_id"], user_info.get("org_id"), org_id
    )
    if not is_authorized:
        raise HTTPException(status_code=403, detail=error or "Access denied")
    result = await db.execute(
        select(RegisteredApp).where(RegisteredApp.id == app_id, RegisteredApp.organization_id == org_id)
    )
    app = result.scalar_one_or_none()
    if not app:
        raise HTTPException(status_code=404, detail="App not found")
    return _app_dict(app)


# ===========================================================================
# Application SSO Providers
# ===========================================================================

def _sso_response(sso: ApplicationSSOProvider) -> ApplicationSSOProviderResponse:
    return ApplicationSSOProviderResponse(
        id=sso.id,
        application_id=sso.application_id,
        provider=sso.provider,
        display_name=sso.display_name,
        redirect_uri=sso.redirect_uri,
        scopes=sso.scopes or [],
        is_active=sso.is_active,
        created_at=sso.created_at,
        updated_at=sso.updated_at,
        has_client_id=bool(sso.client_id_encrypted),
        has_client_secret=bool(sso.client_secret_encrypted),
        has_tenant_id=bool(sso.tenant_id_encrypted),
    )


async def _get_app_or_403(db, app_id: UUID, org_id: UUID) -> RegisteredApp:
    result = await db.execute(
        select(RegisteredApp).where(
            RegisteredApp.id == app_id,
            RegisteredApp.organization_id == org_id,
        )
    )
    app = result.scalar_one_or_none()
    if not app:
        raise HTTPException(status_code=404, detail="App not found in this organization")
    return app


@router.get("/orgs/{org_id}/apps/{app_id}/sso", response_model=list[ApplicationSSOProviderResponse])
async def list_sso_providers(
    org_id: UUID, app_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    await _assert_org_admin(db, user_info["user_id"], org_id)
    await _get_app_or_403(db, app_id, org_id)

    result = await db.execute(
        select(ApplicationSSOProvider).where(ApplicationSSOProvider.application_id == app_id)
    )
    return [_sso_response(s) for s in result.scalars().all()]


@router.post("/orgs/{org_id}/apps/{app_id}/sso", response_model=ApplicationSSOProviderResponse)
async def create_sso_provider(
    org_id: UUID, app_id: UUID,
    data: ApplicationSSOProviderCreate,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    await _assert_org_admin(db, user_info["user_id"], org_id)
    await _get_app_or_403(db, app_id, org_id)

    sso = ApplicationSSOProvider(
        application_id=app_id,
        provider=data.provider,
        display_name=data.display_name,
        client_id_encrypted=encrypt(data.client_id),
        client_secret_encrypted=encrypt(data.client_secret),
        tenant_id_encrypted=encrypt(data.tenant_id) if data.tenant_id else None,
        redirect_uri=data.redirect_uri,
        scopes=data.scopes,
        extra_config=data.extra_config,
    )
    db.add(sso)
    try:
        await db.commit()
        await db.refresh(sso)
        return _sso_response(sso)
    except Exception as e:
        await db.rollback()
        logging.getLogger(__name__).exception("request failed")
        raise HTTPException(status_code=400, detail="Could not create SSO provider. Try again.")


@router.patch("/orgs/{org_id}/apps/{app_id}/sso/{sso_id}", response_model=ApplicationSSOProviderResponse)
async def update_sso_provider(
    org_id: UUID, app_id: UUID, sso_id: UUID,
    data: ApplicationSSOProviderUpdate,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    await _assert_org_admin(db, user_info["user_id"], org_id)

    result = await db.execute(
        select(ApplicationSSOProvider).where(
            ApplicationSSOProvider.id == sso_id,
            ApplicationSSOProvider.application_id == app_id,
        )
    )
    sso = result.scalar_one_or_none()
    if not sso:
        raise HTTPException(status_code=404, detail="SSO provider not found")

    if data.display_name is not None:
        sso.display_name = data.display_name
    if data.client_id is not None:
        sso.client_id_encrypted = encrypt(data.client_id)
    if data.client_secret is not None:
        sso.client_secret_encrypted = encrypt(data.client_secret)
    if data.tenant_id is not None:
        sso.tenant_id_encrypted = encrypt(data.tenant_id)
    if data.redirect_uri is not None:
        sso.redirect_uri = data.redirect_uri
    if data.scopes is not None:
        sso.scopes = data.scopes
    if data.extra_config is not None:
        sso.extra_config = data.extra_config
    if data.is_active is not None:
        sso.is_active = data.is_active

    await db.commit()
    await db.refresh(sso)
    return _sso_response(sso)


@router.delete("/orgs/{org_id}/apps/{app_id}/sso/{sso_id}")
async def delete_sso_provider(
    org_id: UUID, app_id: UUID, sso_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    await _assert_org_admin(db, user_info["user_id"], org_id)

    result = await db.execute(
        select(ApplicationSSOProvider).where(
            ApplicationSSOProvider.id == sso_id,
            ApplicationSSOProvider.application_id == app_id,
        )
    )
    sso = result.scalar_one_or_none()
    if not sso:
        raise HTTPException(status_code=404, detail="SSO provider not found")
    await db.delete(sso)
    await db.commit()
    return {"message": "SSO provider deleted"}


# ===========================================================================
# Legacy org-level Identity Providers
# ===========================================================================

IdP = IdentityProvider  # local alias for brevity in this section


def _idp_dict(idp: IdentityProvider) -> dict:
    return IdentityProviderResponse(
        id=str(idp.id), name=idp.name, type=idp.type, is_active=idp.is_active,
        auto_provision=idp.auto_provision, default_role=idp.default_role,
        created_at=idp.created_at, updated_at=idp.updated_at,
    ).model_dump()


@router.get("/orgs/{org_id}/idps", response_model=list[IdentityProviderResponse])
async def list_identity_providers(
    org_id: UUID, authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    await _assert_org_admin(db, user_info["user_id"], org_id)
    result = await db.execute(select(IdP).where(IdP.organization_id == org_id))
    return [_idp_dict(idp) for idp in result.scalars().all()]


@router.post("/orgs/{org_id}/idps", response_model=IdentityProviderResponse)
async def create_identity_provider(
    org_id: UUID, data: IdentityProviderCreate,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    await _assert_org_admin(db, user_info["user_id"], org_id)
    idp = IdP(
        organization_id=org_id, name=data.name, type=data.type,
        config_encrypted=encrypt_json(data.config) if data.config else None,
        attribute_mapping=data.attribute_mapping,
        auto_provision=data.auto_provision, default_role=data.default_role,
    )
    db.add(idp)
    await db.commit()
    await db.refresh(idp)
    return _idp_dict(idp)


@router.patch("/orgs/{org_id}/idps/{idp_id}", response_model=IdentityProviderResponse)
async def update_identity_provider(
    org_id: UUID, idp_id: UUID, data: IdentityProviderUpdate,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    await _assert_org_admin(db, user_info["user_id"], org_id)
    result = await db.execute(select(IdP).where(IdP.id == idp_id, IdP.organization_id == org_id))
    idp = result.scalar_one_or_none()
    if not idp:
        raise HTTPException(status_code=404, detail="Identity provider not found")
    if data.name is not None:
        idp.name = data.name
    if data.config is not None:
        idp.config_encrypted = encrypt_json(data.config)
    if data.attribute_mapping is not None:
        idp.attribute_mapping = data.attribute_mapping
    if data.auto_provision is not None:
        idp.auto_provision = data.auto_provision
    if data.default_role is not None:
        idp.default_role = data.default_role
    if data.is_active is not None:
        idp.is_active = data.is_active
    await db.commit()
    await db.refresh(idp)
    return _idp_dict(idp)


@router.delete("/orgs/{org_id}/idps/{idp_id}")
async def delete_identity_provider(
    org_id: UUID, idp_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    await _assert_org_admin(db, user_info["user_id"], org_id)
    result = await db.execute(select(IdP).where(IdP.id == idp_id, IdP.organization_id == org_id))
    idp = result.scalar_one_or_none()
    if not idp:
        raise HTTPException(status_code=404, detail="Identity provider not found")
    await db.delete(idp)
    await db.commit()
    return {"message": "Identity provider deleted"}
