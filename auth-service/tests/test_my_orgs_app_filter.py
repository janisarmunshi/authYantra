"""GET /auth/my-orgs?client_id=... lists only the caller's orgs that are tenants of that app."""
import os
import sys
from uuid import uuid4

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models import AppTenant, Organization, UserOrganization
from services.token_service import TokenService
from tests.test_auth import client, test_db  # noqa: F401  (fixtures)
from tests.test_tenant_provisioning import _new_user, _platform_app


@pytest.fixture
async def world(test_db):
    _, app = await _platform_app(test_db)
    user = await _new_user(test_db, email="orgs@example.com")
    linked = Organization(id=uuid4(), name="Linked")
    other = Organization(id=uuid4(), name="Other")
    inactive_org = Organization(id=uuid4(), name="Closed", is_active=False)
    test_db.add_all([linked, other, inactive_org])
    await test_db.commit()
    test_db.add_all([
        UserOrganization(user_id=user.id, org_id=linked.id, role="owner", is_default=True),
        UserOrganization(user_id=user.id, org_id=other.id, role="admin"),
        UserOrganization(user_id=user.id, org_id=inactive_org.id, role="owner"),
        AppTenant(app_id=app.id, org_id=linked.id),
        AppTenant(app_id=app.id, org_id=inactive_org.id),
    ])
    await test_db.commit()
    hdrs = {"Authorization": "Bearer " + TokenService.create_access_token(user.id, linked.id, [])}
    return app, hdrs, linked, other


async def test_without_client_id_lists_all_memberships(client, world):
    _, hdrs, linked, other = world
    r = client.get("/auth/my-orgs", headers=hdrs)
    assert r.status_code == 200, r.text
    ids = {o["id"] for o in r.json()}
    assert {str(linked.id), str(other.id)} <= ids


async def test_client_id_lists_only_active_app_tenants(client, world):
    app, hdrs, linked, _ = world
    r = client.get("/auth/my-orgs", params={"client_id": app.client_id}, headers=hdrs)
    assert r.status_code == 200, r.text
    assert [o["id"] for o in r.json()] == [str(linked.id)]


async def test_unknown_client_id_is_404(client, world):
    _, hdrs, _, _ = world
    r = client.get("/auth/my-orgs", params={"client_id": "client_nope"}, headers=hdrs)
    assert r.status_code == 404, r.text
