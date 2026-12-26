"""What the super user can do to an account: block, unblock, close with the waiting period, restore."""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from models import AuditLog, RefreshToken, User
from services import account_deletion
from tests.platform_world import hdr, platform  # noqa: F401  (fixture)
from tests.test_app_role_catalog import _make_super_user
from tests.test_auth import client, test_db  # noqa: F401  (fixtures)


@pytest.fixture
def mails(monkeypatch):
    sent = []

    async def fake(to_email, subject, html_body, text_body=None, **kw):
        sent.append((to_email, subject, text_body or html_body))

    monkeypatch.setattr(account_deletion, "send_email", fake)
    return sent


async def _settle():
    import asyncio
    for _ in range(5):
        await asyncio.sleep(0)


async def _fresh(db, user_id):
    db.expire_all()
    return await db.get(User, user_id)


async def _audit(db, action, target_id):
    return (await db.execute(select(AuditLog).where(
        AuditLog.action == action, AuditLog.resource_id == str(target_id)))).scalars().all()


async def test_block_and_unblock(client, test_db, platform):
    p = platform
    alice_id, su_id = p["alice"].id, p["su"].id
    test_db.add(RefreshToken(user_id=alice_id, token_hash="a" * 64, expires_at=datetime.utcnow() + timedelta(days=1)))
    await test_db.commit()
    h = hdr(p["su"], p["home"])
    assert client.post(f"/admin/users/{alice_id}/block", json={}, headers=h).status_code == 422
    r = client.post(f"/admin/users/{alice_id}/block", json={"reason": "spam"}, headers=h)
    assert r.status_code == 200, r.text
    alice = await _fresh(test_db, alice_id)
    assert alice.is_blocked and alice.blocked_reason == "spam" and alice.blocked_by_id == su_id
    tokens = (await test_db.execute(select(RefreshToken).where(RefreshToken.user_id == alice_id))).scalars().all()
    assert all(t.is_revoked for t in tokens)
    [entry] = await _audit(test_db, "user.blocked", alice_id)
    assert entry.user_id == su_id and entry.org_id is None
    r = client.post(f"/admin/users/{alice_id}/unblock", headers=h)
    assert r.status_code == 200, r.text
    assert (await _fresh(test_db, alice_id)).is_blocked is False
    assert len(await _audit(test_db, "user.unblocked", alice_id)) == 1


