import hashlib
import hmac
import json
import os
import sys
from uuid import uuid4

import httpx
import pytest
import respx
from sqlalchemy import select

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models import AppTenant, Organization, RegisteredApp, UserOrganization
from services.crypto_service import decrypt, encrypt
from services.token_service import TokenService
from services.webhook_service import WebhookService
from tests.test_auth import client, test_db  # noqa: F401  (fixtures)
from tests.test_tenant_provisioning import _new_user, _platform_app

SECRET = "whsec_test_secret"
HOOK_URL = "https://ww.example.com/hooks/authyantra"


def _hdrs(user, org):
    return {"Authorization": "Bearer " + TokenService.create_access_token(user.id, org.id, [])}


@pytest.fixture
def captured(monkeypatch):
    calls = []

    async def fake(app_id, url, secret, event_type, payload, attempt=1):
        calls.append((event_type, url, payload))

    monkeypatch.setattr(WebhookService, "_deliver_app", staticmethod(fake))
    return calls


@pytest.fixture
async def world(test_db):
    _, app = await _platform_app(test_db)
    app.webhook_url = HOOK_URL
    app.webhook_secret_encrypted = encrypt(SECRET)
    owner = await _new_user(test_db, email="owner@example.com")
    member = await _new_user(test_db, email="member@example.com")
    org_a = Organization(id=uuid4(), name="A")
    org_b = Organization(id=uuid4(), name="B")
    org_free = Organization(id=uuid4(), name="Unlinked")
    test_db.add_all([org_a, org_b, org_free])
    await test_db.commit()
    test_db.add_all([
        UserOrganization(user_id=owner.id, org_id=org_a.id, role="owner", is_default=True),
        UserOrganization(user_id=owner.id, org_id=org_b.id, role="owner"),
        UserOrganization(user_id=owner.id, org_id=org_free.id, role="owner"),
        UserOrganization(user_id=member.id, org_id=org_a.id, role="editor", is_default=True),
        UserOrganization(user_id=member.id, org_id=org_b.id, role="editor"),
        UserOrganization(user_id=member.id, org_id=org_free.id, role="editor"),
        AppTenant(app_id=app.id, org_id=org_a.id),
        AppTenant(app_id=app.id, org_id=org_b.id),
    ])
    await test_db.commit()
    return app, owner, member, org_a, org_b, org_free


async def test_member_removed_fires_to_linked_app(client, world, captured):
    app, owner, member, org_a, *_ = world
    r = client.delete(f"/orgs/{org_a.id}/members/{member.id}", headers=_hdrs(owner, org_a))
    assert r.status_code == 200, r.text
    assert captured == [("member.removed", HOOK_URL, {"org_id": str(org_a.id), "user_id": str(member.id)})]


async def test_unlinked_org_fires_nothing(client, world, captured):
    _, owner, member, _, _, org_free = world
    r = client.delete(f"/orgs/{org_free.id}/members/{member.id}", headers=_hdrs(owner, org_free))
    assert r.status_code == 200, r.text
    assert captured == []


async def test_app_without_webhook_url_gets_nothing(client, test_db, world, captured):
    app, owner, member, org_a, *_ = world
    app.webhook_url = None
    await test_db.commit()
    client.delete(f"/orgs/{org_a.id}/members/{member.id}", headers=_hdrs(owner, org_a))
    assert captured == []


async def test_inactive_app_gets_nothing(client, test_db, world, captured):
    app, owner, member, org_a, *_ = world
    app.is_active = False
    await test_db.commit()
    client.delete(f"/orgs/{org_a.id}/members/{member.id}", headers=_hdrs(owner, org_a))
    assert captured == []


async def test_role_changed_fires_only_on_actual_change(client, world, captured):
    _, owner, member, org_a, *_ = world
    h = _hdrs(owner, org_a)
    r = client.patch(f"/orgs/{org_a.id}/members/{member.id}", json={"role": "editor"}, headers=h)
    assert r.status_code == 200, r.text
    assert captured == []
    r = client.patch(f"/orgs/{org_a.id}/members/{member.id}", json={"role": "viewer"}, headers=h)
    assert r.status_code == 200, r.text
    assert captured == [("member.role_changed", HOOK_URL,
                         {"org_id": str(org_a.id), "user_id": str(member.id), "role": "viewer"})]


async def test_deactivation_fires_member_removed(client, world, captured):
    _, owner, member, org_a, *_ = world
    r = client.patch(f"/orgs/{org_a.id}/members/{member.id}", json={"is_active": False},
                     headers=_hdrs(owner, org_a))
    assert r.status_code == 200, r.text
    assert captured == [("member.removed", HOOK_URL, {"org_id": str(org_a.id), "user_id": str(member.id)})]


