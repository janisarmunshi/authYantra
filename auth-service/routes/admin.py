"""Admin endpoints — audit logs, global user management, reporting."""
import csv
import io
from datetime import datetime, timedelta
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from sqlalchemy.orm import selectinload

from database import get_db_session
from models import AuditLog, Organization, RegisteredApp, User, UserOrganization
from pydantic import BaseModel, Field

from models import RefreshToken
from schemas import AuditLogResponse
from services.audit_service import AuditService
from services.webhook_service import WebhookService
from config import get_settings
from services import account_deletion
from services.auth_service import AuthService

router = APIRouter(prefix="/admin", tags=["admin"])


async def _require_super(db, authorization: str) -> dict:
    info = AuthService.verify_and_get_user(authorization)
    if not info:
        raise HTTPException(status_code=401, detail="Authentication required")
    is_super = await AuthService.is_super_user(db, info["user_id"], info.get("org_id"))
    if not is_super:
        raise HTTPException(status_code=403, detail="Super-admin access required")
    return info


async def _require_org_admin(db, authorization: str, org_id: UUID) -> dict:
    info = AuthService.verify_and_get_user(authorization)
    if not info:
        raise HTTPException(status_code=401, detail="Authentication required")
    is_super = await AuthService.is_super_user(db, info["user_id"], info.get("org_id"))
    is_admin = await AuthService.is_org_admin(db, info["user_id"], org_id)
    if not is_super and not is_admin:
        raise HTTPException(status_code=403, detail="Admin access required to view audit logs")
    return info


# ===========================================================================
# Global User View  (super admin only)  — Phase 2.4
# ===========================================================================

@router.get("/users")
async def list_all_users(
    authorization: str = Header(...),
    org_id: Optional[UUID] = Query(default=None, description="Filter by organization"),
    email: Optional[str] = Query(default=None, description="Filter by email (partial match)"),
    is_locked: Optional[bool] = Query(default=None),
    is_blocked: Optional[bool] = Query(default=None),
    is_active: Optional[bool] = Query(default=None),
    deletion_pending: Optional[bool] = Query(default=None),
    created_after: Optional[datetime] = Query(default=None),
    limit: int = Query(default=50, le=500),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db_session),
):
    """List all users across all organizations (super admin only)."""
    await _require_super(db, authorization)

    q = select(User)
    if org_id:
        q = q.join(UserOrganization, UserOrganization.user_id == User.id).where(
            UserOrganization.org_id == org_id
        )
    if email:
        q = q.where(User.email.ilike(f"%{email}%"))
    if is_locked is not None:
        q = q.where(User.is_locked == is_locked)
    if is_blocked is not None:
        q = q.where(User.is_blocked == is_blocked)
    if is_active is not None:
        q = q.where(User.is_active == is_active)
        if is_active is False:
            # "inactive" means switched off, not closed and waiting to be erased (that is deletion_pending)
            q = q.where(User.deletion_requested_at.is_(None))
    if deletion_pending is not None:
        q = q.where(User.deletion_requested_at.is_not(None) if deletion_pending else User.deletion_requested_at.is_(None))
    if created_after:
        q = q.where(User.created_at >= created_after)

    q = q.order_by(desc(User.created_at)).offset(offset).limit(limit)
    result = await db.execute(q)
    users = result.scalars().all()
    counts = dict((await db.execute(
        select(UserOrganization.user_id, func.count()).where(
            UserOrganization.user_id.in_([u.id for u in users])
        ).group_by(UserOrganization.user_id)
    )).all()) if users else {}

    return [
        {
            "id": str(u.id),
            "email": u.email,
            "username": u.username,
            "display_name": u.display_name,
            "is_active": u.is_active,
            "is_locked": u.is_locked,
            "is_blocked": getattr(u, "is_blocked", False),
            "mfa_enabled": u.mfa_enabled,
            "last_login_at": u.last_login_at,
            "created_at": u.created_at,
            "deletion_requested_at": u.deletion_requested_at,
            "org_count": counts.get(u.id, 0),
        }
        for u in users
    ]