async def test_admin_deletion_closes_and_emails_admin_wording(client, test_db, platform, mails):
    p = platform
    alice_id = p["alice"].id
    r = client.post(f"/admin/users/{alice_id}/deletion", json={"reason": "asked by phone"}, headers=hdr(p["su"], p["home"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["grace_days"] == 7 and body["erased_with_account"] == ["Just me"]
    alice = await _fresh(test_db, alice_id)
    assert alice.is_active is False and alice.deletion_requested_at is not None
    await _settle()
    [(to, subject, text)] = mails
    erase_on = alice.deletion_requested_at + timedelta(days=7)
    assert to == "alice@example.com" and subject == "Your account has been closed"
    assert "An administrator has closed your account" in text and f"{erase_on:%d %b %Y}" in text
    assert "/account/keep?token=" in text and "as you asked" not in text
    [entry] = await _audit(test_db, "user.deletion_requested", alice_id)
    assert entry.details["by_admin"] is True and entry.details["reason"] == "asked by phone"


async def test_admin_deletion_refusals(client, test_db, platform, mails):
    p = platform
    h = hdr(p["su"], p["home"])
    assert client.post(f"/admin/users/{p['su'].id}/deletion", json={"reason": "x"}, headers=h).status_code == 400
    su2 = await _make_super_user(test_db, p["home"], "su2@example.com")
    assert client.post(f"/admin/users/{su2.id}/deletion", json={"reason": "x"}, headers=h).status_code == 409
    r = client.post(f"/admin/users/{p['bob'].id}/deletion", json={"reason": "x"}, headers=h)
    assert r.status_code == 409 and r.json()["detail"] == {"code": "hand_over_first", "organizations": ["Family"]}
    assert client.post(f"/admin/users/{p['alice'].id}/deletion", json={"reason": "x"}, headers=h).status_code == 200
    assert client.post(f"/admin/users/{p['alice'].id}/deletion", json={"reason": "x"}, headers=h).status_code == 409


async def test_restore_reopens_account(client, test_db, platform, mails):
    p = platform
    alice_id = p["alice"].id
    h = hdr(p["su"], p["home"])
    client.post(f"/admin/users/{alice_id}/deletion", json={"reason": "x"}, headers=h)
    r = client.post(f"/admin/users/{alice_id}/restore", headers=h)
    assert r.status_code == 200, r.text
    alice = await _fresh(test_db, alice_id)
    assert alice.is_active is True and alice.deletion_requested_at is None and alice.deletion_token_hash is None
    [entry] = await _audit(test_db, "user.deletion_cancelled", alice_id)
    assert entry.details["by_admin"] is True


async def test_restore_not_pending_is_409(client, test_db, platform):
    p = platform
    assert client.post(f"/admin/users/{p['alice'].id}/restore", headers=hdr(p["su"], p["home"])).status_code == 409


async def test_restore_keeps_block(client, test_db, platform, mails):
    p = platform
    alice_id = p["alice"].id
    h = hdr(p["su"], p["home"])
    client.post(f"/admin/users/{alice_id}/block", json={"reason": "abuse"}, headers=h)
    client.post(f"/admin/users/{alice_id}/deletion", json={"reason": "abuse"}, headers=h)
    client.post(f"/admin/users/{alice_id}/restore", headers=h)
    assert (await _fresh(test_db, alice_id)).is_blocked is True
    r = client.post("/auth/login", json={"email": "alice@example.com", "password": "securepassword123"})
    assert r.status_code == 403 and "blocked" in r.json()["detail"].lower()


async def test_block_refuses_self_and_other_super_users(client, test_db, platform):
    p = platform
    other = await _make_super_user(test_db, p["home"], "su2@example.com")
    other_id, su_id = other.id, p["su"].id
    h = hdr(p["su"], p["su_own"])  # signed in to their own organization, still the super user
    r = client.post(f"/admin/users/{su_id}/block", json={"reason": "x"}, headers=h)
    assert r.status_code == 400, r.text
    r = client.post(f"/admin/users/{other_id}/block", json={"reason": "x"}, headers=h)
    assert r.status_code == 409 and "runs the platform" in r.json()["detail"]
    assert (await _fresh(test_db, su_id)).is_blocked is False
    assert (await _fresh(test_db, other_id)).is_blocked is False


async def test_keep_link_on_blocked_account_says_it_stays_blocked(client, test_db, platform, mails):
    from tests.test_account_deletion import _token_from
    p = platform
    alice_id = p["alice"].id
    h = hdr(p["su"], p["home"])
    client.post(f"/admin/users/{alice_id}/block", json={"reason": "abuse"}, headers=h)
    client.post(f"/admin/users/{alice_id}/deletion", json={"reason": "abuse"}, headers=h)
    await _settle()
    r = client.post("/auth/deletion/cancel", json={"token": _token_from(mails[0][2])})
    assert r.status_code == 200, r.text
    assert r.json()["blocked"] is True and "can sign in" not in r.json()["message"]
    assert (await _fresh(test_db, alice_id)).is_blocked is True


async def test_platform_org_super_user_cannot_be_removed_or_demoted(client, test_db, platform):
    p = platform
    su2 = await _make_super_user(test_db, p["home"], "su3@example.com")
    h = hdr(p["su"], p["home"])
    url = f"/orgs/{p['home'].id}/members/{su2.id}"
    assert client.patch(url, json={"role": "viewer"}, headers=h).status_code == 409
    assert client.patch(url, json={"is_active": False}, headers=h).status_code == 409
    assert client.delete(url, headers=h).status_code == 409


async def test_org_owner_gets_403_on_admin_actions(client, test_db, platform):
    p = platform
    h = hdr(p["bob"], p["family"])
    a = p["alice"].id
    for path, body in ((f"/admin/users/{a}/block", {"reason": "x"}), (f"/admin/users/{a}/unblock", None),
                       (f"/admin/users/{a}/deletion", {"reason": "x"}), (f"/admin/users/{a}/restore", None)):
        assert client.post(path, json=body, headers=h).status_code == 403, path