async def test_user_blocked_fires_once_per_app(client, test_db, world, captured, monkeypatch):
    # blocking reaches the whole account, so the platform super user does it
    from config import get_settings
    from tests.test_app_role_catalog import _make_super_user
    _, _, member, org_a, org_b, _ = world
    home = Organization(id=uuid4(), name="Platform home")
    test_db.add(home)
    await test_db.commit()
    monkeypatch.setattr(get_settings(), "PLATFORM_ORG_ID", str(home.id))
    su = await _make_super_user(test_db, home, "su-hooks@example.com")
    r = client.post(f"/orgs/{org_a.id}/users/{member.id}/block", json={"reason": "abuse"},
                    headers=_hdrs(su, home))
    assert r.status_code == 200, r.text
    assert captured == [("user.blocked", HOOK_URL, {"user_id": str(member.id)})]  # each app once, not per org


async def test_org_deleted_fires(client, world, captured):
    _, owner, _, org_a, *_ = world
    r = client.delete(f"/orgs/{org_a.id}", headers=_hdrs(owner, org_a))
    assert r.status_code == 200, r.text
    assert captured == [("org.deleted", HOOK_URL, {"org_id": str(org_a.id)})]


async def test_account_delete_and_deactivate_fire_user_deleted(client, world, captured):
    _, _, member, org_a, *_ = world
    r = client.patch("/auth/me/deactivate", headers=_hdrs(member, org_a))
    assert r.status_code == 200, r.text
    assert captured == [("user.deleted", HOOK_URL, {"user_id": str(member.id)})]  # each app once
    captured.clear()
    r = client.delete("/auth/me", headers=_hdrs(member, org_a))
    assert r.status_code == 200, r.text
    assert captured == [("user.deleted", HOOK_URL, {"user_id": str(member.id)})]  # each app once


async def test_failed_change_does_not_fire(client, world, captured):
    _, owner, _, org_a, *_ = world
    r = client.delete(f"/orgs/{org_a.id}/members/{uuid4()}", headers=_hdrs(owner, org_a))
    assert r.status_code == 404
    assert captured == []


# ── delivery ────────────────────────────────────────────────────────────────

@respx.mock
async def test_deliver_app_signs_timestamp_and_body():
    route = respx.post(HOOK_URL).mock(return_value=httpx.Response(200))
    await WebhookService._deliver_app(uuid4(), HOOK_URL, SECRET, "member.removed",
                                      {"org_id": "o", "user_id": "u"})
    assert route.call_count == 1
    req = route.calls[0].request
    ts = req.headers["X-AuthYantra-Timestamp"]
    assert ts.isdigit()
    assert req.headers["X-AuthYantra-Event"] == "member.removed"
    expected = hmac.new(SECRET.encode(), f"{ts}.".encode() + req.content, hashlib.sha256).hexdigest()
    assert req.headers["X-AuthYantra-Signature-256"] == f"sha256={expected}"
    assert json.loads(req.content)["data"] == {"org_id": "o", "user_id": "u"}


@respx.mock
async def test_deliver_app_retries_then_gives_up(monkeypatch):
    import services.webhook_service as ws
    slept = []

    async def no_sleep(d):
        slept.append(d)

    monkeypatch.setattr(ws.asyncio, "sleep", no_sleep)
    route = respx.post(HOOK_URL).mock(return_value=httpx.Response(500))
    await WebhookService._deliver_app(uuid4(), HOOK_URL, SECRET, "org.deleted", {"org_id": "o"})
    assert route.call_count == ws.MAX_RETRIES
    assert slept == ws.RETRY_DELAYS[:ws.MAX_RETRIES - 1]


# ── apps PATCH ──────────────────────────────────────────────────────────────

async def test_apps_patch_stores_secret_encrypted_and_never_echoes(client, test_db, world):
    app, owner, _, org_a, *_ = world
    plat = app.organization_id
    test_db.add(UserOrganization(user_id=owner.id, org_id=plat, role="owner"))
    await test_db.commit()
    r = client.patch(f"/orgs/{plat}/apps/{app.id}",
                     json={"webhook_url": "https://new.example.com/h", "webhook_secret": "s3cret-value"},
                     headers=_hdrs(owner, org_a))
    assert r.status_code == 200, r.text
    assert "s3cret-value" not in r.text
    body = r.json()
    assert body["webhook_url"] == "https://new.example.com/h" and body["has_webhook_secret"] is True
    assert "webhook_secret" not in body and "webhook_secret_encrypted" not in body
    await test_db.refresh(app)
    assert app.webhook_secret_encrypted != "s3cret-value"
    assert decrypt(app.webhook_secret_encrypted) == "s3cret-value"


async def test_apps_patch_rejects_non_https(client, test_db, world):
    app, owner, _, org_a, *_ = world
    plat = app.organization_id
    test_db.add(UserOrganization(user_id=owner.id, org_id=plat, role="owner"))
    await test_db.commit()
    for bad in ("http://evil.example.com/h", "ftp://x.example.com", "not a url"):
        r = client.patch(f"/orgs/{plat}/apps/{app.id}", json={"webhook_url": bad},
                         headers=_hdrs(owner, org_a))
        assert r.status_code in (400, 422), (bad, r.text)
    r = client.patch(f"/orgs/{plat}/apps/{app.id}", json={"webhook_url": "http://localhost:9000/h"},
                     headers=_hdrs(owner, org_a))
    assert r.status_code == 200, r.text
