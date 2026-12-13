"""
Effective permission resolution.

Priority order:
  1. Organization Admin override  → full CRUDX on all endpoints in the org
  2. Direct UserEndpointPermission → per-endpoint CRUDX flags set explicitly for the user
  3. Role-based permissions        → union of all CRUDX flags from the user's assigned roles
  4. No access                    → all flags False
"""
from typing import Optional
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from models import (
    ADMIN_ROLES, AppRolePermission, RegisteredEndpoint, Role, User,
    UserEndpointPermission, UserOrganization, user_roles_table,
)


EMPTY_CRUDX = {
    "can_create": False, "can_read": False,
    "can_update": False, "can_delete": False, "can_execute": False,
}
FULL_CRUDX = {k: True for k in EMPTY_CRUDX}


async def get_effective_permissions(
    db: AsyncSession,
    user_id: UUID,
    org_id: UUID,
    endpoint_id: Optional[UUID] = None,
) -> list[dict]:
    """
    Return effective CRUDX permissions for all endpoints in the org (or a single
    endpoint if endpoint_id is provided).

    Each entry in the returned list has:
      endpoint_id, endpoint_path, endpoint_method, source, can_*, ...
    """
    # 1. Check if org admin
    m_result = await db.execute(
        select(UserOrganization).where(
            UserOrganization.user_id == user_id,
            UserOrganization.org_id == org_id,
            UserOrganization.is_active == True,
        )
    )
    membership = m_result.scalar_one_or_none()
    is_admin = membership and membership.role in ADMIN_ROLES

    # 2. Fetch endpoints
    ep_q = select(RegisteredEndpoint).where(RegisteredEndpoint.organization_id == org_id)
    if endpoint_id:
        ep_q = ep_q.where(RegisteredEndpoint.id == endpoint_id)
    ep_result = await db.execute(ep_q)
    endpoints = ep_result.scalars().all()

    if not endpoints:
        return []

    # 3. If admin → full access on all endpoints
    if is_admin:
        return [
            {
                "endpoint_id": str(ep.id),
                "endpoint_path": ep.endpoint,
                "endpoint_method": ep.method,
                "source": "admin_override",
                **FULL_CRUDX,
            }
            for ep in endpoints
        ]

    # 4. Fetch direct user permissions
    direct_q = select(UserEndpointPermission).where(
        UserEndpointPermission.user_id == user_id,
        UserEndpointPermission.org_id == org_id,
    )
    if endpoint_id:
        direct_q = direct_q.where(UserEndpointPermission.endpoint_id == endpoint_id)
    direct_result = await db.execute(direct_q)
    direct_map: dict[UUID, UserEndpointPermission] = {
        p.endpoint_id: p for p in direct_result.scalars().all()
    }

    # 5. Fetch role-based permissions
    # Get the user's roles in this org via user_roles_table (join with Role.organization_id)
    roles_result = await db.execute(
        select(Role)
        .join(user_roles_table, user_roles_table.c.role_id == Role.id)
        .where(
            user_roles_table.c.user_id == user_id,
            Role.organization_id == org_id,
            Role.is_active == True,
        )
    )
    roles = roles_result.scalars().all()

    # Build a merged role-permission map: {endpoint_id_str: {can_*: bool}}
    role_perm_map: dict[str, dict] = {}
    for role in roles:
        perms = role.permissions or {}
        for ep_id_str, flags in perms.items():
            if ep_id_str not in role_perm_map:
                role_perm_map[ep_id_str] = dict(EMPTY_CRUDX)
            for action in ("can_create", "can_read", "can_update", "can_delete", "can_execute"):
                short = action.replace("can_", "")
                if flags.get(short) or flags.get(action):
                    role_perm_map[ep_id_str][action] = True

    # 6. Build result
    results = []
    for ep in endpoints:
        ep_id_str = str(ep.id)

        # Direct permission takes precedence over role
        if ep.id in direct_map:
            p = direct_map[ep.id]
            results.append({
                "endpoint_id": ep_id_str,
                "endpoint_path": ep.endpoint,
                "endpoint_method": ep.method,
                "source": "direct",
                "can_create": p.can_create,
                "can_read": p.can_read,
                "can_update": p.can_update,
                "can_delete": p.can_delete,
                "can_execute": p.can_execute,
            })
        elif ep_id_str in role_perm_map:
            results.append({
                "endpoint_id": ep_id_str,
                "endpoint_path": ep.endpoint,
                "endpoint_method": ep.method,
                "source": "role",
                **role_perm_map[ep_id_str],
            })
        else:
            results.append({
                "endpoint_id": ep_id_str,
                "endpoint_path": ep.endpoint,
                "endpoint_method": ep.method,
                "source": "none",
                **EMPTY_CRUDX,
            })

    return results


class PermissionService:
    """Resolve per-app claims (org role, catalog permissions, product admin) for a user."""

    @staticmethod
    async def role_permissions(db: AsyncSession, app_id: UUID, org_id: Optional[UUID], role: str) -> list[str]:
        """The org's own row for the role if it has one, else the built-in row; [] for an unknown role."""
        rows = (await db.execute(
            select(AppRolePermission.org_id, AppRolePermission.permissions).where(
                AppRolePermission.app_id == app_id,
                AppRolePermission.role == role,
                (AppRolePermission.org_id == org_id) | AppRolePermission.org_id.is_(None),
            )
        )).all()
        chosen = next((p for o, p in rows if o is not None), None)
        if chosen is None:
            chosen = next((p for o, p in rows if o is None), None)
        return list(chosen or [])

    @staticmethod
    async def resolve(
        db: AsyncSession,
        *,
        app_id: UUID,
        user_id: UUID,
        org_id: Optional[UUID],
    ) -> tuple[Optional[str], list[str], bool]:
        from services.auth_service import AuthService  # local import: avoid cycles

        user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        # product_admin: platform super user only (super_user role of PLATFORM_ORG_ID, R31)
        product_admin = False
        if user is not None:
            product_admin = await AuthService.is_super_user(db, user_id)

        org_role: Optional[str] = None
        if org_id is not None:
            org_role = (await db.execute(
                select(UserOrganization.role).where(
                    UserOrganization.user_id == user_id,
                    UserOrganization.org_id == org_id,
                    UserOrganization.is_active == True,  # noqa: E712
                )
            )).scalar_one_or_none()

        permissions: list[str] = []
        if org_role is not None:
            permissions = await PermissionService.role_permissions(db, app_id, org_id, org_role)

        return org_role, permissions, product_admin
