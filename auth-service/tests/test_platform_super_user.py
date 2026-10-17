"""C1: super user = super_user role of settings.PLATFORM_ORG_ID only (R31)."""
import os
import sys
from uuid import uuid4

import pytest
from jose import jwt

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import get_settings
from models import Organization, Role, UserOrganization, user_roles_table
from services.auth_service import AuthService
from services.permission_service import PermissionService
from services.token_service import TokenService
from tests.test_auth import client, test_db  # noqa: F401  (fixtures)
from tests.test_central_iam_tokens import _auth_code_exchange
from tests.test_tenant_provisioning import _new_user, _platform_app

settings = get_settings()


def _hdr(user, org):
    return {"Authorization": "Bearer " + TokenService.create_access_token(user.id, org.id, [])}


async def _give_role(db, user, org, name):
    role = Role(id=uuid4(), organization_id=org.id, name=name, permissions={})
    db.add(role)
    await db.commit()
    await db.execute(user_roles_table.insert().values(user_id=user.id, role_id=role.id))
    await db.commit()
    return role


@pytest.fixture
async def world(test_db, monkeypatch):
    platform, app = await _platform_app(test_db)
    monkeypatch.setattr(settings, "PLATFORM_ORG_ID", str(platform.id))
    su = await _new_user(test_db, email="root@example.com")
    su.organization_id = platform.id
    test_db.add(UserOrganization(user_id=su.id, org_id=platform.id, role="owner"))
    await test_db.commit()
    await _give_role(test_db, su, platform, "super_user")

    tenant = Organization(id=uuid4(), name="Tenant", slug="ww-tenant")
    other = Organization(id=uuid4(), name="Other")
    test_db.add_all([tenant, other])
    await test_db.commit()
    owner = await _new_user(test_db, email="owner@example.com")
    owner.organization_id = tenant.id
    test_db.add(UserOrganization(user_id=owner.id, org_id=tenant.id, role="owner"))
    await test_db.commit()
    return app, platform, su, tenant, other, owner


async def test_platform_super_user_gets_product_admin_in_token(client, test_db, world):
    app, platform, su, tenant, _, _ = world
    r = await _auth_code_exchange(client, test_db, tenant, su, app)
    assert r.status_code == 200, r.text
    assert jwt.get_unverified_claims(r.json()["access_token"])["product_admin"] is True


async def test_super_user_role_in_own_org_is_not_platform_admin(client, test_db, world):
    app, _, _, tenant, other, owner = world
    await _give_role(test_db, owner, tenant, "super_user")  # e.g. legacy row
    assert await AuthService.is_super_user(test_db, str(owner.id), str(tenant.id)) is False
    _, _, pa = await PermissionService.resolve(test_db, app_id=app.id, user_id=owner.id, org_id=tenant.id)
    assert pa is False
    r = await _auth_code_exchange(client, test_db, tenant, owner, app)
    assert r.status_code == 200, r.text
    assert "product_admin" not in jwt.get_unverified_claims(r.json()["access_token"])
    # _assert_org_admin: cross-tenant admin route is refused
    r = client.get(f"/orgs/{other.id}/members", headers=_hdr(owner, tenant))
    assert r.status_code == 403


async def test_tenant_owner_cannot_create_reserved_role(client, world):
    _, _, _, tenant, _, owner = world
    for name in ("super_user", "admin", "user", "Super_User "):
        r = client.post(f"/roles/{tenant.id}", json={"name": name}, headers=_hdr(owner, tenant))
        assert r.status_code == 403, (name, r.text)
    r = client.post(f"/roles/{tenant.id}", json={"name": "auditor"}, headers=_hdr(owner, tenant))
    assert r.status_code == 200, r.text


async def test_tenant_owner_cannot_assign_reserved_role(client, test_db, world):
    _, _, _, tenant, _, owner = world
    role = Role(id=uuid4(), organization_id=tenant.id, name="super_user", permissions={})
    test_db.add(role)
    await test_db.commit()
    r = client.post(f"/users/{owner.id}/roles/{tenant.id}", json={"role_id": str(role.id)},
                    headers=_hdr(owner, tenant))
    assert r.status_code == 403, r.text


async def test_tenant_owner_cannot_rename_role_to_reserved(client, test_db, world):
    _, _, _, tenant, _, owner = world
    role = Role(id=uuid4(), organization_id=tenant.id, name="auditor", permissions={})
    test_db.add(role)
    await test_db.commit()
    r = client.patch(f"/roles/{tenant.id}/{role.id}", json={"name": "super_user"},
                     headers=_hdr(owner, tenant))
    assert r.status_code == 403, r.text


async def test_platform_super_user_may_create_reserved_role(client, world):
    _, platform, su, tenant, _, _ = world
    r = client.post(f"/roles/{tenant.id}", json={"name": "super_user"}, headers=_hdr(su, platform))
    assert r.status_code == 200, r.text


async def test_platform_super_user_is_org_admin_everywhere(client, world):
    _, platform, su, _, other, _ = world
    r = client.get(f"/orgs/{other.id}/members", headers=_hdr(su, platform))
    assert r.status_code == 200, r.text


async def test_unset_platform_org_means_no_super_user(test_db, world, monkeypatch):
    _, platform, su, _, _, _ = world
    monkeypatch.setattr(settings, "PLATFORM_ORG_ID", None)
    assert await AuthService.is_super_user(test_db, str(su.id), str(platform.id)) is False


# ── R35: assign/remove reserve only super_user ───────────────────────────────

async def test_tenant_owner_may_assign_legacy_admin_role(client, test_db, world):
    _, _, _, tenant, _, owner = world
    role = Role(id=uuid4(), organization_id=tenant.id, name="admin", permissions={})
    test_db.add(role)
    await test_db.commit()
    r = client.post(f"/users/{owner.id}/roles/{tenant.id}", json={"role_id": str(role.id)},
                    headers=_hdr(owner, tenant))
    assert r.status_code == 200, r.text


async def test_platform_org_admin_cannot_strip_super_user(client, test_db, world):
    from sqlalchemy import select
    _, platform, su, _, _, _ = world
    padmin = await _new_user(test_db, email="padmin@example.com")
    padmin.organization_id = platform.id
    test_db.add(UserOrganization(user_id=padmin.id, org_id=platform.id, role="admin"))
    await test_db.commit()
    role_id = (await test_db.execute(select(Role.id).where(
        Role.organization_id == platform.id, Role.name == "super_user"))).scalar_one()
    url = f"/users/{su.id}/roles/{platform.id}/{role_id}"
    r = client.delete(url, headers=_hdr(padmin, platform))
    assert r.status_code == 403, r.text
    assert await AuthService.is_super_user(test_db, str(su.id)) is True
    # ... nor grant it to themselves
    r = client.post(f"/users/{padmin.id}/roles/{platform.id}", json={"role_id": str(role_id)},
                    headers=_hdr(padmin, platform))
    assert r.status_code == 403, r.text
    # the platform super user may remove it
    r = client.delete(url, headers=_hdr(su, platform))
    assert r.status_code == 200, r.text


async def test_malformed_platform_org_id_warns_and_fails_closed(test_db, world, monkeypatch):
    import services.auth_service as mod
    _, _, su, _, _, _ = world
    warnings = []
    monkeypatch.setattr(mod.logger, "warning", lambda msg, *a: warnings.append(msg))
    monkeypatch.setattr(settings, "PLATFORM_ORG_ID", "not-a-uuid")
    assert await AuthService.is_super_user(test_db, str(su.id)) is False
    assert any("not a valid UUID" in w for w in warnings)
