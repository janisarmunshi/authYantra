"""Role Catalog and Endpoint Catalog management routes.

Role Catalog   — a named bundle of roles assigned to a user in one operation.
Endpoint Catalog — a named bundle of endpoints with CRUDX flags for bulk
                   permission assignment.
"""
import uuid as _uuid
from datetime import datetime
from typing import List
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from database import get_db_session
from models import (
    EndpointCatalog, EndpointCatalogEntry,
    OrgRateLimit, RegisteredEndpoint, Role,
    RoleCatalog, RoleCatalogEntry,
    UserEndpointPermission, UserOrganization,
)
from schemas import (
    EndpointCatalogCreate, EndpointCatalogResponse, EndpointCatalogUpdate,
    EndpointCatalogEntrySchema,
    OrgRateLimitResponse, OrgRateLimitUpdate,
    RoleCatalogCreate, RoleCatalogResponse, RoleCatalogUpdate,
    RoleCatalogEntryAdd,
)
from services.auth_service import AuthService
from services.audit_service import AuditService

router = APIRouter(tags=["catalogs", "rate-limits"])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

async def _require_org_admin(db, authorization: str, org_id: UUID):
    user_info = AuthService.verify_and_get_user(authorization)
    if not user_info:
        raise HTTPException(status_code=401, detail="Authentication required")
    is_super = await AuthService.is_super_user(db, user_info["user_id"], None)
    is_admin = await AuthService.is_org_admin(db, user_info["user_id"], org_id)
    if not is_super and not is_admin:
        raise HTTPException(status_code=403, detail="Organization admin access required")
    return user_info


def _catalog_response(cat: RoleCatalog) -> RoleCatalogResponse:
    return RoleCatalogResponse(
        id=cat.id,
        organization_id=cat.organization_id,
        name=cat.name,
        description=cat.description,
        is_active=cat.is_active,
        role_ids=[e.role_id for e in (cat.entries or [])],
        created_at=cat.created_at,
        updated_at=cat.updated_at,
    )


def _ep_catalog_response(cat: EndpointCatalog) -> EndpointCatalogResponse:
    return EndpointCatalogResponse(
        id=cat.id,
        organization_id=cat.organization_id,
        name=cat.name,
        description=cat.description,
        is_active=cat.is_active,
        entries=[
            EndpointCatalogEntrySchema(
                endpoint_id=e.endpoint_id,
                can_create=e.can_create,
                can_read=e.can_read,
                can_update=e.can_update,
                can_delete=e.can_delete,
                can_execute=e.can_execute,
            )
            for e in (cat.entries or [])
        ],
        created_at=cat.created_at,
        updated_at=cat.updated_at,
    )


# ===========================================================================
# Role Catalogs
# ===========================================================================

