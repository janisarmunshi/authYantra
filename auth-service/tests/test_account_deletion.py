"""Deleting your own account: closed now, erased after the grace period unless kept by the emailed link."""
import os
import sys
from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models import AppTenant, Organization, RefreshToken, User, UserOrganization
from services import account_deletion
from services.crypto_service import encrypt
from services.token_service import TokenService
from services.webhook_service import WebhookService
from tests.test_auth import client, test_db  # noqa: F401  (fixtures)
from tests.test_tenant_provisioning import _new_user, _platform_app

HOOK_URL = "https://ww.example.com/hooks/authyantra"


@pytest.fixture
def captured(monkeypatch):
    calls = []

    async def fake(app_id, url, secret, event_type, payload, attempt=1):
        calls.append((event_type, payload))

    monkeypatch.setattr(WebhookService, "_deliver_app", staticmethod(fake))
    return calls


@pytest.fixture
def mails(monkeypatch):
    sent = []

    async def fake(to_email, subject, html_body, text_body=None, **kw):
        sent.append((to_email, text_body or html_body))

    monkeypatch.setattr(account_deletion, "send_email", fake)
    return sent


@pytest.fixture
async def world(test_db):
    _, app = await _platform_app(test_db)
    app.webhook_url = HOOK_URL
    app.webhook_secret_encrypted = encrypt("whsec_x")
    me = await _new_user(test_db, email="me@example.com", display_name="Me")
    other = await _new_user(test_db, email="other@example.com")
    mine = Organization(id=uuid4(), name="Just me")
    shared = Organization(id=uuid4(), name="Family")
    test_db.add_all([mine, shared])
    await test_db.commit()
    test_db.add_all([
        UserOrganization(user_id=me.id, org_id=mine.id, role="owner", is_default=True),
        UserOrganization(user_id=me.id, org_id=shared.id, role="editor"),
        UserOrganization(user_id=other.id, org_id=shared.id, role="owner", is_default=True),
        AppTenant(app_id=app.id, org_id=mine.id),
        AppTenant(app_id=app.id, org_id=shared.id),
        RefreshToken(user_id=me.id, token_hash="h" * 64, expires_at=datetime.utcnow() + timedelta(days=1)),
    ])
    await test_db.commit()
    return me, other, mine, shared


def _hdrs(user, org):
    return {"Authorization": "Bearer " + TokenService.create_access_token(user.id, org.id, [])}


def _token_from(mail_text):
    return mail_text.split("token=")[1].split()[0]


async def _await_background():
    import asyncio
    for _ in range(5):
        await asyncio.sleep(0)


async def test_owner_of_a_shared_org_must_hand_over_first(client, world, mails):
    me, other, mine, shared = world
    r = client.post("/auth/me/deletion", headers=_hdrs(other, shared))
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["organizations"] == ["Family"]
    assert mails == []


async def test_request_closes_now_and_link_keeps_the_account(client, test_db, world, mails, captured):
    me, _, mine, _ = world
    r = client.post("/auth/me/deletion", headers=_hdrs(me, mine))
    assert r.status_code == 200, r.text
    assert r.json()["grace_days"] == 7
    await _await_background()
    await test_db.refresh(me)
    assert me.is_active is False and me.deletion_requested_at is not None
    tokens = (await test_db.execute(select(RefreshToken).where(RefreshToken.user_id == me.id))).scalars().all()
    assert all(t.is_revoked for t in tokens)
    # signed out of the apps now; nothing erased yet
    assert captured == [("user.sessions_revoked", {"user_id": str(me.id)})]  # each app once
    assert len(mails) == 1 and mails[0][0] == "me@example.com"

    assert client.post("/auth/deletion/cancel", json={"token": "wrong"}).status_code == 400
    r = client.post("/auth/deletion/cancel", json={"token": _token_from(mails[0][1])})
    assert r.status_code == 200, r.text
    await test_db.refresh(me)
    assert me.is_active is True and me.deletion_requested_at is None and me.deletion_token_hash is None
    # the link works once
    assert client.post("/auth/deletion/cancel", json={"token": _token_from(mails[0][1])}).status_code == 400


async def test_purge_waits_for_the_grace_period(client, test_db, world, mails, captured):
    me, _, mine, _ = world
    client.post("/auth/me/deletion", headers=_hdrs(me, mine))
    assert await account_deletion.purge_due(test_db, now=datetime.utcnow() + timedelta(days=6)) == 0
    await test_db.refresh(me)
    assert me.email == "me@example.com"


async def test_purge_erases_person_and_their_own_org_and_keeps_shared(client, test_db, world, mails, captured):
    me, other, mine, shared = world
    me_id, mine_id, shared_id = me.id, mine.id, shared.id
    client.post("/auth/me/deletion", headers=_hdrs(me, mine))
    await _await_background()
    assert await account_deletion.purge_due(test_db, now=datetime.utcnow() + timedelta(days=8)) == 1
    await _await_background()

    test_db.expire_all()
    gone = await test_db.get(User, me_id)
    assert gone.email.endswith("@deleted.invalid") and gone.display_name is None and gone.password_hash is None
    assert gone.is_active is False and gone.deletion_requested_at is None
    assert await test_db.get(Organization, mine_id) is None
    assert await test_db.get(Organization, shared_id) is not None
    left = (await test_db.execute(select(UserOrganization).where(UserOrganization.user_id == me_id))).scalars().all()
    assert left == []
    assert ("org.deleted", {"org_id": str(mine_id), "erase": True}) in captured
    assert ("user.deleted", {"user_id": str(me_id)}) in captured
    assert not any(e == "org.deleted" and p["org_id"] == str(shared_id) for e, p in captured)

    # the old link no longer brings it back
    assert client.post("/auth/deletion/cancel", json={"token": _token_from(mails[0][1])}).status_code == 400
