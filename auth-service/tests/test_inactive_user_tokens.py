"""C2: deactivated or blocked users cannot mint tokens on any path (R32)."""
import os
import sys
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models import AppTenant, Organization, RefreshToken, UserOrganization
from services.token_service import TokenService
from tests.test_auth import client, test_db  # noqa: F401  (fixtures)
from tests.test_central_iam_tokens import REDIRECT, _auth_code_exchange
from tests.test_tenant_provisioning import _new_user, _platform_app

DISABLE = [pytest.param("is_active", False, id="deactivated"),
           pytest.param("is_blocked", True, id="blocked")]


@pytest.fixture
async def world(test_db):
    _, app = await _platform_app(test_db)
    app.redirect_uris = [REDIRECT]
    user = await _new_user(test_db, email="victim@example.com")
    org = Organization(id=uuid4(), name="T")
    test_db.add(org)
    await test_db.commit()
    test_db.add_all([
        UserOrganization(user_id=user.id, org_id=org.id, role="owner", is_default=True),
        AppTenant(app_id=app.id, org_id=org.id),
    ])
    await test_db.commit()
    return app, user, org


async def _disable(db, user, attr, value):
    setattr(user, attr, value)
    await db.commit()


@pytest.mark.parametrize("attr,value", DISABLE)
async def test_switch_org_with_client_id_refuses_disabled_user(client, test_db, world, attr, value):
    app, user, org = world
    hdrs = {"Authorization": "Bearer " + TokenService.create_access_token(user.id, org.id, [])}
    await _disable(test_db, user, attr, value)
    r = client.post(f"/auth/switch-org/{org.id}", json={"client_id": app.client_id}, headers=hdrs)
    assert r.status_code in (401, 403), r.text
    r = client.post(f"/auth/switch-org/{org.id}", headers=hdrs)
    assert r.status_code in (401, 403), r.text


@pytest.mark.parametrize("attr,value", DISABLE)
async def test_oauth_refresh_grant_refuses_disabled_user(client, test_db, world, attr, value):
    app, user, org = world
    r = await _auth_code_exchange(client, test_db, org, user, app)
    assert r.status_code == 200, r.text
    rt = r.json()["refresh_token"]
    await _disable(test_db, user, attr, value)
    r = client.post("/oauth/token", data={
        "grant_type": "refresh_token", "refresh_token": rt, "client_id": app.client_id})
    assert r.status_code == 400, r.text
    assert "access_token" not in r.json()


@pytest.mark.parametrize("attr,value", DISABLE)
async def test_oauth_code_grant_refuses_disabled_user(client, test_db, world, attr, value):
    app, user, org = world
    await _disable(test_db, user, attr, value)
    r = await _auth_code_exchange(client, test_db, org, user, app)
    assert r.status_code == 400, r.text


@pytest.mark.parametrize("attr,value", DISABLE)
async def test_authorize_refuses_disabled_user(client, test_db, world, attr, value):
    app, user, org = world
    hdrs = {"Authorization": "Bearer " + TokenService.create_access_token(user.id, org.id, [])}
    await _disable(test_db, user, attr, value)
    r = client.get("/oauth/authorize", params={
        "client_id": app.client_id, "redirect_uri": REDIRECT, "response_type": "code"}, headers=hdrs)
    assert r.status_code in (401, 403), r.text


@pytest.mark.parametrize("attr,value", DISABLE)
async def test_first_party_refresh_refuses_disabled_user(client, test_db, world, attr, value):
    _, user, org = world
    raw = TokenService.create_refresh_token(user.id, org.id)
    test_db.add(RefreshToken(
        user_id=user.id, token_hash=TokenService.hash_token(raw), app_id=None,
        expires_at=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=1),
    ))
    await test_db.commit()
    await _disable(test_db, user, attr, value)
    r = client.post("/auth/token/refresh", json={"refresh_token": raw})
    assert r.status_code == 401, r.text


@pytest.mark.parametrize("attr,value", DISABLE)
async def test_issue_app_tokens_guard(test_db, world, attr, value):
    from fastapi import HTTPException
    from services.token_issuance import issue_app_tokens
    app, user, org = world
    await _disable(test_db, user, attr, value)
    with pytest.raises(HTTPException) as exc:
        await issue_app_tokens(test_db, app=app, user=user, org_id=org.id)
    assert exc.value.status_code == 403


# ── R35 residuals: Entra / Google / social token minting and POST /orgs ──────

@pytest.mark.parametrize("attr,value", DISABLE)
async def test_entra_tokens_refused_for_disabled_user(test_db, world, attr, value):
    from fastapi import HTTPException
    from services.entra_id_service import EntraIDService
    _, user, _ = world
    await _disable(test_db, user, attr, value)
    with pytest.raises(HTTPException) as exc:
        await EntraIDService.create_tokens_for_entra_user(test_db, user)
    assert exc.value.status_code == 403


@pytest.mark.parametrize("attr,value", DISABLE)
async def test_google_and_social_tokens_refused_for_disabled_user(test_db, world, attr, value):
    from fastapi import HTTPException
    from services.google_auth_service import GoogleAuthService
    from services.social_auth_service import SocialAuthService
    _, user, _ = world
    await _disable(test_db, user, attr, value)
    for svc in (GoogleAuthService, SocialAuthService):
        with pytest.raises(HTTPException) as exc:
            await svc.create_tokens(test_db, user)
        assert exc.value.status_code == 403


@pytest.mark.parametrize("attr,value", DISABLE)
async def test_create_org_refused_for_disabled_user(client, test_db, world, attr, value):
    from sqlalchemy import func, select
    _, user, org = world
    hdrs = {"Authorization": "Bearer " + TokenService.create_access_token(user.id, org.id, [])}
    before = (await test_db.execute(select(func.count()).select_from(Organization))).scalar_one()
    await _disable(test_db, user, attr, value)
    r = client.post("/orgs", json={"name": "Sneaky"}, headers=hdrs)
    assert r.status_code == 403, r.text
    assert "access_token" not in r.json()
    after = (await test_db.execute(select(func.count()).select_from(Organization))).scalar_one()
    assert after == before
