import os
import sys
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from jose import jwt
from sqlalchemy import select

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import get_settings
from models import (
    AppRolePermission, AppTenant, OAuth2AuthCode, Organization, RegisteredApp, Role, UserOrganization,
    user_roles_table,
)
from routes.oauth import _hash_code
from scripts.seed_worthwise_role_catalog import DEFAULT_ROLE_PERMISSIONS, seed_catalog
from services.permission_service import PermissionService
from services.token_service import TokenService
from services.user_service import UserService
from tests.test_auth import client, test_db  # noqa: F401  (fixtures)

REDIRECT = "https://app.example.com/cb"


async def _user(db, org, email, role=None, active=True):
    user, err = await UserService.register_user(
        db=db, organization_id=org.id, email=email,
        password="securepassword123", username=email.split("@")[0],
    )
    assert err is None
    membership = (await db.execute(select(UserOrganization).where(
        UserOrganization.user_id == user.id, UserOrganization.org_id == org.id))).scalar_one_or_none()
    if role:
        if membership is None:
            membership = UserOrganization(user_id=user.id, org_id=org.id)
            db.add(membership)
        membership.role = role
        membership.is_active = active
    elif membership is not None:
        await db.delete(membership)
    await db.commit()
    return user


async def _world(db):
    org = Organization(id=uuid4(), name="Org")
    db.add(org)
    await db.commit()
    app = RegisteredApp(
        id=uuid4(), organization_id=org.id, app_name="ww", client_id=f"client_{uuid4().hex[:8]}",
        api_key=uuid4().hex, redirect_uris=[REDIRECT], allowed_scopes=["openid"],
        allowed_grant_types=["authorization_code", "refresh_token"], is_confidential=False,
    )
    db.add(app)
    await db.commit()
    db.add(AppTenant(app_id=app.id, org_id=org.id))  # org is a tenant of the app
    await db.commit()
    await seed_catalog(db, app.id)
    return org, app


def _hdr(user, org):
    return {"Authorization": "Bearer " + TokenService.create_access_token(user.id, org.id, [])}


async def test_resolve_returns_role_and_catalog_permissions(test_db):
    org, app = await _world(test_db)
    u = await _user(test_db, org, "ed@example.com", "editor")
    role, perms, pa = await PermissionService.resolve(test_db, app_id=app.id, user_id=u.id, org_id=org.id)
    assert role == "editor" and pa is False
    assert perms == ["transaction.create", "account.manage", "instrument.manage", "report.view"]
    assert perms == DEFAULT_ROLE_PERMISSIONS["editor"]


async def test_resolve_non_member_has_no_role(test_db):
    org, app = await _world(test_db)
    stranger = await _user(test_db, org, "s@example.com")
    assert await PermissionService.resolve(
        test_db, app_id=app.id, user_id=stranger.id, org_id=org.id
    ) == (None, [], False)


async def test_resolve_inactive_membership_has_no_role(test_db):
    org, app = await _world(test_db)
    u = await _user(test_db, org, "i@example.com", "owner", active=False)
    got = await PermissionService.resolve(test_db, app_id=app.id, user_id=u.id, org_id=org.id)
    assert got[:2] == (None, [])


async def test_resolve_role_without_catalog_entry_has_empty_permissions(test_db):
    org, app = await _world(test_db)
    u = await _user(test_db, org, "b@example.com", "billing")
    got = await PermissionService.resolve(test_db, app_id=app.id, user_id=u.id, org_id=org.id)
    assert got[:2] == ("billing", [])


async def _make_super_user(db, home_org, email):
    u = await _user(db, home_org, email, "member")
    role = Role(id=uuid4(), organization_id=home_org.id, name="super_user", permissions={})
    db.add(role)
    await db.commit()
    await db.execute(user_roles_table.insert().values(user_id=u.id, role_id=role.id))
    await db.commit()
    return u


async def test_resolve_product_admin_for_platform_super_user(test_db, monkeypatch):
    org, app = await _world(test_db)  # the org being accessed: has no super_user role
    home = Organization(id=uuid4(), name="Home")
    test_db.add(home)
    await test_db.commit()
    monkeypatch.setattr(get_settings(), "PLATFORM_ORG_ID", str(home.id))
    u = await _make_super_user(test_db, home, "su@example.com")
    _, _, pa = await PermissionService.resolve(test_db, app_id=app.id, user_id=u.id, org_id=org.id)
    assert pa is True


async def test_super_user_not_in_org_can_put_role_permissions(client, test_db, monkeypatch):
    org, app = await _world(test_db)
    home = Organization(id=uuid4(), name="Home")
    test_db.add(home)
    await test_db.commit()
    monkeypatch.setattr(get_settings(), "PLATFORM_ORG_ID", str(home.id))
    su = await _make_super_user(test_db, home, "su2@example.com")
    r = client.put(f"/orgs/{org.id}/apps/{app.id}/role-permissions/editor",
                   json={"permissions": ["x.y"]}, headers=_hdr(su, home))
    assert r.status_code == 200, r.text


