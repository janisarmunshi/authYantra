"""What the Platform pages read: user detail, filters and counts, and whether the console shows Platform."""
from datetime import datetime

from models import User
from tests.platform_world import hdr, platform  # noqa: F401  (fixture)
from tests.test_auth import client, test_db  # noqa: F401  (fixtures)


async def test_user_detail_lists_memberships_and_status(client, test_db, platform):
    p = platform
    alice = await test_db.get(User, p["alice"].id)
    alice.is_blocked, alice.blocked_reason, alice.blocked_by_id = True, "spam", p["su"].id
    alice.blocked_at = datetime.utcnow()
    await test_db.commit()
    r = client.get(f"/admin/users/{p['alice'].id}", headers=hdr(p["su"], p["home"]))
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["email"] == "alice@example.com"
    assert d["is_blocked"] is True and d["blocked_reason"] == "spam" and d["blocked_by"] == "su@example.com"
    assert d["is_super_user"] is False and d["deletion_requested_at"] is None and d["erase_on"] is None
    assert sorted((m["org_name"], m["role"], m["is_active"]) for m in d["memberships"]) == [
        ("Family", "editor", True), ("Just me", "owner", True)]
    assert d["erased_with_account"] == ["Just me"]


async def test_super_user_detail_says_so(client, test_db, platform):
    p = platform
    d = client.get(f"/admin/users/{p['su'].id}", headers=hdr(p["su"], p["home"])).json()
    assert d["is_super_user"] is True


async def test_users_filters_combine(client, test_db, platform):
    p = platform
    alice = await test_db.get(User, p["alice"].id)
    alice.deletion_requested_at, alice.is_active = datetime.utcnow(), False
    bob = await test_db.get(User, p["bob"].id)
    bob.is_active = False
    await test_db.commit()
    h = hdr(p["su"], p["home"])
    pending = client.get("/admin/users", params={"deletion_pending": "true"}, headers=h).json()
    assert [u["email"] for u in pending] == ["alice@example.com"]
    assert pending[0]["deletion_requested_at"] is not None and pending[0]["org_count"] == 2
    inactive = client.get("/admin/users", params={"is_active": "false"}, headers=h).json()
    assert [u["email"] for u in inactive] == ["bob@example.com"]


async def test_orgs_have_member_count_and_platform_flag(client, test_db, platform):
    p = platform
    rows = {o["name"]: o for o in client.get("/admin/orgs", headers=hdr(p["su"], p["home"])).json()}
    assert rows["Family"]["member_count"] == 2 and rows["Just me"]["member_count"] == 1
    assert rows["Platform"]["is_platform"] is True and rows["Family"]["is_platform"] is False


async def test_console_access_says_super_user(client, test_db, platform):
    p = platform
    assert client.get("/auth/console-access", headers=hdr(p["su"], p["home"])).json()["super_user"] is True
    owner = client.get("/auth/console-access", headers=hdr(p["bob"], p["family"])).json()
    assert owner["allowed"] is True and owner["super_user"] is False


async def test_org_owner_gets_403_on_admin_reads(client, test_db, platform):
    p = platform
    h = hdr(p["bob"], p["family"])
    for url in (f"/admin/users/{p['alice'].id}", "/admin/users", "/admin/orgs"):
        assert client.get(url, headers=h).status_code == 403, url


async def test_super_user_signed_in_elsewhere_still_sees_platform(client, test_db, platform):
    p = platform
    h = hdr(p["su"], p["su_own"])  # token for their personal org, not the platform org
    assert client.get(f"/admin/users/{p['alice'].id}", headers=h).status_code == 200
    assert client.get("/admin/orgs", headers=h).status_code == 200
    assert client.get("/auth/console-access", headers=h).json()["super_user"] is True