@router.get("/users/{user_id}")
async def get_user_detail(
    user_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """One person across the platform: profile, status, every organization and role (super admin only)."""
    await _require_super(db, authorization)
    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    memberships = (await db.execute(
        select(UserOrganization).options(selectinload(UserOrganization.organization))
        .where(UserOrganization.user_id == user_id)
    )).scalars().all()
    blocker = await db.get(User, user.blocked_by_id) if user.blocked_by_id else None
    pending = user.deletion_requested_at
    return {
        "id": str(user.id),
        "email": user.email,
        "username": user.username,
        "display_name": user.display_name,
        "is_active": user.is_active,
        "is_locked": user.is_locked,
        "is_blocked": bool(user.is_blocked),
        "blocked_reason": user.blocked_reason,
        "blocked_at": user.blocked_at,
        "blocked_by": blocker.email if blocker else None,
        "mfa_enabled": user.mfa_enabled,
        "last_login_at": user.last_login_at,
        "created_at": user.created_at,
        "deletion_requested_at": pending,
        "erase_on": pending + timedelta(days=account_deletion.GRACE_DAYS) if pending else None,
        "is_super_user": await AuthService.is_super_user(db, str(user.id)),
        "erased_with_account": await account_deletion.orgs_erased_with(db, user.id),
        "memberships": sorted((
            {
                "org_id": str(m.org_id),
                "org_name": m.organization.name if m.organization else str(m.org_id),
                "role": m.role,
                "is_active": m.is_active,
                "is_default": bool(m.is_default),
            }
            for m in memberships
        ), key=lambda m: m["org_name"].lower()),
    }


@router.get("/stats")
async def global_stats(
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """High-level platform statistics (super admin only)."""
    await _require_super(db, authorization)

    total_users = (await db.execute(select(func.count()).select_from(User))).scalar()
    active_users = (await db.execute(select(func.count()).select_from(User).where(User.is_active == True))).scalar()
    total_orgs = (await db.execute(select(func.count()).select_from(Organization))).scalar()
    locked_users = (await db.execute(select(func.count()).select_from(User).where(User.is_locked == True))).scalar()
    mfa_users = (await db.execute(select(func.count()).select_from(User).where(User.mfa_enabled == True))).scalar()

    return {
        "total_users": total_users,
        "active_users": active_users,
        "locked_users": locked_users,
        "mfa_enabled_users": mfa_users,
        "total_organizations": total_orgs,
    }


# ===========================================================================
# Audit Logs  — Phase 2.8
# ===========================================================================

@router.get("/orgs/{org_id}/audit-logs", response_model=list[AuditLogResponse])
async def list_audit_logs(
    org_id: UUID,
    authorization: str = Header(...),
    action: Optional[str] = Query(default=None),
    user_id: Optional[UUID] = Query(default=None),
    status: Optional[str] = Query(default=None),
    from_date: Optional[datetime] = Query(default=None),
    to_date: Optional[datetime] = Query(default=None),
    limit: int = Query(default=50, le=500),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db_session),
):
    """Query audit logs for an organization. Only owners and admins can access."""
    await _require_org_admin(db, authorization, org_id)

    q = select(AuditLog).where(AuditLog.org_id == org_id)
    if action:
        q = q.where(AuditLog.action == action)
    if user_id:
        q = q.where(AuditLog.user_id == user_id)
    if status:
        q = q.where(AuditLog.status == status)
    if from_date:
        q = q.where(AuditLog.created_at >= from_date)
    if to_date:
        q = q.where(AuditLog.created_at <= to_date)

    q = q.order_by(desc(AuditLog.created_at)).offset(offset).limit(limit)
    result = await db.execute(q)
    logs = result.scalars().all()
    return [
        AuditLogResponse(
            id=str(log.id),
            org_id=str(log.org_id) if log.org_id else None,
            user_id=str(log.user_id) if log.user_id else None,
            action=log.action,
            resource_type=log.resource_type,
            resource_id=log.resource_id,
            ip_address=log.ip_address,
            status=log.status,
            details=log.details,
            created_at=log.created_at,
        )
        for log in logs
    ]


@router.get("/orgs/{org_id}/audit-logs/summary")
async def audit_log_summary(
    org_id: UUID,
    authorization: str = Header(...),
    from_date: Optional[datetime] = Query(default=None),
    to_date: Optional[datetime] = Query(default=None),
    db: AsyncSession = Depends(get_db_session),
):
    """Aggregated audit log statistics — action counts, failure rates, top users."""
    await _require_org_admin(db, authorization, org_id)

    base_q = select(AuditLog).where(AuditLog.org_id == org_id)
    if from_date:
        base_q = base_q.where(AuditLog.created_at >= from_date)
    if to_date:
        base_q = base_q.where(AuditLog.created_at <= to_date)

    # Action counts
    action_counts_q = (
        select(AuditLog.action, func.count().label("cnt"))
        .where(AuditLog.org_id == org_id)
    )
    if from_date:
        action_counts_q = action_counts_q.where(AuditLog.created_at >= from_date)
    if to_date:
        action_counts_q = action_counts_q.where(AuditLog.created_at <= to_date)
    action_counts_q = action_counts_q.group_by(AuditLog.action).order_by(desc("cnt"))
    action_res = await db.execute(action_counts_q)
    action_counts = {row.action: row.cnt for row in action_res.all()}

    # Failure count
    fail_q = select(func.count()).select_from(AuditLog).where(
        AuditLog.org_id == org_id, AuditLog.status == "failure"
    )
    if from_date:
        fail_q = fail_q.where(AuditLog.created_at >= from_date)
    if to_date:
        fail_q = fail_q.where(AuditLog.created_at <= to_date)
    failure_count = (await db.execute(fail_q)).scalar()

    total = sum(action_counts.values())

    return {
        "total_events": total,
        "failure_count": failure_count,
        "failure_rate_pct": round(failure_count / total * 100, 1) if total else 0,
        "action_breakdown": action_counts,
    }


@router.get("/orgs/{org_id}/audit-logs/export")
async def export_audit_logs_csv(
    org_id: UUID,
    authorization: str = Header(...),
    from_date: Optional[datetime] = Query(default=None),
    to_date: Optional[datetime] = Query(default=None),
    limit: int = Query(default=5000, le=50000),
    db: AsyncSession = Depends(get_db_session),
):
    """Export audit logs as a CSV file (admin only)."""
    await _require_org_admin(db, authorization, org_id)

    q = select(AuditLog).where(AuditLog.org_id == org_id)
    if from_date:
        q = q.where(AuditLog.created_at >= from_date)
    if to_date:
        q = q.where(AuditLog.created_at <= to_date)
    q = q.order_by(desc(AuditLog.created_at)).limit(limit)

    result = await db.execute(q)
    logs = result.scalars().all()

    output = io.StringIO()
    writer = csv.DictWriter(
        output,
        fieldnames=["id", "created_at", "action", "status", "user_id",
                    "resource_type", "resource_id", "ip_address", "user_agent", "details"],
    )
    writer.writeheader()
    for log in logs:
        writer.writerow({
            "id": str(log.id),
            "created_at": log.created_at.isoformat() if log.created_at else "",
            "action": log.action,
            "status": log.status,
            "user_id": str(log.user_id) if log.user_id else "",
            "resource_type": log.resource_type or "",
            "resource_id": log.resource_id or "",
            "ip_address": log.ip_address or "",
            "user_agent": "",
            "details": str(log.details) if log.details else "",
        })

    output.seek(0)
    filename = f"audit_logs_{org_id}_{datetime.utcnow().strftime('%Y%m%d%H%M%S')}.csv"
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ===========================================================================
# Super-admin: organization views  (points 4 & 5)
# ===========================================================================

@router.get("/orgs")
async def list_all_organizations(
    authorization: str = Header(...),
    is_active: Optional[bool] = Query(default=None),
    search: Optional[str] = Query(default=None, description="Partial name/slug match"),
    limit: int = Query(default=50, le=500),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db_session),
):
    """List every organization on the platform (super admin only)."""
    await _require_super(db, authorization)

    q = select(Organization)
    if is_active is not None:
        q = q.where(Organization.is_active == is_active)
    if search:
        q = q.where(
            Organization.name.ilike(f"%{search}%") | Organization.slug.ilike(f"%{search}%")
        )
    q = q.order_by(Organization.name).offset(offset).limit(limit)
    result = await db.execute(q)
    orgs = result.scalars().all()
    counts = dict((await db.execute(
        select(UserOrganization.org_id, func.count()).where(
            UserOrganization.org_id.in_([o.id for o in orgs]), UserOrganization.is_active == True,  # noqa: E712
        ).group_by(UserOrganization.org_id)
    )).all()) if orgs else {}
    platform_id = str(get_settings().PLATFORM_ORG_ID or "").strip()

    return [
        {
            "id": str(o.id),
            "name": o.name,
            "member_count": counts.get(o.id, 0),
            "is_platform": str(o.id) == platform_id,
            "slug": o.slug,
            "description": o.description,
            "is_active": o.is_active,
            "mfa_required": o.mfa_required or False,
            "created_at": o.created_at,
            "updated_at": o.updated_at,
        }
        for o in orgs
    ]


