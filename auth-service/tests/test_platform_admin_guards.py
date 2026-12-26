"""Org admins manage memberships in their own organization; whole accounts belong to the platform super user."""
from uuid import uuid4

from sqlalchemy import select

from config import get_settings
from models import Organization, User, UserOrganization
from tests.test_app_role_catalog import _hdr, _make_super_user, _user, _world
from tests.test_auth import client, test_db  # noqa: F401  (fixtures)


async def _membership_ids(db, user_id, org_id):
    return (await db.execute(select(UserOrganization).where(
        UserOrganization.user_id == user_id, UserOrganization.org_id == org_id))).scalar_one_or_none()


async def _org(db, name):
    org = Organization(id=uuid4(), name=name)
    db.add(org)
    await db.commit()
    return org


async def test_org_admin_delete_removes_membership_only(client, test_db):
    org, _ = await _world(test_db)
    owner = await _user(test_db, org, "o@example.com", "owner")
    member = await _user(test_db, org, "m@example.com", "editor")
    other = await _org(test_db, "Elsewhere")
    org_id, other_id = org.id, other.id
    test_db.add(UserOrganization(user_id=member.id, org_id=other.id, role="owner"))
    await test_db.commit()
    member_id = member.id
    r = client.delete(f"/users/{org.id}/{member_id}", headers=_hdr(owner, org))
    assert r.status_code == 200, r.text
    test_db.expire_all()
    assert (await test_db.get(User, member_id)) is not None
    assert await _membership_ids(test_db, member_id, other_id) is not None
    assert await _membership_ids(test_db, member_id, org_id) is None


async def test_org_admin_cannot_block_or_unblock(client, test_db):
    org, _ = await _world(test_db)
    owner = await _user(test_db, org, "o2@example.com", "owner")
    member = await _user(test_db, org, "m2@example.com", "editor")
    member_id = member.id
    r = client.post(f"/orgs/{org.id}/users/{member.id}/block", json={"reason": "x"}, headers=_hdr(owner, org))
    assert r.status_code == 403, r.text
    r = client.post(f"/orgs/{org.id}/users/{member.id}/unblock", headers=_hdr(owner, org))
    assert r.status_code == 403, r.text
    test_db.expire_all()
    assert (await test_db.get(User, member_id)).is_blocked is False


async def test_super_user_can_still_block_via_org_route(client, test_db, monkeypatch):
    org, _ = await _world(test_db)
    member = await _user(test_db, org, "m3@example.com", "editor")
    member_id = member.id
    home = await _org(test_db, "Platform")
    monkeypatch.setattr(get_settings(), "PLATFORM_ORG_ID", str(home.id))
    su = await _make_super_user(test_db, home, "su@example.com")
    r = client.post(f"/orgs/{org.id}/users/{member.id}/block", json={"reason": "abuse"}, headers=_hdr(su, home))
    assert r.status_code == 200, r.text
    test_db.expire_all()
    assert (await test_db.get(User, member_id)).is_blocked is True
