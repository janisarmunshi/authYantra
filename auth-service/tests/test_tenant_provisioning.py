import os
import sys
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models import (
    AppTenant, AuditLog, OAuth2AuthCode, Organization, RegisteredApp, User, UserOrganization,
)
from routes.oauth import _hash_code
from scripts.seed_worthwise_role_catalog import seed_catalog
from services.tenant_service import TenantService, WORTHWISE_ORG_ROLES
from services.token_service import TokenService
from tests.test_auth import client, test_db  # noqa: F401  (fixtures)

REDIRECT = "https://ww.example.com/cb"


def _naive_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


async def _platform_app(db, *, auto=True, catalog=True):
    platform = Organization(id=uuid4(), name="Platform")
    db.add(platform)
    await db.commit()
    app = RegisteredApp(
        id=uuid4(), organization_id=platform.id, app_name="ww",
        client_id=f"client_{uuid4().hex[:8]}", api_key=uuid4().hex,
        redirect_uris=[REDIRECT], allowed_scopes=["openid"],
        allowed_grant_types=["authorization_code", "refresh_token"],
        is_confidential=False, auto_provision_org=auto,
    )
    db.add(app)
    await db.commit()
    if catalog:
        await seed_catalog(db, app.id)
    return platform, app


async def _new_user(db, email="new.user@example.com", display_name=None):
    user = User(id=uuid4(), email=email, display_name=display_name, is_active=True)
    db.add(user)
    await db.commit()
    return user


async def _count(db, model):
    return (await db.execute(select(func.count()).select_from(model))).scalar_one()


@pytest.fixture
async def app_auto(test_db):
    return (await _platform_app(test_db))[1]


@pytest.fixture
async def app_manual(test_db):
    return (await _platform_app(test_db, auto=False))[1]


@pytest.fixture
async def new_user(test_db):
    return await _new_user(test_db)


# ── ensure_tenant_org ────────────────────────────────────────────────────────

async def test_first_login_creates_org_and_link(test_db, app_auto, new_user):
    oid = await TenantService.ensure_tenant_org(test_db, app=app_auto, user=new_user)
    await test_db.commit()

    org = await test_db.get(Organization, oid)
    assert org.slug == f"ww-{new_user.id}"
    assert org.name == "new.user"  # email local-part when no display_name
    assert oid != app_auto.organization_id
    m = (await test_db.execute(select(UserOrganization).where(
        UserOrganization.user_id == new_user.id, UserOrganization.org_id == oid))).scalar_one()
    assert m.role == "owner" and m.is_active and m.is_default
    link = (await test_db.execute(select(AppTenant).where(
        AppTenant.app_id == app_auto.id, AppTenant.org_id == oid))).scalar_one()
    assert link.provisioned_for_user_id == new_user.id
    assert (await test_db.get(User, new_user.id)).organization_id == oid
    audit = (await test_db.execute(select(AuditLog).where(
        AuditLog.action == "org.auto_provisioned"))).scalar_one()
    assert audit.org_id == oid and audit.user_id == new_user.id


async def test_auto_provisioned_org_uses_display_name(test_db, app_auto):
    user = await _new_user(test_db, email="dn@example.com", display_name="Asha Rao")
    oid = await TenantService.ensure_tenant_org(test_db, app=app_auto, user=user)
    assert (await test_db.get(Organization, oid)).name == "Asha Rao"


async def test_second_call_is_idempotent(test_db, app_auto, new_user):
    a = await TenantService.ensure_tenant_org(test_db, app=app_auto, user=new_user)
    await test_db.commit()
    b = await TenantService.ensure_tenant_org(test_db, app=app_auto, user=new_user)
    await test_db.commit()
    assert a == b
    assert await _count(test_db, AppTenant) == 1
    # platform org + the one tenant org
    assert await _count(test_db, Organization) == 2


async def test_lost_provisioning_race_reuses_existing_link(test_db, app_auto, new_user, monkeypatch):
    """Simulates a concurrent first login: the membership lookup misses, the insert
    collides with the already-provisioned org, and the existing link is reused."""
    a = await TenantService.ensure_tenant_org(test_db, app=app_auto, user=new_user)
    await test_db.commit()

    async def _miss(*args, **kwargs):
        return None

    monkeypatch.setattr(TenantService, "_find_linked_membership_org", staticmethod(_miss))
    b = await TenantService.ensure_tenant_org(test_db, app=app_auto, user=new_user)
    await test_db.commit()
    assert a == b
    assert await _count(test_db, AppTenant) == 1
    assert await _count(test_db, Organization) == 2


