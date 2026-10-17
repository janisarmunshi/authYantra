import os
import sys
from uuid import uuid4

import pytest
from jose import jwt
from sqlalchemy import select

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import get_settings
from models import AppTenant, Organization, RefreshToken, UserOrganization
from scripts.seed_worthwise_role_catalog import DEFAULT_ROLE_PERMISSIONS
from services.token_service import TokenService
from tests.test_auth import client, test_db  # noqa: F401  (fixtures)
from tests.test_tenant_provisioning import _new_user, _platform_app

settings = get_settings()


@pytest.fixture
async def world(test_db):
    _, app = await _platform_app(test_db)
    user = await _new_user(test_db, email="multi@example.com", display_name="Multi")
    org_a = Organization(id=uuid4(), name="A")
    org_b = Organization(id=uuid4(), name="B")
    org_c = Organization(id=uuid4(), name="C-unlinked")
    test_db.add_all([org_a, org_b, org_c])
    await test_db.commit()
    test_db.add_all([
        UserOrganization(user_id=user.id, org_id=org_a.id, role="owner", is_default=True),
        UserOrganization(user_id=user.id, org_id=org_b.id, role="editor"),
        UserOrganization(user_id=user.id, org_id=org_c.id, role="editor"),
        AppTenant(app_id=app.id, org_id=org_a.id),
        AppTenant(app_id=app.id, org_id=org_b.id),
    ])
    await test_db.commit()
    hdrs = {"Authorization": "Bearer " + TokenService.create_access_token(user.id, org_a.id, [])}
    return app, user, org_a, org_b, org_c, hdrs


async def test_switch_org_with_client_id_returns_app_audience(client, test_db, world):
    app, user, _, org_b, _, hdrs = world
    r = client.post(f"/auth/switch-org/{org_b.id}", json={"client_id": app.client_id}, headers=hdrs)
    assert r.status_code == 200, r.text
    body = r.json()
    p = jwt.get_unverified_claims(body["access_token"])
    assert p["aud"] == app.client_id
    assert p["org_id"] == str(org_b.id)
    assert p["org_role"] == "editor"
    assert p["permissions"] == DEFAULT_ROLE_PERMISSIONS["editor"]
    assert body["token_type"] == "Bearer"
    assert body["expires_in"] == app.access_token_lifetime == p["exp"] - p["iat"]
    row = (await test_db.execute(select(RefreshToken).where(
        RefreshToken.token_hash == TokenService.hash_token(body["refresh_token"])))).scalar_one()
    assert row.app_id == app.id and row.user_id == user.id


async def test_switch_org_accepts_client_id_query_param(client, world):
    app, _, _, org_b, _, hdrs = world
    r = client.post(f"/auth/switch-org/{org_b.id}?client_id={app.client_id}", headers=hdrs)
    assert r.status_code == 200, r.text
    assert jwt.get_unverified_claims(r.json()["access_token"])["aud"] == app.client_id


async def test_switch_org_refresh_token_bound_to_app(client, test_db, world):
    app, _, _, org_b, _, hdrs = world
    _, other_app = await _platform_app(test_db)
    body = client.post(f"/auth/switch-org/{org_b.id}", json={"client_id": app.client_id}, headers=hdrs).json()
    r = client.post("/oauth/token", data={
        "grant_type": "refresh_token", "refresh_token": body["refresh_token"], "client_id": other_app.client_id})
    assert r.status_code == 400 and "client" in r.json()["detail"].lower()
    r = client.post("/oauth/token", data={
        "grant_type": "refresh_token", "refresh_token": body["refresh_token"], "client_id": app.client_id})
    assert r.status_code == 200, r.text
    p = jwt.get_unverified_claims(r.json()["access_token"])
    assert p["org_id"] == str(org_b.id) and p["aud"] == app.client_id


async def test_switch_org_rejects_org_not_linked_to_app(client, world):
    app, _, _, _, org_c, hdrs = world
    r = client.post(f"/auth/switch-org/{org_c.id}", json={"client_id": app.client_id}, headers=hdrs)
    assert r.status_code == 403
    assert r.json()["detail"] == "You are not an active member of this organization for this application"


async def test_switch_org_unknown_client_id(client, world):
    _, _, _, org_b, _, hdrs = world
    r = client.post(f"/auth/switch-org/{org_b.id}", json={"client_id": "nope"}, headers=hdrs)
    assert r.status_code == 400 and r.json()["detail"] == "Unknown client_id"


async def test_switch_org_without_client_id_is_first_party(client, world):
    _, _, _, org_b, _, hdrs = world
    r = client.post(f"/auth/switch-org/{org_b.id}", headers=hdrs)
    assert r.status_code == 200, r.text
    p = jwt.get_unverified_claims(r.json()["access_token"])
    assert p["aud"] == settings.ISSUER and p["org_id"] == str(org_b.id)


# ── I2: the presented token's audience must be authYantra or the requested app ──

def _app_hdrs(user, org, client_id):
    return {"Authorization": "Bearer " + TokenService.create_access_token(user.id, org.id, [], aud=client_id)}


async def test_switch_org_refuses_token_of_another_app(client, test_db, world):
    app, user, org_a, org_b, _, _ = world
    _, other_app = await _platform_app(test_db)
    test_db.add(AppTenant(app_id=other_app.id, org_id=org_b.id))
    await test_db.commit()
    hdrs = _app_hdrs(user, org_a, app.client_id)
    r = client.post(f"/auth/switch-org/{org_b.id}", json={"client_id": other_app.client_id}, headers=hdrs)
    assert r.status_code == 403, r.text
    # an app token cannot be laundered into a first-party token either
    r = client.post(f"/auth/switch-org/{org_b.id}", headers=hdrs)
    assert r.status_code == 403, r.text


async def test_switch_org_app_token_into_same_app_works(client, world):
    app, user, org_a, org_b, _, _ = world
    r = client.post(f"/auth/switch-org/{org_b.id}", json={"client_id": app.client_id},
                    headers=_app_hdrs(user, org_a, app.client_id))
    assert r.status_code == 200, r.text
    assert jwt.get_unverified_claims(r.json()["access_token"])["aud"] == app.client_id


async def test_switch_org_first_party_token_into_app_works(client, world):
    app, _, _, org_b, _, hdrs = world  # hdrs = first-party (aud = ISSUER)
    r = client.post(f"/auth/switch-org/{org_b.id}", json={"client_id": app.client_id}, headers=hdrs)
    assert r.status_code == 200, r.text
