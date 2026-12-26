"""Deleting your own account, with a grace period.

Asking closes the account at once (signed out everywhere, no sign-in) and emails a link that keeps it,
valid for GRACE_DAYS. After that the account is anonymised and every organization the person was the
only member of is deleted, with a signal to the apps to erase its data. Organizations that other people
use must be handed over first. Entries in shared books stay; they no longer name the person.
"""
from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import datetime, timedelta
from typing import Optional
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from config import get_settings
from models import Organization, RefreshToken, User, UserOrganization
from services.audit_service import AuditService
from services.background import in_background
from services.email_service import send_email
from services.webhook_service import WebhookService

GRACE_DAYS = 7
log = logging.getLogger(__name__)


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


async def orgs_to_hand_over(db: AsyncSession, user_id: UUID) -> list[str]:
    """Names of active organizations the person owns that also have other active members."""
    owned = (await db.execute(
        select(UserOrganization.org_id).where(
            UserOrganization.user_id == user_id, UserOrganization.role == "owner",
            UserOrganization.is_active == True,  # noqa: E712
        )
    )).scalars().all()
    names = []
    for org_id in owned:
        others = (await db.execute(
            select(func.count()).select_from(UserOrganization).where(
                UserOrganization.org_id == org_id, UserOrganization.user_id != user_id,
                UserOrganization.is_active == True,  # noqa: E712
            )
        )).scalar_one()
        if others:
            org = await db.get(Organization, org_id)
            names.append(org.name if org else str(org_id))
    return sorted(names)


async def orgs_erased_with(db: AsyncSession, user_id: UUID) -> list[str]:
    """Names of the organizations erasing this account would delete: every one the person belongs to that has
    no other active member (the same rule purge_due applies)."""
    org_ids = (await db.execute(
        select(UserOrganization.org_id).where(UserOrganization.user_id == user_id)
    )).scalars().all()
    names = []
    for org_id in org_ids:
        others = (await db.execute(
            select(func.count()).select_from(UserOrganization).where(
                UserOrganization.org_id == org_id, UserOrganization.user_id != user_id,
                UserOrganization.is_active == True,  # noqa: E712
            )
        )).scalar_one()
        if not others:
            org = await db.get(Organization, org_id)
            if org is not None:
                names.append(org.name)
    return sorted(names)


async def _revoke_tokens(db: AsyncSession, user_id: UUID) -> None:
    rows = (await db.execute(
        select(RefreshToken).where(RefreshToken.user_id == user_id, RefreshToken.is_revoked == False)  # noqa: E712
    )).scalars().all()
    for t in rows:
        t.is_revoked = True


async def request(db: AsyncSession, user: User) -> datetime:
    """Close the account now, as the person asked; returns when it will be erased."""
    return await close_account(db, user)


async def close_account(
    db: AsyncSession, user: User, *, by_admin: bool = False, reason: Optional[str] = None,
    actor_id: Optional[UUID] = None,
) -> datetime:
    """Close the account now and email the keep link; returns when it will be erased.
    by_admin: the platform super user (actor_id) closed it; the email says so instead of "as you asked"."""
    raw = secrets.token_urlsafe(32)
    targets = await WebhookService.resolve_user_targets(db, user.id)
    user.deletion_requested_at = datetime.utcnow()
    user.deletion_token_hash = _hash(raw)
    user.is_active = False
    await _revoke_tokens(db, user.id)
    details = {"by_admin": True, "reason": reason} if by_admin else None
    await AuditService.log(db, "user.deletion_requested", user_id=actor_id if by_admin else user.id,
                           resource_type="user", resource_id=str(user.id), details=details)
    await db.commit()
    # apps refuse the person's current tokens now; memberships stay, in case they keep the account
    WebhookService.dispatch_app_event(targets, "user.sessions_revoked", {"user_id": str(user.id)})
    erase_on = user.deletion_requested_at + timedelta(days=GRACE_DAYS)
    link = f"{get_settings().FRONTEND_URL}/account/keep?token={raw}"
    if by_admin:
        subject = "Your account has been closed"
        text = (
            f"An administrator has closed your account. It will be erased on {erase_on:%d %b %Y}.\n\n"
            f"If you think this is a mistake, keep your account with this link (valid until then):\n{link}"
        )
    else:
        subject = "Your account is closed and will be erased"
        text = (
            "We have closed your account as you asked. It will be erased on "
            f"{erase_on:%d %b %Y}.\n\nChanged your mind? Keep your account with this link (valid until then):\n{link}\n\n"
            "If you did not ask for this, use the link and then change your password."
        )
    html = text.replace("\n", "<br>").replace(link, f'<a href="{link}">{link}</a>')
    in_background(send_email(user.email, subject, html, text))
    return erase_on


