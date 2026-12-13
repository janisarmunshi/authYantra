"""Resend an invitation, ask for a new link when it expired, and never let an expired link register silently."""
from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from models import OrgInvite, User, UserOrganization
from services import invite_service
from tests.test_auth import client, test_db  # noqa: F401  (fixtures)
from tests.test_last_owner import _hdr, tenant  # noqa: F401  (fixture)


@pytest.fixture
def sent(monkeypatch):
    mails = []

    async def fake_send(**kw):
        mails.append(kw)
    monkeypatch.setattr(invite_service, "send_invite_email", fake_send)
    return mails


async def _invite(db, org, owner, email="new@example.com", expired=False, invite_type="signup"):
    invite, raw = await invite_service.issue(
        db, org_id=org.id, email=email, role="editor", invite_type=invite_type, invited_by=owner.id)
    if expired:
        invite.expires_at = datetime.utcnow() - timedelta(hours=1)
        await db.commit()
    return invite, raw


async def _settle():
    import asyncio
    await asyncio.sleep(0.05)


async def test_resend_replaces_the_link(client, test_db, tenant, sent):
    org, owner, _ = tenant
    invite, raw = await _invite(test_db, org, owner)
    r = client.post(f"/orgs/{org.id}/invites/{invite.id}/resend", headers=_hdr(owner, org))
    assert r.status_code == 200, r.text
    await _settle()
    assert len(sent) == 1 and sent[0]["to_email"] == "new@example.com"
    assert raw not in sent[0]["invite_link"]
    await test_db.refresh(invite)
    assert invite.accepted_at is not None  # the old link no longer works


async def test_resend_needs_an_admin(client, test_db, tenant, sent):
    org, owner, editor = tenant
    invite, _ = await _invite(test_db, org, owner)
    assert client.post(f"/orgs/{org.id}/invites/{invite.id}/resend", headers=_hdr(editor, org)).status_code == 403


async def test_expired_invites_are_listed_for_resending(client, test_db, tenant):
    org, owner, _ = tenant
    await _invite(test_db, org, owner, expired=True)
    listed = client.get(f"/orgs/{org.id}/invites", headers=_hdr(owner, org)).json()
    assert [i["invited_email"] for i in listed] == ["new@example.com"]
    assert listed[0]["expired"] is True


async def test_expired_link_can_ask_for_a_new_one(client, test_db, tenant, sent):
    org, owner, _ = tenant
    _, raw = await _invite(test_db, org, owner, expired=True)
    r = client.post("/auth/invites/request-new-link", json={"token": raw})
    assert r.status_code == 200 and r.json() == {"sent": True}
    await _settle()
    assert len(sent) == 1 and sent[0]["to_email"] == "new@example.com"


async def test_unknown_token_reveals_nothing(client, test_db, sent):
    r = client.post("/auth/invites/request-new-link", json={"token": "nope"})
    assert r.status_code == 200 and r.json() == {"sent": True}
    await _settle()
    assert sent == []


async def test_new_link_requests_are_rate_limited(client, test_db, tenant, sent):
    org, owner, _ = tenant
    _, raw = await _invite(test_db, org, owner, expired=True)
    codes = []
    for _ in range(4):
        r = client.post("/auth/invites/request-new-link", json={"token": raw})
        codes.append(r.status_code)
    assert codes[-1] == 429
    assert codes.count(200) <= invite_service.NEW_LINKS_PER_HOUR


async def test_register_with_expired_invite_is_refused_and_creates_nothing(client, test_db, tenant):
    org, owner, _ = tenant
    _, raw = await _invite(test_db, org, owner, email="late@example.com", expired=True)
    r = client.post("/auth/register", json={"email": "late@example.com", "password": "Securepass123!", "invite_token": raw})
    assert r.status_code == 410 and r.json()["detail"] == "invite_expired"
    assert (await test_db.execute(select(User).where(User.email == "late@example.com"))).scalar_one_or_none() is None


async def test_accept_with_expired_invite_says_expired(client, test_db, tenant):
    org, owner, editor = tenant
    from uuid import uuid4 as _u
    from models import Organization
    other = Organization(id=_u(), name="Other")
    test_db.add(other)
    await test_db.commit()
    _, raw = await invite_service.issue(test_db, org_id=other.id, email="e@example.com", role="viewer",
                                        invite_type="membership", invited_by=owner.id)
    inv = (await test_db.execute(select(OrgInvite).where(OrgInvite.org_id == other.id))).scalar_one()
    inv.expires_at = datetime.utcnow() - timedelta(minutes=1)
    await test_db.commit()
    r = client.post("/auth/accept-invite", json={"token": raw}, headers=_hdr(editor, org))
    assert r.status_code == 410 and r.json()["detail"] == "invite_expired"


async def test_inviting_a_removed_member_says_restore(client, test_db, tenant):
    org, owner, editor = tenant
    m = (await test_db.execute(select(UserOrganization).where(
        UserOrganization.user_id == editor.id, UserOrganization.org_id == org.id))).scalar_one()
    m.is_active = False
    await test_db.commit()
    r = client.post(f"/orgs/{org.id}/invite", json={"email": "e@example.com", "role": "editor"}, headers=_hdr(owner, org))
    assert r.status_code == 400 and "Restore" in r.json()["detail"]