@router.post("/orgs/{org_id}/role-catalogs", response_model=RoleCatalogResponse)
async def create_role_catalog(
    org_id: UUID,
    data: RoleCatalogCreate,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = await _require_org_admin(db, authorization, org_id)

    # Validate all role_ids belong to this org
    if data.role_ids:
        roles_res = await db.execute(
            select(Role).where(Role.id.in_(data.role_ids), Role.organization_id == org_id)
        )
        found_ids = {r.id for r in roles_res.scalars().all()}
        missing = set(data.role_ids) - found_ids
        if missing:
            raise HTTPException(status_code=400, detail=f"Roles not found in org: {missing}")

    cat = RoleCatalog(
        organization_id=org_id,
        name=data.name,
        description=data.description,
        created_by=UUID(user_info["user_id"]),
    )
    db.add(cat)
    await db.flush()

    for role_id in data.role_ids:
        db.add(RoleCatalogEntry(catalog_id=cat.id, role_id=role_id))

    await AuditService.log(db, "catalog.role.create", org_id=org_id,
                           user_id=UUID(user_info["user_id"]),
                           resource_type="role_catalog", resource_id=str(cat.id))
    await db.commit()
    await db.refresh(cat)
    result = await db.execute(
        select(RoleCatalog)
        .options(selectinload(RoleCatalog.entries))
        .where(RoleCatalog.id == cat.id)
    )
    return _catalog_response(result.scalar_one())


@router.get("/orgs/{org_id}/role-catalogs", response_model=List[RoleCatalogResponse])
async def list_role_catalogs(
    org_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    await _require_org_admin(db, authorization, org_id)
    result = await db.execute(
        select(RoleCatalog)
        .options(selectinload(RoleCatalog.entries))
        .where(RoleCatalog.organization_id == org_id)
        .order_by(RoleCatalog.name)
    )
    return [_catalog_response(c) for c in result.scalars().all()]


@router.get("/orgs/{org_id}/role-catalogs/{catalog_id}", response_model=RoleCatalogResponse)
async def get_role_catalog(
    org_id: UUID, catalog_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    await _require_org_admin(db, authorization, org_id)
    result = await db.execute(
        select(RoleCatalog)
        .options(selectinload(RoleCatalog.entries))
        .where(RoleCatalog.id == catalog_id, RoleCatalog.organization_id == org_id)
    )
    cat = result.scalar_one_or_none()
    if not cat:
        raise HTTPException(status_code=404, detail="Role catalog not found")
    return _catalog_response(cat)


@router.patch("/orgs/{org_id}/role-catalogs/{catalog_id}", response_model=RoleCatalogResponse)
async def update_role_catalog(
    org_id: UUID, catalog_id: UUID,
    data: RoleCatalogUpdate,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = await _require_org_admin(db, authorization, org_id)
    result = await db.execute(
        select(RoleCatalog)
        .options(selectinload(RoleCatalog.entries))
        .where(RoleCatalog.id == catalog_id, RoleCatalog.organization_id == org_id)
    )
    cat = result.scalar_one_or_none()
    if not cat:
        raise HTTPException(status_code=404, detail="Role catalog not found")
    if data.name is not None:
        cat.name = data.name
    if data.description is not None:
        cat.description = data.description
    if data.is_active is not None:
        cat.is_active = data.is_active
    await AuditService.log(db, "catalog.role.update", org_id=org_id,
                           user_id=UUID(user_info["user_id"]),
                           resource_type="role_catalog", resource_id=str(catalog_id))
    await db.commit()
    await db.refresh(cat)
    return _catalog_response(cat)


@router.post("/orgs/{org_id}/role-catalogs/{catalog_id}/roles")
async def add_role_to_catalog(
    org_id: UUID, catalog_id: UUID,
    data: RoleCatalogEntryAdd,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = await _require_org_admin(db, authorization, org_id)
    cat_res = await db.execute(
        select(RoleCatalog).where(RoleCatalog.id == catalog_id, RoleCatalog.organization_id == org_id)
    )
    if not cat_res.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Catalog not found")
    role_res = await db.execute(
        select(Role).where(Role.id == data.role_id, Role.organization_id == org_id)
    )
    if not role_res.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Role not found in this org")
    db.add(RoleCatalogEntry(catalog_id=catalog_id, role_id=data.role_id))
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise HTTPException(status_code=400, detail="Role already in catalog")
    return {"message": "Role added to catalog"}


@router.delete("/orgs/{org_id}/role-catalogs/{catalog_id}/roles/{role_id}")
async def remove_role_from_catalog(
    org_id: UUID, catalog_id: UUID, role_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    await _require_org_admin(db, authorization, org_id)
    entry_res = await db.execute(
        select(RoleCatalogEntry).where(
            RoleCatalogEntry.catalog_id == catalog_id,
            RoleCatalogEntry.role_id == role_id,
        )
    )
    entry = entry_res.scalar_one_or_none()
    if not entry:
        raise HTTPException(status_code=404, detail="Role not in catalog")
    await db.delete(entry)
    await db.commit()
    return {"message": "Role removed from catalog"}


@router.delete("/orgs/{org_id}/role-catalogs/{catalog_id}")
async def delete_role_catalog(
    org_id: UUID, catalog_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = await _require_org_admin(db, authorization, org_id)
    result = await db.execute(
        select(RoleCatalog).where(RoleCatalog.id == catalog_id, RoleCatalog.organization_id == org_id)
    )
    cat = result.scalar_one_or_none()
    if not cat:
        raise HTTPException(status_code=404, detail="Role catalog not found")
    await db.delete(cat)
    await AuditService.log(db, "catalog.role.delete", org_id=org_id,
                           user_id=UUID(user_info["user_id"]),
                           resource_type="role_catalog", resource_id=str(catalog_id))
    await db.commit()
    return {"message": "Role catalog deleted"}


@router.post("/orgs/{org_id}/users/{user_id}/assign-role-catalog/{catalog_id}")
async def assign_role_catalog_to_user(
    org_id: UUID, user_id: UUID, catalog_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """Assign all roles in a catalog to a user at once."""
    from models import user_roles_table
    user_info = await _require_org_admin(db, authorization, org_id)

    m = await db.execute(
        select(UserOrganization).where(
            UserOrganization.user_id == user_id,
            UserOrganization.org_id == org_id,
        )
    )
    if not m.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="User is not a member of this org")

    result = await db.execute(
        select(RoleCatalog)
        .options(selectinload(RoleCatalog.entries))
        .where(RoleCatalog.id == catalog_id, RoleCatalog.organization_id == org_id)
    )
    cat = result.scalar_one_or_none()
    if not cat or not cat.is_active:
        raise HTTPException(status_code=404, detail="Catalog not found or inactive")

    assigned = 0
    for entry in cat.entries:
        existing = await db.execute(
            select(user_roles_table).where(
                user_roles_table.c.user_id == user_id,
                user_roles_table.c.role_id == entry.role_id,
            )
        )
        if not existing.first():
            await db.execute(
                user_roles_table.insert().values(user_id=user_id, role_id=entry.role_id)
            )
            assigned += 1

    await AuditService.log(
        db, "catalog.role.assign", org_id=org_id,
        user_id=UUID(user_info["user_id"]),
        resource_type="user", resource_id=str(user_id),
        details={"catalog_id": str(catalog_id), "roles_assigned": assigned},
    )
    await db.commit()
    return {"message": f"Assigned {assigned} role(s) from catalog to user"}


# ===========================================================================
# Endpoint Catalogs
# ===========================================================================

@router.post("/orgs/{org_id}/endpoint-catalogs", response_model=EndpointCatalogResponse)
async def create_endpoint_catalog(
    org_id: UUID,
    data: EndpointCatalogCreate,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = await _require_org_admin(db, authorization, org_id)

    if data.entries:
        ep_ids = [e.endpoint_id for e in data.entries]
        res = await db.execute(
            select(RegisteredEndpoint).where(
                RegisteredEndpoint.id.in_(ep_ids),
                RegisteredEndpoint.organization_id == org_id,
            )
        )
        found_ids = {e.id for e in res.scalars().all()}
        missing = set(ep_ids) - found_ids
        if missing:
            raise HTTPException(status_code=400, detail=f"Endpoints not found in org: {missing}")

    cat = EndpointCatalog(
        organization_id=org_id,
        name=data.name,
        description=data.description,
        created_by=UUID(user_info["user_id"]),
    )
    db.add(cat)
    await db.flush()

    for e in data.entries:
        db.add(EndpointCatalogEntry(
            catalog_id=cat.id,
            endpoint_id=e.endpoint_id,
            can_create=e.can_create,
            can_read=e.can_read,
            can_update=e.can_update,
            can_delete=e.can_delete,
            can_execute=e.can_execute,
        ))

    await AuditService.log(db, "catalog.endpoint.create", org_id=org_id,
                           user_id=UUID(user_info["user_id"]),
                           resource_type="endpoint_catalog", resource_id=str(cat.id))
    await db.commit()
    await db.refresh(cat)
    result = await db.execute(
        select(EndpointCatalog)
        .options(selectinload(EndpointCatalog.entries))
        .where(EndpointCatalog.id == cat.id)
    )
    return _ep_catalog_response(result.scalar_one())


@router.get("/orgs/{org_id}/endpoint-catalogs", response_model=List[EndpointCatalogResponse])
async def list_endpoint_catalogs(
    org_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    await _require_org_admin(db, authorization, org_id)
    result = await db.execute(
        select(EndpointCatalog)
        .options(selectinload(EndpointCatalog.entries))
        .where(EndpointCatalog.organization_id == org_id)
        .order_by(EndpointCatalog.name)
    )
    return [_ep_catalog_response(c) for c in result.scalars().all()]


@router.patch("/orgs/{org_id}/endpoint-catalogs/{catalog_id}", response_model=EndpointCatalogResponse)
async def update_endpoint_catalog(
    org_id: UUID, catalog_id: UUID,
    data: EndpointCatalogUpdate,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = await _require_org_admin(db, authorization, org_id)
    result = await db.execute(
        select(EndpointCatalog)
        .options(selectinload(EndpointCatalog.entries))
        .where(EndpointCatalog.id == catalog_id, EndpointCatalog.organization_id == org_id)
    )
    cat = result.scalar_one_or_none()
    if not cat:
        raise HTTPException(status_code=404, detail="Endpoint catalog not found")
    if data.name is not None:
        cat.name = data.name
    if data.description is not None:
        cat.description = data.description
    if data.is_active is not None:
        cat.is_active = data.is_active
    await db.commit()
    await db.refresh(cat)
    return _ep_catalog_response(cat)


@router.delete("/orgs/{org_id}/endpoint-catalogs/{catalog_id}")
async def delete_endpoint_catalog(
    org_id: UUID, catalog_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = await _require_org_admin(db, authorization, org_id)
    result = await db.execute(
        select(EndpointCatalog).where(
            EndpointCatalog.id == catalog_id, EndpointCatalog.organization_id == org_id
        )
    )
    cat = result.scalar_one_or_none()
    if not cat:
        raise HTTPException(status_code=404, detail="Endpoint catalog not found")
    await db.delete(cat)
    await db.commit()
    return {"message": "Endpoint catalog deleted"}


@router.post("/orgs/{org_id}/users/{user_id}/assign-endpoint-catalog/{catalog_id}")
async def assign_endpoint_catalog_to_user(
    org_id: UUID, user_id: UUID, catalog_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """Grant a user all CRUDX permissions defined in the endpoint catalog."""
    user_info = await _require_org_admin(db, authorization, org_id)

    m = await db.execute(
        select(UserOrganization).where(
            UserOrganization.user_id == user_id,
            UserOrganization.org_id == org_id,
        )
    )
    if not m.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="User is not a member of this org")

    result = await db.execute(
        select(EndpointCatalog)
        .options(selectinload(EndpointCatalog.entries))
        .where(EndpointCatalog.id == catalog_id, EndpointCatalog.organization_id == org_id)
    )
    cat = result.scalar_one_or_none()
    if not cat or not cat.is_active:
        raise HTTPException(status_code=404, detail="Catalog not found or inactive")

    granted = 0
    for entry in cat.entries:
        existing = await db.execute(
            select(UserEndpointPermission).where(
                UserEndpointPermission.user_id == user_id,
                UserEndpointPermission.endpoint_id == entry.endpoint_id,
            )
        )
        perm = existing.scalar_one_or_none()
        if perm:
            perm.can_create = perm.can_create or entry.can_create
            perm.can_read = perm.can_read or entry.can_read
            perm.can_update = perm.can_update or entry.can_update
            perm.can_delete = perm.can_delete or entry.can_delete
            perm.can_execute = perm.can_execute or entry.can_execute
        else:
            db.add(UserEndpointPermission(
                user_id=user_id,
                endpoint_id=entry.endpoint_id,
                org_id=org_id,
                can_create=entry.can_create,
                can_read=entry.can_read,
                can_update=entry.can_update,
                can_delete=entry.can_delete,
                can_execute=entry.can_execute,
                granted_by=UUID(user_info["user_id"]),
            ))
        granted += 1

    await AuditService.log(
        db, "catalog.endpoint.assign", org_id=org_id,
        user_id=UUID(user_info["user_id"]),
        resource_type="user", resource_id=str(user_id),
        details={"catalog_id": str(catalog_id), "permissions_granted": granted},
    )
    await db.commit()
    return {"message": f"Granted {granted} endpoint permission(s) from catalog to user"}


# ===========================================================================
# Per-Org Rate Limits  (Phase 2.6)
# ===========================================================================

@router.get("/orgs/{org_id}/rate-limits", response_model=OrgRateLimitResponse)
async def get_rate_limits(
    org_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    await _require_org_admin(db, authorization, org_id)
    result = await db.execute(select(OrgRateLimit).where(OrgRateLimit.org_id == org_id))
    rl = result.scalar_one_or_none()
    if not rl:
        # Return defaults
        return OrgRateLimitResponse(
            org_id=org_id, requests_per_minute=100,
            login_attempts_per_minute=5, register_attempts_per_minute=10,
            updated_at=datetime.utcnow(),
        )
    return OrgRateLimitResponse(
        org_id=rl.org_id, requests_per_minute=rl.requests_per_minute,
        login_attempts_per_minute=rl.login_attempts_per_minute,
        register_attempts_per_minute=rl.register_attempts_per_minute,
        updated_at=rl.updated_at,
    )


@router.put("/orgs/{org_id}/rate-limits", response_model=OrgRateLimitResponse)
async def set_rate_limits(
    org_id: UUID,
    data: OrgRateLimitUpdate,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    user_info = await _require_org_admin(db, authorization, org_id)
    result = await db.execute(select(OrgRateLimit).where(OrgRateLimit.org_id == org_id))
    rl = result.scalar_one_or_none()
    if not rl:
        rl = OrgRateLimit(org_id=org_id)
        db.add(rl)

    if data.requests_per_minute is not None:
        rl.requests_per_minute = data.requests_per_minute
    if data.login_attempts_per_minute is not None:
        rl.login_attempts_per_minute = data.login_attempts_per_minute
    if data.register_attempts_per_minute is not None:
        rl.register_attempts_per_minute = data.register_attempts_per_minute
    rl.updated_by = UUID(user_info["user_id"])

    await AuditService.log(db, "org.rate_limits.update", org_id=org_id,
                           user_id=UUID(user_info["user_id"]),
                           resource_type="org", resource_id=str(org_id))
    await db.commit()
    await db.refresh(rl)
    return OrgRateLimitResponse(
        org_id=rl.org_id, requests_per_minute=rl.requests_per_minute,
        login_attempts_per_minute=rl.login_attempts_per_minute,
        register_attempts_per_minute=rl.register_attempts_per_minute,
        updated_at=rl.updated_at,
    )