async def test_put_role_permissions_validation(client, test_db):
    org, app = await _world(test_db)
    admin = await _user(test_db, org, "v@example.com", "admin")
    h = _hdr(admin, org)
    url = f"/orgs/{org.id}/apps/{app.id}/role-permissions/editor"
    assert client.put(url, json={"permissions": [""]}, headers=h).status_code == 422
    assert client.put(url, json={"permissions": ["x" * 101]}, headers=h).status_code == 422
    assert client.put(url, json={"permissions": [f"p{i}" for i in range(51)]}, headers=h).status_code == 422
    r = client.put(url, json={"permissions": ["b", "a", "b"]}, headers=h)
    assert r.status_code == 200 and r.json()["permissions"] == ["b", "a"]


async def test_seed_is_idempotent_and_restores_defaults(test_db):
    org, app = await _world(test_db)
    row = (await test_db.execute(select(AppRolePermission).where(
        AppRolePermission.app_id == app.id, AppRolePermission.role == "viewer"))).scalar_one()
    row.permissions = ["tampered"]
    await test_db.commit()
    await seed_catalog(test_db, app.id)
    rows = (await test_db.execute(
        select(AppRolePermission).where(AppRolePermission.app_id == app.id))).scalars().all()
    assert {r.role: r.permissions for r in rows} == DEFAULT_ROLE_PERMISSIONS


async def test_put_role_permissions_requires_org_admin(client, test_db):
    org, app = await _world(test_db)
    member = await _user(test_db, org, "m@example.com", "member")
    r = client.put(f"/orgs/{org.id}/apps/{app.id}/role-permissions/editor",
                   json={"permissions": ["x"]}, headers=_hdr(member, org))
    assert r.status_code == 403


async def test_role_permissions_crud_as_org_admin(client, test_db):
    org, app = await _world(test_db)
    admin = await _user(test_db, org, "a@example.com", "admin")
    h = _hdr(admin, org)
    base = f"/orgs/{org.id}/apps/{app.id}/role-permissions"

    r = client.get(base, headers=h)
    assert r.status_code == 200 and r.json()["editor"] == DEFAULT_ROLE_PERMISSIONS["editor"]

    r = client.put(f"{base}/editor", json={"permissions": ["a.b"]}, headers=h)
    assert r.status_code == 200 and r.json() == {"role": "editor", "permissions": ["a.b"]}
    r = client.put(f"{base}/auditor", json={"permissions": ["c.d"]}, headers=h)
    assert r.status_code == 200
    body = client.get(base, headers=h).json()
    assert body["editor"] == ["a.b"] and body["auditor"] == ["c.d"]

    assert client.delete(f"{base}/auditor", headers=h).status_code == 200
    assert "auditor" not in client.get(base, headers=h).json()
    assert client.delete(f"{base}/auditor", headers=h).status_code == 404


async def test_role_permissions_app_must_belong_to_org(client, test_db):
    org, app = await _world(test_db)
    other = Organization(id=uuid4(), name="Other")
    test_db.add(other)
    await test_db.commit()
    admin = await _user(test_db, other, "oa@example.com", "admin")
    r = client.get(f"/orgs/{other.id}/apps/{app.id}/role-permissions", headers=_hdr(admin, other))
    assert r.status_code == 404


async def _code_flow(client, db, org, user, app):
    raw = uuid4().hex
    db.add(OAuth2AuthCode(
        app_id=app.id, user_id=user.id, org_id=org.id, code_hash=_hash_code(raw),
        redirect_uri=REDIRECT, scopes=["openid"],
        expires_at=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=5),
    ))
    await db.commit()
    return client.post("/oauth/token", data={
        "grant_type": "authorization_code", "code": raw, "redirect_uri": REDIRECT,
        "client_id": app.client_id,
    })


async def test_auth_code_token_carries_resolved_permissions(client, test_db):
    org, app = await _world(test_db)
    u = await _user(test_db, org, "o@example.com", "owner")
    r = await _code_flow(client, test_db, org, u, app)
    assert r.status_code == 200, r.text
    p = jwt.get_unverified_claims(r.json()["access_token"])
    assert p["org_role"] == "owner" and "transaction.view_shadow" in p["permissions"]
    assert p["permissions"] == DEFAULT_ROLE_PERMISSIONS["owner"] and not p.get("product_admin")

    r2 = client.post("/oauth/token", data={
        "grant_type": "refresh_token", "refresh_token": r.json()["refresh_token"],
        "client_id": app.client_id,
    })
    assert r2.status_code == 200, r2.text
    p2 = jwt.get_unverified_claims(r2.json()["access_token"])
    assert p2["org_role"] == "owner" and p2["permissions"] == DEFAULT_ROLE_PERMISSIONS["owner"]


