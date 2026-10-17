import os
import sys
from uuid import uuid4

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models import AppTenant, Organization, UserOrganization
from services.token_service import TokenService
from tests.test_auth import client, test_db  # noqa: F401  (fixtures)
from tests.test_tenant_provisioning import _new_user, _platform_app

WW = "https://worthwise.marketmantra.tech"


@pytest.fixture
async def world(test_db):
    _, app = await _platform_app(test_db)
    user = await _new_user(test_db, email="owner@example.com")
    org = Organization(id=uuid4(), name="Tenant")
    test_db.add(org)
    await test_db.commit()
    test_db.add(UserOrganization(user_id=user.id, org_id=org.id, role="owner", is_default=True))
    await test_db.commit()
    hdrs = {"Authorization": "Bearer " + TokenService.create_access_token(user.id, org.id, [])}
    return app, org, hdrs


async def _link(db, app, org):
    db.add(AppTenant(app_id=app.id, org_id=org.id))
    await db.commit()


async def test_org_detail_lists_return_to_origins(client, test_db, world):
    app, org, hdrs = world
    app.redirect_uris = [f"{WW}/callback"]
    await _link(test_db, app, org)
    r = client.get(f"/orgs/{org.id}", headers=hdrs)
    assert r.status_code == 200, r.text
    assert r.json()["return_to_origins"] == [WW]


async def test_org_detail_unlinked_has_no_origins(client, world):
    _, org, hdrs = world
    r = client.get(f"/orgs/{org.id}", headers=hdrs)
    assert r.status_code == 200, r.text
    assert r.json()["return_to_origins"] == []


async def test_org_detail_excludes_inactive_app(client, test_db, world):
    app, org, hdrs = world
    app.is_active = False
    await _link(test_db, app, org)
    r = client.get(f"/orgs/{org.id}", headers=hdrs)
    assert r.json()["return_to_origins"] == []


async def test_org_detail_dedupes_and_skips_malformed(client, test_db, world):
    app, org, hdrs = world
    app.redirect_uris = [f"{WW}/callback", f"{WW}/other", "not a url", "myapp://cb", 5]
    await _link(test_db, app, org)
    r = client.get(f"/orgs/{org.id}", headers=hdrs)
    assert r.json()["return_to_origins"] == [WW]
