"""The console is for owners, admins and platform super users only."""
from uuid import uuid4

from config import get_settings
from models import Organization
from tests.test_app_role_catalog import _hdr, _make_super_user, _user
from tests.test_auth import client, test_db  # noqa: F401  (fixtures)


async def _org(db, name="Org"):
    org = Organization(id=uuid4(), name=name)
    db.add(org)
    await db.commit()
    return org


async def test_editor_has_no_console_access(client, test_db):
    org = await _org(test_db)
    ed = await _user(test_db, org, "ed@example.com", "editor")
    r = client.get("/auth/console-access", headers=_hdr(ed, org))
    assert r.status_code == 200 and r.json()["allowed"] is False


async def test_admin_and_owner_have_console_access(client, test_db):
    org = await _org(test_db)
    for role in ("admin", "owner"):
        u = await _user(test_db, org, f"{role}@example.com", role)
        assert client.get("/auth/console-access", headers=_hdr(u, org)).json()["allowed"] is True


async def test_role_in_the_signed_in_org_decides(client, test_db):
    """Owning a personal org elsewhere does not open the console while signed in as an editor."""
    a, b = await _org(test_db, "A"), await _org(test_db, "B")
    u = await _user(test_db, a, "x@example.com", "editor")
    from models import UserOrganization
    test_db.add(UserOrganization(user_id=u.id, org_id=b.id, role="owner", is_active=True))
    await test_db.commit()
    body = client.get("/auth/console-access", headers=_hdr(u, a)).json()
    assert body["allowed"] is False and body["admin_orgs"] == [{"id": str(b.id), "name": "B"}]
    assert client.get("/auth/console-access", headers=_hdr(u, b)).json()["allowed"] is True


async def test_removed_admin_has_no_console_access(client, test_db):
    org = await _org(test_db)
    u = await _user(test_db, org, "gone@example.com", "admin", active=False)
    assert client.get("/auth/console-access", headers=_hdr(u, org)).json()["allowed"] is False


async def test_super_user_has_console_access(client, test_db, monkeypatch):
    home = await _org(test_db, "Home")
    monkeypatch.setattr(get_settings(), "PLATFORM_ORG_ID", str(home.id))
    su = await _make_super_user(test_db, home, "su@example.com")
    assert client.get("/auth/console-access", headers=_hdr(su, home)).json()["allowed"] is True


async def test_console_access_needs_a_token(client, test_db):
    assert client.get("/auth/console-access", headers={"Authorization": "Bearer nope"}).status_code == 401