async def test_no_auto_provision_raises_403(test_db, app_manual, new_user):
    with pytest.raises(HTTPException) as exc:
        await TenantService.ensure_tenant_org(test_db, app=app_manual, user=new_user)
    assert exc.value.status_code == 403
    assert exc.value.detail == "no organization for this application"
    assert await _count(test_db, AppTenant) == 0


async def test_existing_linked_membership_is_reused_preferring_default(test_db, app_manual, new_user):
    older = Organization(id=uuid4(), name="Older")
    preferred = Organization(id=uuid4(), name="Preferred")
    unlinked = Organization(id=uuid4(), name="Unlinked")
    test_db.add_all([older, preferred, unlinked])
    await test_db.commit()
    test_db.add_all([
        AppTenant(app_id=app_manual.id, org_id=older.id),
        AppTenant(app_id=app_manual.id, org_id=preferred.id),
        UserOrganization(user_id=new_user.id, org_id=unlinked.id, role="owner", is_default=True,
                         joined_at=_naive_now() - timedelta(days=30)),
        UserOrganization(user_id=new_user.id, org_id=older.id, role="viewer",
                         joined_at=_naive_now() - timedelta(days=10)),
        UserOrganization(user_id=new_user.id, org_id=preferred.id, role="editor",
                         joined_at=_naive_now()),
    ])
    await test_db.commit()
    # no default among linked orgs -> earliest joined_at wins
    assert await TenantService.ensure_tenant_org(test_db, app=app_manual, user=new_user) == older.id

    m = (await test_db.execute(select(UserOrganization).where(
        UserOrganization.user_id == new_user.id, UserOrganization.org_id == preferred.id))).scalar_one()
    m.is_default = True
    await test_db.commit()
    assert await TenantService.ensure_tenant_org(test_db, app=app_manual, user=new_user) == preferred.id


async def test_inactive_linked_membership_is_ignored(test_db, app_manual, new_user):
    org = Organization(id=uuid4(), name="Gone")
    test_db.add(org)
    await test_db.commit()
    test_db.add_all([
        AppTenant(app_id=app_manual.id, org_id=org.id),
        UserOrganization(user_id=new_user.id, org_id=org.id, role="owner", is_active=False),
    ])
    await test_db.commit()
    with pytest.raises(HTTPException) as exc:
        await TenantService.ensure_tenant_org(test_db, app=app_manual, user=new_user)
    assert exc.value.status_code == 403


# ── is_tenant_org ────────────────────────────────────────────────────────────

async def test_is_tenant_org_requires_link_and_catalog(test_db, app_auto, new_user):
    oid = await TenantService.ensure_tenant_org(test_db, app=app_auto, user=new_user)
    await test_db.commit()
    assert (await TenantService.is_tenant_org(test_db, oid)).id == app_auto.id
    assert await TenantService.is_tenant_org(test_db, app_auto.organization_id) is None

    _, bare_app = await _platform_app(test_db, catalog=False)
    other = Organization(id=uuid4(), name="Linked no catalog")
    test_db.add(other)
    await test_db.commit()
    test_db.add(AppTenant(app_id=bare_app.id, org_id=other.id))
    await test_db.commit()
    assert await TenantService.is_tenant_org(test_db, other.id) is None
    assert WORTHWISE_ORG_ROLES == {"owner", "admin", "editor", "member", "viewer", "auditor"}


# ── /oauth/authorize ─────────────────────────────────────────────────────────

def _authorize(client, app, token):
    return client.get("/oauth/authorize", params={
        "client_id": app.client_id, "redirect_uri": REDIRECT, "response_type": "code",
        "scope": "openid", "state": "s",
    }, headers={"Authorization": f"Bearer {token}"})


async def _code_row(db, response):
    assert response.status_code == 200, response.text
    raw = parse_qs(urlparse(response.json()["redirect_url"]).query)["code"][0]
    return (await db.execute(select(OAuth2AuthCode).where(
        OAuth2AuthCode.code_hash == _hash_code(raw)))).scalar_one()