async def test_refresh_reflects_catalog_change(client, test_db):
    org, app = await _world(test_db)
    u = await _user(test_db, org, "e@example.com", "editor")
    r = await _code_flow(client, test_db, org, u, app)
    row = (await test_db.execute(select(AppRolePermission).where(
        AppRolePermission.app_id == app.id, AppRolePermission.role == "editor"))).scalar_one()
    row.permissions = ["only.this"]
    await test_db.commit()
    r2 = client.post("/oauth/token", data={
        "grant_type": "refresh_token", "refresh_token": r.json()["refresh_token"],
        "client_id": app.client_id,
    })
    assert jwt.get_unverified_claims(r2.json()["access_token"])["permissions"] == ["only.this"]


# ── org-scoped roles (custom roles and edits stay in the org that made them) ──

async def _tenant(db, app, name):
    org = Organization(id=uuid4(), name=name)
    db.add(org)
    await db.commit()
    db.add(AppTenant(app_id=app.id, org_id=org.id))
    await db.commit()
    return org


def test_builtin_catalog_has_member_and_auditor():
    assert DEFAULT_ROLE_PERMISSIONS["member"] == ["transaction.create", "report.view"]
    assert DEFAULT_ROLE_PERMISSIONS["auditor"] == ["transaction.journal", "report.view", "transaction.view_shadow"]
    for r in ("owner", "admin"):
        assert {"account.manage", "transaction.journal"} <= set(DEFAULT_ROLE_PERMISSIONS[r])


async def test_tenant_edit_stays_in_its_org(client, test_db):
    _, app = await _world(test_db)
    a = await _tenant(test_db, app, "A")
    b = await _tenant(test_db, app, "B")
    admin_a = await _user(test_db, a, "aa@example.com", "admin")
    ed_b = await _user(test_db, b, "eb@example.com", "editor")
    ed_a = await _user(test_db, a, "ea@example.com", "editor")
    r = client.put(f"/orgs/{a.id}/apps/{app.id}/role-permissions/editor",
                   json={"permissions": ["report.view"]}, headers=_hdr(admin_a, a))
    assert r.status_code == 200, r.text
    _, perms_a, _ = await PermissionService.resolve(test_db, app_id=app.id, user_id=ed_a.id, org_id=a.id)
    _, perms_b, _ = await PermissionService.resolve(test_db, app_id=app.id, user_id=ed_b.id, org_id=b.id)
    assert perms_a == ["report.view"]
    assert perms_b == DEFAULT_ROLE_PERMISSIONS["editor"]
    builtin = (await test_db.execute(select(AppRolePermission).where(
        AppRolePermission.app_id == app.id, AppRolePermission.role == "editor",
        AppRolePermission.org_id.is_(None)))).scalar_one()
    assert builtin.permissions == DEFAULT_ROLE_PERMISSIONS["editor"]


async def test_tenant_custom_role_reaches_token_and_delete_restores(client, test_db):
    _, app = await _world(test_db)
    a = await _tenant(test_db, app, "A")
    admin_a = await _user(test_db, a, "aa2@example.com", "admin")
    acc = await _user(test_db, a, "acc@example.com", "accountant")
    h = _hdr(admin_a, a)
    base = f"/orgs/{a.id}/apps/{app.id}/role-permissions"
    assert client.put(f"{base}/accountant", json={"permissions": ["transaction.journal"]}, headers=h).status_code == 200
    _, perms, _ = await PermissionService.resolve(test_db, app_id=app.id, user_id=acc.id, org_id=a.id)
    assert perms == ["transaction.journal"]
    catalog = {r["role"]: r for r in client.get(f"/orgs/{a.id}/apps/{app.id}/role-catalog", headers=h).json()}
    assert catalog["accountant"]["builtin"] is False and catalog["editor"]["builtin"] is True
    assert catalog["editor"]["customized"] is False
    # editing a built-in in a tenant, then deleting the edit, restores the default
    client.put(f"{base}/viewer", json={"permissions": []}, headers=h)
    assert client.get(f"/orgs/{a.id}/apps/{app.id}/role-catalog", headers=h).json() and \
        {r["role"]: r for r in client.get(f"/orgs/{a.id}/apps/{app.id}/role-catalog", headers=h).json()}["viewer"]["customized"] is True
    assert client.delete(f"{base}/viewer", headers=h).status_code == 200
    assert client.get(base, headers=h).json()["viewer"] == DEFAULT_ROLE_PERMISSIONS["viewer"]
    # a tenant cannot delete the built-in itself
    assert client.delete(f"{base}/viewer", headers=h).status_code == 404
    assert client.get(base, headers=h).json()["viewer"] == DEFAULT_ROLE_PERMISSIONS["viewer"]


async def test_non_tenant_org_cannot_touch_catalog(client, test_db):
    _, app = await _world(test_db)
    stranger = Organization(id=uuid4(), name="Stranger")
    test_db.add(stranger)
    await test_db.commit()
    admin = await _user(test_db, stranger, "st@example.com", "admin")
    r = client.put(f"/orgs/{stranger.id}/apps/{app.id}/role-permissions/editor",
                   json={"permissions": ["x"]}, headers=_hdr(admin, stranger))
    assert r.status_code == 404
