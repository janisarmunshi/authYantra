"""Direct user endpoint permissions (CRUDX) + effective permission resolution."""
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db_session
from models import RegisteredEndpoint, UserEndpointPermission
from schemas import (
    EffectivePermissionResponse,
    UserEndpointPermissionCreate,
    UserEndpointPermissionResponse,
    UserEndpointPermissionUpdate,
)
from services.auth_service import AuthService
from services.audit_service import AuditService
from services.permission_service import get_effective_permissions

router = APIRouter(tags=["permissions"])


async def _assert_admin(db, user_info: dict | None, org_id: UUID):
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    is_super = await AuthService.is_super_user(db, user_info["user_id"], user_info.get("org_id"))
    is_admin = await AuthService.is_org_admin(db, user_info["user_id"], org_id)
    if not is_super and not is_admin:
        raise HTTPException(status_code=403, detail="Organization admin access required")


# ---------------------------------------------------------------------------
# Direct endpoint permission CRUD
# ---------------------------------------------------------------------------

@router.get("/orgs/{org_id}/users/{user_id}/permissions",
            response_model=list[UserEndpointPermissionResponse])
async def list_user_permissions(
    org_id: UUID,
    user_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = AuthService.verify_and_get_user(authorization)
    await _assert_admin(db, user_info, org_id)

    result = await db.execute(
        select(UserEndpointPermission).where(
            UserEndpointPermission.user_id == user_id,
            UserEndpointPermission.org_id == org_id,
        )
    )
    return result.scalars().all()


@router.post("/orgs/{org_id}/users/{user_id}/permissions",
             response_model=UserEndpointPermissionResponse)
async def grant_permission(
    org_id: UUID,
    user_id: UUID,
    data: UserEndpointPermissionCreate,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = AuthService.verify_and_get_user(authorization)
    await _assert_admin(db, user_info, org_id)

    # Validate endpoint belongs to this org
    ep_result = await db.execute(
        select(RegisteredEndpoint).where(
            RegisteredEndpoint.id == data.endpoint_id,
            RegisteredEndpoint.organization_id == org_id,
        )
    )
    if not ep_result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Endpoint not found in this organization")

    # Upsert
    existing_result = await db.execute(
        select(UserEndpointPermission).where(
            UserEndpointPermission.user_id == user_id,
            UserEndpointPermission.endpoint_id == data.endpoint_id,
        )
    )
    perm = existing_result.scalar_one_or_none()
    if perm:
        perm.can_create = data.can_create
        perm.can_read = data.can_read
        perm.can_update = data.can_update
        perm.can_delete = data.can_delete
        perm.can_execute = data.can_execute
        perm.granted_by = UUID(user_info["user_id"])
    else:
        perm = UserEndpointPermission(
            user_id=user_id,
            endpoint_id=data.endpoint_id,
            org_id=org_id,
            can_create=data.can_create,
            can_read=data.can_read,
            can_update=data.can_update,
            can_delete=data.can_delete,
            can_execute=data.can_execute,
            granted_by=UUID(user_info["user_id"]),
        )
        db.add(perm)

    await AuditService.log(
        db, "permission.grant",
        org_id=org_id,
        user_id=UUID(user_info["user_id"]),
        resource_type="user",
        resource_id=str(user_id),
        details={"endpoint_id": str(data.endpoint_id), "flags": {
            "create": data.can_create, "read": data.can_read,
            "update": data.can_update, "delete": data.can_delete,
            "execute": data.can_execute,
        }},
    )
    await db.commit()
    await db.refresh(perm)
    return perm


@router.patch("/orgs/{org_id}/users/{user_id}/permissions/{perm_id}",
              response_model=UserEndpointPermissionResponse)
async def update_permission(
    org_id: UUID,
    user_id: UUID,
    perm_id: UUID,
    data: UserEndpointPermissionUpdate,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = AuthService.verify_and_get_user(authorization)
    await _assert_admin(db, user_info, org_id)

    result = await db.execute(
        select(UserEndpointPermission).where(
            UserEndpointPermission.id == perm_id,
            UserEndpointPermission.user_id == user_id,
            UserEndpointPermission.org_id == org_id,
        )
    )
    perm = result.scalar_one_or_none()
    if not perm:
        raise HTTPException(status_code=404, detail="Permission not found")

    if data.can_create is not None:
        perm.can_create = data.can_create
    if data.can_read is not None:
        perm.can_read = data.can_read
    if data.can_update is not None:
        perm.can_update = data.can_update
    if data.can_delete is not None:
        perm.can_delete = data.can_delete
    if data.can_execute is not None:
        perm.can_execute = data.can_execute

    await db.commit()
    await db.refresh(perm)
    return perm


@router.delete("/orgs/{org_id}/users/{user_id}/permissions/{perm_id}")
async def revoke_permission(
    org_id: UUID,
    user_id: UUID,
    perm_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = AuthService.verify_and_get_user(authorization)
    await _assert_admin(db, user_info, org_id)

    result = await db.execute(
        select(UserEndpointPermission).where(
            UserEndpointPermission.id == perm_id,
            UserEndpointPermission.user_id == user_id,
            UserEndpointPermission.org_id == org_id,
        )
    )
    perm = result.scalar_one_or_none()
    if not perm:
        raise HTTPException(status_code=404, detail="Permission not found")

    await db.delete(perm)
    await AuditService.log(
        db, "permission.revoke",
        org_id=org_id, user_id=UUID(user_info["user_id"]),
        resource_type="user", resource_id=str(user_id),
    )
    await db.commit()
    return {"message": "Permission revoked"}


# ---------------------------------------------------------------------------
# Effective permissions
# ---------------------------------------------------------------------------

@router.get("/orgs/{org_id}/users/{user_id}/effective-permissions",
            response_model=list[EffectivePermissionResponse])
async def get_user_effective_permissions(
    org_id: UUID,
    user_id: UUID,
    endpoint_id: Optional[UUID] = Query(default=None),
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Return the resolved (effective) CRUDX permissions for a user.
    Priority: admin_override > direct > role > none.
    """
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")

    # Allow admins OR the user themselves to view their own effective permissions
    requester_id = user_info["user_id"]
    is_admin = await AuthService.is_org_admin(db, requester_id, org_id)
    if not is_admin and str(user_id) != requester_id:
        raise HTTPException(status_code=403, detail="Access denied")

    results = await get_effective_permissions(db, user_id, org_id, endpoint_id)
    return [EffectivePermissionResponse(**r) for r in results]
