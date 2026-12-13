"""
Tenant orgs for registered apps.

An app (e.g. WorthWise) is registered under a platform org, but its users act
inside their own tenant orgs, linked to the app through ``app_tenants``. The
platform org that owns the app registration is never a fallback tenant.
"""
import logging
from typing import Optional
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from models import (
    AppRolePermission, AppTenant, Organization, RegisteredApp, Role, User,
    UserOrganization, user_roles_table,
)
from services.audit_service import AuditService

logger = logging.getLogger(__name__)

WORTHWISE_ORG_ROLES = {"owner", "admin", "editor", "member", "viewer", "auditor"}


class TenantService:

    @staticmethod
    async def _create_org_with_owner(
        db: AsyncSession,
        *,
        user_id: UUID,
        name: str,
        slug: str,
        description: Optional[str] = None,
    ) -> Organization:
        """Create an org with ``user_id`` as owner, plus its system roles.

        Flushes but never commits; the caller owns the transaction.
        """
        is_first = (await db.execute(
            select(UserOrganization.org_id).where(UserOrganization.user_id == user_id).limit(1)
        )).first() is None

        org_id = uuid4()
        org = Organization(id=org_id, name=name, slug=slug, description=description)
        db.add(org)
        db.add(UserOrganization(user_id=user_id, org_id=org_id, role="owner", is_default=is_first))

        admin_role = Role(
            organization_id=org_id,
            name="admin",
            description="Organization administrator",
            permissions={"*": ["read", "write", "delete", "modify"]},
            is_system=True,
        )
        user_role = Role(
            organization_id=org_id,
            name="user",
            description="Standard organization user",
            permissions={},
            is_system=True,
        )
        db.add_all([admin_role, user_role])

        if is_first:
            user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
            if user:
                user.organization_id = org_id
        await db.flush()
        await db.execute(insert(user_roles_table).values(user_id=user_id, role_id=admin_role.id))
        return org

    @staticmethod
    async def _find_linked_membership_org(
        db: AsyncSession, *, app_id: UUID, user_id: UUID
    ) -> Optional[UUID]:
        """The user's preferred active membership among orgs linked to the app."""
        return (await db.execute(
            select(UserOrganization.org_id)
            .join(AppTenant, AppTenant.org_id == UserOrganization.org_id)
            .join(Organization, Organization.id == UserOrganization.org_id)
            .where(
                AppTenant.app_id == app_id,
                Organization.is_active == True,  # noqa: E712
                UserOrganization.user_id == user_id,
                UserOrganization.is_active == True,  # noqa: E712
            )
            .order_by(UserOrganization.is_default.desc(), UserOrganization.joined_at.asc())
            .limit(1)
        )).scalar_one_or_none()

    @staticmethod
    async def is_linked_member(
        db: AsyncSession, *, app_id: UUID, user_id: UUID, org_id: UUID
    ) -> bool:
        """True when ``org_id`` is linked to the app and the user is an active member."""
        return (await db.execute(
            select(UserOrganization.org_id)
            .join(AppTenant, AppTenant.org_id == UserOrganization.org_id)
            .join(Organization, Organization.id == UserOrganization.org_id)
            .where(
                AppTenant.app_id == app_id,
                Organization.is_active == True,  # noqa: E712
                AppTenant.org_id == org_id,
                UserOrganization.user_id == user_id,
                UserOrganization.is_active == True,  # noqa: E712
            )
        )).first() is not None

    @staticmethod
    async def ensure_tenant_org(db: AsyncSession, *, app: RegisteredApp, user: User) -> UUID:
        """Return the org the user acts in for ``app``, provisioning one if allowed.

        Flushes but never commits; the caller owns the transaction.
        """
        org_id = await TenantService._find_linked_membership_org(db, app_id=app.id, user_id=user.id)
        if org_id is not None:
            return org_id
        if not app.auto_provision_org:
            raise HTTPException(status_code=403, detail="no organization for this application")

        name = user.display_name or user.email.split("@", 1)[0]
        try:
            async with db.begin_nested():
                org = await TenantService._create_org_with_owner(
                    db, user_id=user.id, name=name, slug=f"ww-{user.id}",
                )
                db.add(AppTenant(app_id=app.id, org_id=org.id, provisioned_for_user_id=user.id))
                await AuditService.log(
                    db, "org.auto_provisioned", org_id=org.id, user_id=user.id,
                    resource_type="org", resource_id=str(org.id),
                    details={"app_id": str(app.id)},
                )
                await db.flush()
            return org.id
        except IntegrityError:
            # A concurrent first login won the race; reuse the org it provisioned.
            # Relies on READ COMMITTED (the Postgres default): after the savepoint
            # rollback this re-select must see the winner's committed row.
            existing = (await db.execute(
                select(AppTenant.org_id).where(
                    AppTenant.app_id == app.id,
                    AppTenant.provisioned_for_user_id == user.id,
                )
            )).scalar_one_or_none()
            if existing is None:
                raise
            # The collision can also be the user's own earlier org whose membership
            # (or the org itself) was since deactivated: never bind to that.
            if not await TenantService.is_linked_member(
                db, app_id=app.id, user_id=user.id, org_id=existing,
            ):
                raise HTTPException(status_code=403, detail="no organization for this application")
            logger.info("tenant org for user %s already provisioned concurrently", user.id)
            return existing

    @staticmethod
    async def assignable_roles(db: AsyncSession, org_id: UUID) -> Optional[set]:
        """Roles an org may hand out: None when it is no app's tenant (any role goes), else the built-in
        roles of the catalogs it uses plus its own custom roles."""
        app_ids = (await db.execute(
            select(AppTenant.app_id).where(AppTenant.org_id == org_id)
        )).scalars().all()
        if not app_ids:
            return None
        roles = set((await db.execute(
            select(AppRolePermission.role).where(
                AppRolePermission.app_id.in_(app_ids),
                AppRolePermission.org_id.is_(None) | (AppRolePermission.org_id == org_id),
            )
        )).scalars().all())
        return roles or None

    @staticmethod
    async def is_tenant_org(db: AsyncSession, org_id: UUID) -> Optional[RegisteredApp]:
        """First app linked to ``org_id`` that has a role catalog, else None."""
        has_catalog = (
            select(AppRolePermission.id).where(AppRolePermission.app_id == RegisteredApp.id).exists()
        )
        return (await db.execute(
            select(RegisteredApp)
            .join(AppTenant, AppTenant.app_id == RegisteredApp.id)
            .where(AppTenant.org_id == org_id, has_catalog)
            .order_by(AppTenant.created_at.asc())
            .limit(1)
        )).scalar_one_or_none()