@router.get("/orgs/{org_id}/detail")
async def get_organization_detail(
    org_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Full org snapshot — members, apps, invite counts, and recent audit activity.
    Super admin: any org. Org admin: only their own org.
    """
    info = AuthService.verify_and_get_user(authorization)
    if not info:
        raise HTTPException(status_code=401, detail="Authentication required")

    is_super = await AuthService.is_super_user(db, info["user_id"], info.get("org_id"))
    is_admin = await AuthService.is_org_admin(db, info["user_id"], org_id)
    if not is_super and not is_admin:
        raise HTTPException(status_code=403, detail="Organization admin access required")

    org_result = await db.execute(select(Organization).where(Organization.id == org_id))
    org = org_result.scalar_one_or_none()
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")

    members_result = await db.execute(
        select(UserOrganization)
        .options(selectinload(UserOrganization.user))
        .where(UserOrganization.org_id == org_id)
    )
    members = members_result.scalars().all()

    apps_result = await db.execute(
        select(RegisteredApp).where(RegisteredApp.organization_id == org_id)
    )
    apps = apps_result.scalars().all()

    recent_activity_result = await db.execute(
        select(AuditLog)
        .where(AuditLog.org_id == org_id)
        .order_by(desc(AuditLog.created_at))
        .limit(10)
    )
    recent_activity = recent_activity_result.scalars().all()

    return {
        "id": str(org.id),
        "name": org.name,
        "slug": org.slug,
        "description": org.description,
        "is_active": org.is_active,
        "mfa_required": org.mfa_required or False,
        "created_at": org.created_at,
        "updated_at": org.updated_at,
        "member_count": len(members),
        "active_member_count": sum(1 for m in members if m.is_active),
        "members": [
            {
                "user_id": str(m.user_id),
                "email": m.user.email if m.user else None,
                "username": m.user.username if m.user else None,
                "display_name": m.user.display_name if m.user else None,
                "role": m.role,
                "is_active": m.is_active,
                "joined_at": m.joined_at,
            }
            for m in members
        ],
        "app_count": len(apps),
        "apps": [
            {
                "id": str(a.id),
                "app_name": a.app_name,
                "app_type": a.app_type,
                "is_active": a.is_active,
                "created_at": a.created_at,
            }
            for a in apps
        ],
        "recent_activity": [
            {
                "action": log.action,
                "status": log.status,
                "user_id": str(log.user_id) if log.user_id else None,
                "created_at": log.created_at,
            }
            for log in recent_activity
        ],
    }



# ===========================================================================
# Account actions  (super admin only)
# ===========================================================================

class ReasonRequest(BaseModel):
    reason: str = Field(..., min_length=1, max_length=255)


async def _target(db, user_id: UUID) -> User:
    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return user


@router.post("/users/{user_id}/block")
async def block_account(user_id: UUID, data: ReasonRequest, authorization: str = Header(...),
                        db: AsyncSession = Depends(get_db_session)):
    """Block the whole account: no sign-in anywhere, every session ended (super admin only)."""
    info = await _require_super(db, authorization)
    user = await _target(db, user_id)
    # blocking a super user (or yourself) could leave nobody able to run the platform
    if str(user_id) == info["user_id"]:
        raise HTTPException(status_code=400, detail="You cannot block your own account")
    if await AuthService.is_super_user(db, str(user_id)):
        raise HTTPException(status_code=409, detail="This person runs the platform; remove their super_user role first")
    targets = await WebhookService.resolve_user_targets(db, user_id)
    user.is_blocked = True
    user.blocked_reason = data.reason
    user.blocked_at = datetime.utcnow()
    user.blocked_by_id = UUID(info["user_id"])
    for t in (await db.execute(select(RefreshToken).where(
            RefreshToken.user_id == user_id, RefreshToken.is_revoked == False))).scalars().all():  # noqa: E712
        t.is_revoked = True
    await AuditService.log(db, "user.blocked", user_id=UUID(info["user_id"]), resource_type="user",
                           resource_id=str(user_id), details={"reason": data.reason})
    await db.commit()
    WebhookService.dispatch_app_event(targets, "user.blocked", {"user_id": str(user_id)})
    return {"message": "Account blocked"}


@router.post("/users/{user_id}/unblock")
async def unblock_account(user_id: UUID, authorization: str = Header(...),
                          db: AsyncSession = Depends(get_db_session)):
    """Lift a block (super admin only). A pending deletion stays pending."""
    info = await _require_super(db, authorization)
    user = await _target(db, user_id)
    user.is_blocked = False
    user.blocked_reason = None
    user.blocked_at = None
    user.blocked_by_id = None
    await AuditService.log(db, "user.unblocked", user_id=UUID(info["user_id"]), resource_type="user",
                           resource_id=str(user_id))
    await db.commit()
    return {"message": "Account unblocked"}


@router.post("/users/{user_id}/deletion")
async def close_account(user_id: UUID, data: ReasonRequest, authorization: str = Header(...),
                        db: AsyncSession = Depends(get_db_session)):
    """Close the account now and erase it after the waiting period unless kept (super admin only)."""
    info = await _require_super(db, authorization)
    if str(user_id) == info["user_id"]:
        raise HTTPException(status_code=400, detail="You cannot close your own account here")
    user = await _target(db, user_id)
    if await AuthService.is_super_user(db, str(user_id)):
        raise HTTPException(status_code=409, detail="This person runs the platform; remove their super_user role first")
    if user.deletion_requested_at is not None:
        erase_on = user.deletion_requested_at + timedelta(days=account_deletion.GRACE_DAYS)
        raise HTTPException(status_code=409, detail=f"Already closed; it will be erased on {erase_on:%d %b %Y}")
    blocking = await account_deletion.orgs_to_hand_over(db, user_id)
    if blocking:
        raise HTTPException(status_code=409, detail={"code": "hand_over_first", "organizations": blocking})
    erased = await account_deletion.orgs_erased_with(db, user_id)
    erase_on = await account_deletion.close_account(db, user, by_admin=True, reason=data.reason,
                                                    actor_id=UUID(info["user_id"]))
    return {"erase_on": erase_on.isoformat() + "Z", "grace_days": account_deletion.GRACE_DAYS,
            "erased_with_account": erased}


@router.post("/users/{user_id}/restore")
async def restore_account(user_id: UUID, authorization: str = Header(...),
                          db: AsyncSession = Depends(get_db_session)):
    """Reopen an account closed for deletion (super admin only). A block, if any, stays."""
    info = await _require_super(db, authorization)
    user = await _target(db, user_id)
    if user.deletion_requested_at is None:
        raise HTTPException(status_code=409, detail="This account is not waiting to be erased")
    await account_deletion.restore(db, user, UUID(info["user_id"]))
    return {"message": "Account restored"}
