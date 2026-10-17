"""R34: the last active owner of a tenant org cannot be removed (409)."""
import os
import sys
from uuid import uuid4

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models import AppTenant, Organization, UserOrganization
from services.token_service import TokenService
from services.user_service import LAST_OWNER_ERROR, UserService
from tests.test_auth import client, test_db  # noqa: F401  (fixtures)
from tests.test_tenant_provisioning import _new_user, _platform_app


@pytest.fixture
async def tenant(test_db):
    _, app = await _platform_app(test_db)
    org = Organization(id=uuid4(), name="Fam")
    test_db.add(org)
    await test_db.commit()
    owner = await _new_user(test_db, email="o@example.com")
    editor = await _new_user(test_db, email="e@example.com")
    test_db.add_all([
        AppTenant(app_id=app.id, org_id=org.id),
        UserOrganization(user_id=owner.id, org_id=org.id, role="owner"),
        UserOrganization(user_id=editor.id, org_id=org.id, role="editor"),
    ])
    await test_db.commit()
    return org, owner, editor


def _hdr(user, org):
    return {"Authorization": "Bearer " + TokenService.create_access_token(user.id, org.id, [])}


async def test_last_owner_cannot_leave_tenant_org(client, tenant):
    org, owner, _ = tenant
    r = client.delete(f"/orgs/{org.id}/members/{owner.id}", headers=_hdr(owner, org))
    assert r.status_code == 409, r.text


async def test_last_owner_cannot_be_deleted_from_tenant_org(test_db, tenant):
    org, owner, _ = tenant
    ok, err = await UserService.remove_user_from_org(test_db, owner.id, org.id, delete_user=True)
    assert (ok, err) == (False, LAST_OWNER_ERROR)


async def test_owner_may_leave_when_another_owner_remains(client, test_db, tenant):
    org, owner, editor = tenant
    from sqlalchemy import select
    m = (await test_db.execute(select(UserOrganization).where(
        UserOrganization.user_id == editor.id, UserOrganization.org_id == org.id))).scalar_one()
    m.role = "owner"
    await test_db.commit()
    r = client.delete(f"/orgs/{org.id}/members/{owner.id}", headers=_hdr(owner, org))
    assert r.status_code == 200, r.text


async def test_non_owner_removal_unaffected(client, tenant):
    org, owner, editor = tenant
    r = client.delete(f"/orgs/{org.id}/members/{editor.id}", headers=_hdr(owner, org))
    assert r.status_code == 200, r.text


async def test_last_owner_cannot_be_demoted_or_deactivated(client, test_db, tenant):
    from sqlalchemy import select
    org, owner, editor = tenant
    m = (await test_db.execute(select(UserOrganization).where(
        UserOrganization.user_id == editor.id, UserOrganization.org_id == org.id))).scalar_one()
    m.role = "admin"
    await test_db.commit()
    url = f"/orgs/{org.id}/members/{owner.id}"
    for body in ({"role": "admin"}, {"is_active": False}):
        r = client.patch(url, json=body, headers=_hdr(editor, org))
        assert r.status_code == 409, (body, r.text)
    # a second owner unblocks the demotion
    m.role = "owner"
    await test_db.commit()
    r = client.patch(url, json={"role": "admin"}, headers=_hdr(editor, org))
    assert r.status_code == 200, r.text