async def restore(db: AsyncSession, user: User, actor_id: UUID) -> None:
    """The platform super user reopens an account closed for deletion. A block, if any, stays."""
    user.deletion_requested_at = None
    user.deletion_token_hash = None
    user.is_active = True
    await AuditService.log(db, "user.deletion_cancelled", user_id=actor_id, resource_type="user",
                           resource_id=str(user.id), details={"by_admin": True})
    await db.commit()


async def cancel(db: AsyncSession, raw: str) -> Optional[User]:
    user = (await db.execute(select(User).where(User.deletion_token_hash == _hash(raw)))).scalar_one_or_none()
    if user is None or user.deletion_requested_at is None:
        return None
    if user.deletion_requested_at < datetime.utcnow() - timedelta(days=GRACE_DAYS):
        return None
    user.deletion_requested_at = None
    user.deletion_token_hash = None
    user.is_active = True
    await AuditService.log(db, "user.deletion_cancelled", user_id=user.id, resource_type="user", resource_id=str(user.id))
    await db.commit()
    return user


async def anonymise(db: AsyncSession, user: User) -> None:
    """Remove the person's details; the row stays so history keeps pointing somewhere."""
    user.email = f"deleted_{secrets.token_hex(8)}@deleted.invalid"
    user.username = None
    user.display_name = None
    user.avatar_url = None
    user.password_hash = None
    user.is_active = False
    user.deletion_token_hash = None
    await _revoke_tokens(db, user.id)


async def purge_due(db: AsyncSession, now: Optional[datetime] = None) -> int:
    """Erase accounts whose grace period is over; returns how many."""
    now = now or datetime.utcnow()
    due = (await db.execute(
        select(User).where(User.deletion_requested_at.is_not(None),
                           User.deletion_requested_at <= now - timedelta(days=GRACE_DAYS))
        .with_for_update(skip_locked=True)  # several workers may run this at once
    )).scalars().all()
    for user in due:
        user_targets = await WebhookService.resolve_user_targets(db, user.id)
        erased_orgs = []
        memberships = (await db.execute(
            select(UserOrganization).where(UserOrganization.user_id == user.id)
        )).scalars().all()
        for m in memberships:
            others = (await db.execute(
                select(func.count()).select_from(UserOrganization).where(
                    UserOrganization.org_id == m.org_id, UserOrganization.user_id != user.id,
                    UserOrganization.is_active == True,  # noqa: E712
                )
            )).scalar_one()
            org_id = m.org_id
            await db.delete(m)
            if others == 0:
                org = await db.get(Organization, org_id)
                if org is not None:
                    # tell the apps to erase this organization's data, then delete it here
                    targets = await WebhookService.resolve_app_targets(db, org_id)
                    await db.flush()
                    await db.delete(org)
                    erased_orgs.append((targets, org_id))
        user_id = user.id
        await anonymise(db, user)
        user.deletion_requested_at = None
        await AuditService.log(db, "user.erased", user_id=user_id, resource_type="user", resource_id=str(user_id))
        await db.commit()
        for targets, org_id in erased_orgs:
            WebhookService.dispatch_app_event(targets, "org.deleted", {"org_id": str(org_id), "erase": True})
        WebhookService.dispatch_app_event(user_targets, "user.deleted", {"user_id": str(user_id)})
    return len(due)
