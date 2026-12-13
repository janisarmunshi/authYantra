"""Removing a member locks them out of the org and keeps everything else; an admin can restore them."""
from sqlalchemy import select

from models import User, UserOrganization
from services.permission_service import PermissionService
from tests.test_auth import client, test_db  # noqa: F401  (fixtures)
from tests.test_last_owner import _hdr, tenant  # noqa: F401  (fixture)
from tests.test_tenant_provisioning import _platform_app


async def _membership(db, user, org):
    return (await db.execute(select(UserOrganization).where(
        UserOrganization.user_id == user.id, UserOrganization.org_id == org.id))).scalar_one_or_none()


async def test_remove_keeps_the_row_and_the_account(client, test_db, tenant):
    org, owner, editor = tenant
    r = client.delete(f"/orgs/{org.id}/members/{editor.id}", headers=_hdr(owner, org))
    assert r.status_code == 200, r.text
    m = await _membership(test_db, editor, org)
    await test_db.refresh(m)
    assert m is not None and m.is_active is False and m.role == "editor"
    assert (await test_db.execute(select(User).where(User.id == editor.id))).scalar_one_or_none() is not None


async def test_removed_member_gets_no_role_in_tokens(client, test_db, tenant):
    org, owner, editor = tenant
    _, app = await _platform_app(test_db)
    client.delete(f"/orgs/{org.id}/members/{editor.id}", headers=_hdr(owner, org))
    role, perms, _ = await PermissionService.resolve(test_db, app_id=app.id, user_id=editor.id, org_id=org.id)
    assert role is None and perms == []


async def test_removed_member_is_listed_and_can_be_restored(client, test_db, tenant):
    org, owner, editor = tenant
    h = _hdr(owner, org)
    client.delete(f"/orgs/{org.id}/members/{editor.id}", headers=h)
    listed = {m["email"]: m for m in client.get(f"/orgs/{org.id}/members", headers=h).json()}
    assert listed["e@example.com"]["is_active"] is False
    r = client.patch(f"/orgs/{org.id}/members/{editor.id}", json={"is_active": True}, headers=h)
    assert r.status_code == 200, r.text
    listed = {m["email"]: m for m in client.get(f"/orgs/{org.id}/members", headers=h).json()}
    assert listed["e@example.com"]["is_active"] is True and listed["e@example.com"]["role"] == "editor"


async def test_last_owner_still_cannot_be_removed(client, test_db, tenant):
    org, owner, _ = tenant
    assert client.delete(f"/orgs/{org.id}/members/{owner.id}", headers=_hdr(owner, org)).status_code == 409
    assert (await _membership(test_db, owner, org)).is_active is True


async def test_removed_default_org_moves_to_another_active_membership(client, test_db, tenant):
    org, owner, editor = tenant
    from uuid import uuid4
    from models import Organization
    other = Organization(id=uuid4(), name="Other")
    test_db.add(other)
    await test_db.commit()
    m = await _membership(test_db, editor, org)
    m.is_default = True
    test_db.add(UserOrganization(user_id=editor.id, org_id=other.id, role="viewer", is_active=True))
    await test_db.commit()
    client.delete(f"/orgs/{org.id}/members/{editor.id}", headers=_hdr(owner, org))
    await test_db.refresh(m)
    assert m.is_default is False
    nxt = await _membership(test_db, editor, other)
    await test_db.refresh(nxt)
    assert nxt.is_default is True