async def test_authorize_never_uses_platform_org(client, test_db, app_auto, new_user):
    # token carries no org at all
    row = await _code_row(test_db, _authorize(
        client, app_auto, TokenService.create_access_token(new_user.id, None, [])))
    assert row.org_id != app_auto.organization_id
    assert row.org_id == (await test_db.execute(select(AppTenant.org_id).where(
        AppTenant.provisioned_for_user_id == new_user.id))).scalar_one()


async def test_authorize_ignores_platform_org_even_for_its_members(client, test_db, app_auto):
    """A user whose session is scoped to the platform org (and who is a member of it)
    still gets a tenant org, because the platform org is not linked to the app."""
    user = await _new_user(test_db, email="staff@example.com")
    test_db.add(UserOrganization(user_id=user.id, org_id=app_auto.organization_id, role="owner"))
    await test_db.commit()
    row = await _code_row(test_db, _authorize(
        client, app_auto, TokenService.create_access_token(user.id, app_auto.organization_id, [])))
    assert row.org_id != app_auto.organization_id
    assert (await test_db.get(Organization, row.org_id)).slug == f"ww-{user.id}"


async def test_authorize_uses_session_org_when_linked_member(client, test_db, app_manual, new_user):
    a = Organization(id=uuid4(), name="A")
    b = Organization(id=uuid4(), name="B")
    test_db.add_all([a, b])
    await test_db.commit()
    test_db.add_all([
        AppTenant(app_id=app_manual.id, org_id=a.id),
        AppTenant(app_id=app_manual.id, org_id=b.id),
        UserOrganization(user_id=new_user.id, org_id=a.id, role="owner", is_default=True),
        UserOrganization(user_id=new_user.id, org_id=b.id, role="viewer"),
    ])
    await test_db.commit()
    row = await _code_row(test_db, _authorize(
        client, app_manual, TokenService.create_access_token(new_user.id, b.id, [])))
    assert row.org_id == b.id


async def test_authorize_without_org_and_no_auto_provision_is_403(client, test_db, app_manual, new_user):
    r = _authorize(client, app_manual, TokenService.create_access_token(new_user.id, None, []))
    assert r.status_code == 403
    assert r.json()["detail"] == "no organization for this application"
    assert await _count(test_db, OAuth2AuthCode) == 0


# ── role validation on tenant orgs ───────────────────────────────────────────

@pytest.fixture
async def tenant_world(test_db, app_auto):
    owner = await _new_user(test_db, email="owner@example.com")
    org_id = await TenantService.ensure_tenant_org(test_db, app=app_auto, user=owner)
    await test_db.commit()
    member = await _new_user(test_db, email="member@example.com")
    test_db.add(UserOrganization(user_id=member.id, org_id=org_id, role="viewer"))
    invitee = await _new_user(test_db, email="invitee@example.com")
    await test_db.commit()
    headers = {"Authorization": "Bearer " + TokenService.create_access_token(owner.id, org_id, [])}
    return org_id, member, invitee, headers


ROLE_ERR = "role must be one of admin, auditor, editor, member, owner, viewer"


async def test_members_post_rejects_non_worthwise_role(client, tenant_world):
    org_id, _, invitee, h = tenant_world
    r = client.post(f"/orgs/{org_id}/members", json={"email": invitee.email, "role": "developer"}, headers=h)
    assert r.status_code == 400 and r.json()["detail"] == ROLE_ERR
    r = client.post(f"/orgs/{org_id}/members", json={"email": invitee.email, "role": "editor"}, headers=h)
    assert r.status_code == 200, r.text


async def test_members_post_default_role_is_a_worthwise_role(client, tenant_world):
    org_id, _, invitee, h = tenant_world
    r = client.post(f"/orgs/{org_id}/members", json={"email": invitee.email}, headers=h)  # default "member"
    assert r.status_code == 200, r.text


async def test_members_patch_rejects_non_worthwise_role(client, tenant_world):
    org_id, member, _, h = tenant_world
    url = f"/orgs/{org_id}/members/{member.id}"
    r = client.patch(url, json={"role": "billing"}, headers=h)
    assert r.status_code == 400 and r.json()["detail"] == ROLE_ERR
    assert client.patch(url, json={"role": "admin"}, headers=h).status_code == 200
    assert client.patch(url, json={"is_active": True}, headers=h).status_code == 200


