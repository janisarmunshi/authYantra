"""Per-app role -> permission catalog, editable by org admins."""
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db_session
from models import AppRolePermission, RegisteredApp
from routes.organizations import _assert_org_admin, _require_admin
from services.auth_service import AuthService

router = APIRouter(tags=["app-roles"])


class RolePermissionsBody(BaseModel):
    permissions: list[str]

    @field_validator("permissions")
    @classmethod
    def _check_permissions(cls, v: list[str]) -> list[str]:
        # keep the access token small: bounded count/length, no blanks, de-duplicated in order
        if len(v) > 50:
            raise ValueError("at most 50 permissions")
        for item in v:
            if not item or len(item) > 100:
                raise ValueError("each permission must be 1-100 characters")
        return list(dict.fromkeys(v))


async def _guard(db: AsyncSession, authorization: str, org_id: UUID, app_id: UUID) -> None:
    user_id = _require_admin(AuthService.verify_and_get_user(authorization))
    await _assert_org_admin(db, user_id, org_id)
    app = (await db.execute(
        select(RegisteredApp).where(RegisteredApp.id == app_id, RegisteredApp.organization_id == org_id)
    )).scalar_one_or_none()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")


@router.get("/orgs/{org_id}/apps/{app_id}/role-permissions")
async def list_role_permissions(
    org_id: UUID, app_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    await _guard(db, authorization, org_id, app_id)
    rows = (await db.execute(
        select(AppRolePermission).where(AppRolePermission.app_id == app_id)
    )).scalars().all()
    return {r.role: list(r.permissions or []) for r in rows}


@router.put("/orgs/{org_id}/apps/{app_id}/role-permissions/{role}")
async def put_role_permissions(
    org_id: UUID, app_id: UUID, role: str, body: RolePermissionsBody,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    await _guard(db, authorization, org_id, app_id)
    if not role or len(role) > 50:
        raise HTTPException(status_code=422, detail="role must be 1-50 characters")
    row = (await db.execute(
        select(AppRolePermission).where(
            AppRolePermission.app_id == app_id, AppRolePermission.role == role
        )
    )).scalar_one_or_none()
    if row:
        row.permissions = body.permissions
    else:
        db.add(AppRolePermission(app_id=app_id, role=role, permissions=body.permissions))
    await db.commit()
    return {"role": role, "permissions": body.permissions}


@router.delete("/orgs/{org_id}/apps/{app_id}/role-permissions/{role}")
async def delete_role_permissions(
    org_id: UUID, app_id: UUID, role: str,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    await _guard(db, authorization, org_id, app_id)
    row = (await db.execute(
        select(AppRolePermission).where(
            AppRolePermission.app_id == app_id, AppRolePermission.role == role
        )
    )).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Role permissions not found")
    await db.delete(row)
    await db.commit()
    return {"deleted": role}
