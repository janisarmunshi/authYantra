"""Creating, re-issuing and emailing organization invitations."""
import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Optional, Tuple
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from config import get_settings
from models import OrgInvite, Organization
from services.background import in_background
from services.email_service import send_invite_email

INVITE_EXPIRE_HOURS = 72
# at most this many invitations per address and organization in an hour (resend + new-link requests)
NEW_LINKS_PER_HOUR = 3


def token_hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def invite_link(invite_type: str, raw_token: str) -> str:
    base = get_settings().FRONTEND_URL
    if invite_type == "signup":
        return f"{base}/register?invite={raw_token}"
    return f"{base}/accept-invite?token={raw_token}"


async def issue(
    db: AsyncSession, *, org_id: UUID, email: str, role: str, invite_type: str, invited_by: Optional[UUID],
) -> Tuple[OrgInvite, str]:
    """A new invitation; any earlier pending one for the same address in this org stops working."""
    now = datetime.utcnow()
    old = (await db.execute(select(OrgInvite).where(
        OrgInvite.org_id == org_id, OrgInvite.invited_email == email, OrgInvite.accepted_at.is_(None),
    ))).scalars().all()
    for o in old:
        o.accepted_at = now
    raw = secrets.token_urlsafe(32)
    invite = OrgInvite(
        org_id=org_id, invited_email=email, token_hash=token_hash(raw), role=role,
        invite_type=invite_type, invited_by_user_id=invited_by,
        expires_at=now + timedelta(hours=INVITE_EXPIRE_HOURS),
    )
    db.add(invite)
    await db.commit()
    await db.refresh(invite)
    return invite, raw


async def recent_count(db: AsyncSession, org_id: UUID, email: str) -> int:
    since = datetime.utcnow() - timedelta(hours=1)
    return (await db.execute(select(func.count()).select_from(OrgInvite).where(
        OrgInvite.org_id == org_id, OrgInvite.invited_email == email, OrgInvite.created_at >= since,
    ))).scalar_one()


async def email_invite(db: AsyncSession, invite: OrgInvite, raw_token: str) -> None:
    """Send the invitation email without making the request wait."""
    org = (await db.execute(select(Organization).where(Organization.id == invite.org_id))).scalar_one_or_none()
    in_background(send_invite_email(
        to_email=invite.invited_email,
        org_name=org.name if org else "your organization",
        invite_link=invite_link(invite.invite_type or "membership", raw_token),
        role=invite.role,
        expires_hours=INVITE_EXPIRE_HOURS,
    ))
