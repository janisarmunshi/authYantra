"""Per-app role -> permission catalog, editable by org admins.

The app's own organization edits the built-in catalog (org_id NULL). A tenant organization edits only its
own rows: new roles, or its version of a built-in role. Deleting a tenant's version restores the built-in.
"""
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db_session
from models import AppRolePermission, AppTenant, RegisteredApp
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


async def _guard(db: AsyncSession, authorization: str, org_id: UUID, app_id: UUID) -> Optional[UUID]:
    """Admin of the org, and the org owns the app or is one of its tenants.

    Returns the org whose rows the caller edits: None (built-in catalog) for the app's own org.
    """
    user_id = _require_admin(AuthService.verify_and_get_user(authorization))
    await _assert_org_admin(db, user_id, org_id)
    app = (await db.execute(select(RegisteredApp).where(RegisteredApp.id == app_id))).scalar_one_or_none()
    if app is not None and app.organization_id == org_id:
        return None
    tenant = None
    if app is not None:
        tenant = (await db.execute(select(AppTenant).where(
            AppTenant.app_id == app_id, AppTenant.org_id == org_id))).scalar_one_or_none()
    if tenant is None:
        raise HTTPException(status_code=404, detail="Application not found")
    return org_id


async def _rows(db: AsyncSession, app_id: UUID, scope: Optional[UUID]):
    builtin = (await db.execute(select(AppRolePermission).where(
        AppRolePermission.app_id == app_id, AppRolePermission.org_id.is_(None)))).scalars().all()
    own = [] if scope is None else (await db.execute(select(AppRolePermission).where(
        AppRolePermission.app_id == app_id, AppRolePermission.org_id == scope))).scalars().all()
    return builtin, own


def _row_filter(app_id: UUID, scope: Optional[UUID], role: str):
    org_cond = AppRolePermission.org_id.is_(None) if scope is None else AppRolePermission.org_id == scope
    return (AppRolePermission.app_id == app_id, AppRolePermission.role == role, org_cond)


@router.get("/orgs/{org_id}/apps/{app_id}/role-permissions")
async def list_role_permissions(
    org_id: UUID, app_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """Effective role -> permissions for this org."""
    scope = await _guard(db, authorization, org_id, app_id)
    builtin, own = await _rows(db, app_id, scope)
    out = {r.role: list(r.permissions or []) for r in builtin}
    out.update({r.role: list(r.permissions or []) for r in own})
    return out


@router.get("/orgs/{org_id}/apps/{app_id}/role-catalog")
async def role_catalog(
    org_id: UUID, app_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """Every role this org can assign: built-in ones (maybe edited here) and its own."""
    scope = await _guard(db, authorization, org_id, app_id)
    builtin, own = await _rows(db, app_id, scope)
    mine = {r.role: r for r in own}
    out = []
    for r in builtin:
        edit = mine.pop(r.role, None)
        out.append({"role": r.role, "permissions": list((edit or r).permissions or []),
                    "builtin": True, "customized": edit is not None,
                    "default_permissions": list(r.permissions or [])})
    for role, r in sorted(mine.items()):
        out.append({"role": role, "permissions": list(r.permissions or []), "builtin": False,
                    "customized": False, "default_permissions": []})
    return out


@router.put("/orgs/{org_id}/apps/{app_id}/role-permissions/{role}")
async def put_role_permissions(
    org_id: UUID, app_id: UUID, role: str, body: RolePermissionsBody,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    scope = await _guard(db, authorization, org_id, app_id)
    if not role or len(role) > 50:
        raise HTTPException(status_code=422, detail="role must be 1-50 characters")
    row = (await db.execute(select(AppRolePermission).where(*_row_filter(app_id, scope, role)))).scalar_one_or_none()
    if row:
        row.permissions = body.permissions
    else:
        db.add(AppRolePermission(app_id=app_id, org_id=scope, role=role, permissions=body.permissions))
    await db.commit()
    return {"role": role, "permissions": body.permissions}


@router.delete("/orgs/{org_id}/apps/{app_id}/role-permissions/{role}")
async def delete_role_permissions(
    org_id: UUID, app_id: UUID, role: str,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """Delete this org's role, or its edit of a built-in role (which then applies again)."""
    scope = await _guard(db, authorization, org_id, app_id)
    row = (await db.execute(select(AppRolePermission).where(*_row_filter(app_id, scope, role)))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Role permissions not found")
    await db.delete(row)
    await db.commit()
    return {"deleted": role}