async def test_invite_rejects_non_worthwise_role(client, tenant_world):
    org_id, _, _, h = tenant_world
    r = client.post(f"/orgs/{org_id}/invite", json={"email": "x@example.com", "role": "billing"}, headers=h)
    assert r.status_code == 400 and r.json()["detail"] == ROLE_ERR
    r = client.post(f"/orgs/{org_id}/invite", json={"email": "x@example.com", "role": "viewer"}, headers=h)
    assert r.status_code == 200, r.text


async def test_ordinary_org_still_accepts_any_role(client, test_db):
    org = Organization(id=uuid4(), name="Plain")
    test_db.add(org)
    owner = await _new_user(test_db, email="plain.owner@example.com")
    target = await _new_user(test_db, email="plain.target@example.com")
    test_db.add(UserOrganization(user_id=owner.id, org_id=org.id, role="owner"))
    await test_db.commit()
    h = {"Authorization": "Bearer " + TokenService.create_access_token(owner.id, org.id, [])}
    r = client.post(f"/orgs/{org.id}/members", json={"email": target.email, "role": "developer"}, headers=h)
    assert r.status_code == 200, r.text


# ── fix round 1: inactive memberships / orgs ─────────────────────────────────

async def test_deactivated_own_tenant_membership_is_403_not_reused(client, test_db, app_auto, new_user):
    oid = await TenantService.ensure_tenant_org(test_db, app=app_auto, user=new_user)
    await test_db.commit()
    m = (await test_db.execute(select(UserOrganization).where(
        UserOrganization.user_id == new_user.id, UserOrganization.org_id == oid))).scalar_one()
    m.is_active = False
    await test_db.commit()

    with pytest.raises(HTTPException) as exc:
        await TenantService.ensure_tenant_org(test_db, app=app_auto, user=new_user)
    assert exc.value.status_code == 403
    assert exc.value.detail == "no organization for this application"

    r = _authorize(client, app_auto, TokenService.create_access_token(new_user.id, oid, []))
    assert r.status_code == 403
    assert r.json()["detail"] == "no organization for this application"
    assert await _count(test_db, OAuth2AuthCode) == 0
    assert await _count(test_db, AppTenant) == 1


async def test_inactive_linked_org_is_skipped(client, test_db, app_manual, new_user):
    dead = Organization(id=uuid4(), name="Dead", is_active=False)
    live = Organization(id=uuid4(), name="Live")
    test_db.add_all([dead, live])
    await test_db.commit()
    test_db.add_all([
        AppTenant(app_id=app_manual.id, org_id=dead.id),
        AppTenant(app_id=app_manual.id, org_id=live.id),
        UserOrganization(user_id=new_user.id, org_id=dead.id, role="owner", is_default=True,
                         joined_at=_naive_now() - timedelta(days=5)),
        UserOrganization(user_id=new_user.id, org_id=live.id, role="viewer", joined_at=_naive_now()),
    ])
    await test_db.commit()
    assert await TenantService.ensure_tenant_org(test_db, app=app_manual, user=new_user) == live.id
    assert not await TenantService.is_linked_member(
        test_db, app_id=app_manual.id, user_id=new_user.id, org_id=dead.id)
    # a session scoped to the inactive org is not honoured
    row = await _code_row(test_db, _authorize(
        client, app_manual, TokenService.create_access_token(new_user.id, dead.id, [])))
    assert row.org_id == live.id


async def test_authorize_passes_the_signup_hint_to_the_sign_in_page(client, test_db):
    _, app = await _platform_app(test_db)
    r = client.get("/oauth/authorize", params={
        "client_id": app.client_id, "redirect_uri": REDIRECT, "response_type": "code", "screen_hint": "signup",
    }, follow_redirects=False)
    assert r.status_code == 302 and "screen_hint=signup" in r.headers["location"]
    r = client.get("/oauth/authorize", params={
        "client_id": app.client_id, "redirect_uri": REDIRECT, "response_type": "code", "screen_hint": "<script>",
    }, follow_redirects=False)
    assert "screen_hint" not in r.headers["location"]
