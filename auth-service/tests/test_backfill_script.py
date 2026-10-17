import os
import sys
from uuid import UUID, uuid4

from sqlalchemy import select

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models import AppTenant, Organization, UserOrganization
from scripts.backfill_worthwise_tenants import backfill
from services.tenant_service import TenantService
from tests.test_auth import client, test_db  # noqa: F401  (fixtures)
from tests.test_tenant_provisioning import (  # noqa: F401  (fixtures)
    _count, _new_user, _platform_app, app_auto, new_user,
)


def _entry(email, name="Home", hid=None):
    return {"owner_email": email, "household_id": hid or str(uuid4()), "household_name": name}


async def _org(db, org_id):
    return await db.get(Organization, UUID(str(org_id)))


async def test_one_household_creates_ww_org_with_link_and_membership(test_db, app_auto, new_user):
    e = _entry(new_user.email, "Rao Family")
    errors = []
    result = await backfill(test_db, app=app_auto, entries=[e], errors=errors)
    await test_db.commit()

    assert errors == [] and list(result) == [e["household_id"]]
    org = await _org(test_db, result[e["household_id"]])
    assert org.slug == f"ww-{new_user.id}" and org.name == "Rao Family"
    link = (await test_db.execute(select(AppTenant).where(AppTenant.org_id == org.id))).scalar_one()
    assert link.app_id == app_auto.id and link.provisioned_for_user_id == new_user.id
    m = (await test_db.execute(select(UserOrganization).where(
        UserOrganization.org_id == org.id, UserOrganization.user_id == new_user.id))).scalar_one()
    assert m.role == "owner" and m.is_active


async def test_two_households_get_numbered_slugs_and_names(test_db, app_auto, new_user):
    e1, e2, e3 = (_entry(new_user.email, n) for n in ("First", "Second", "Third"))
    result = await backfill(test_db, app=app_auto, entries=[e1, e2, e3])
    await test_db.commit()

    orgs = [await _org(test_db, result[e["household_id"]]) for e in (e1, e2, e3)]
    assert [o.slug for o in orgs] == [f"ww-{new_user.id}", f"ww-{new_user.id}-2", f"ww-{new_user.id}-3"]
    assert [o.name for o in orgs] == ["First", "Second", "Third"]
    links = {l.org_id: l for l in (await test_db.execute(select(AppTenant))).scalars()}
    assert links[orgs[0].id].provisioned_for_user_id == new_user.id
    assert links[orgs[1].id].provisioned_for_user_id is None
    assert links[orgs[2].id].provisioned_for_user_id is None
    for o in orgs:
        m = (await test_db.execute(select(UserOrganization).where(
            UserOrganization.org_id == o.id, UserOrganization.user_id == new_user.id))).scalar_one()
        assert m.role == "owner"


async def test_second_run_is_a_noop(test_db, app_auto, new_user):
    entries = [_entry(new_user.email, "A"), _entry(new_user.email, "B")]
    first = await backfill(test_db, app=app_auto, entries=entries)
    await test_db.commit()
    before = (await _count(test_db, Organization), await _count(test_db, AppTenant),
              await _count(test_db, UserOrganization))
    second = await backfill(test_db, app=app_auto, entries=entries)
    await test_db.commit()
    assert first == second
    assert (await _count(test_db, Organization), await _count(test_db, AppTenant),
            await _count(test_db, UserOrganization)) == before


async def test_unknown_email_is_reported_and_others_succeed(test_db, app_auto, new_user):
    bad, good = _entry("nobody@example.com"), _entry(new_user.email)
    errors = []
    result = await backfill(test_db, app=app_auto, entries=[bad, good], errors=errors)
    await test_db.commit()
    assert list(result) == [good["household_id"]]
    assert len(errors) == 1 and "nobody@example.com" in errors[0]


async def test_existing_auto_provisioned_org_is_reused_for_first_household(test_db, app_auto, new_user):
    existing = await TenantService.ensure_tenant_org(test_db, app=app_auto, user=new_user)
    await test_db.commit()
    e1, e2 = _entry(new_user.email, "First"), _entry(new_user.email, "Second")
    result = await backfill(test_db, app=app_auto, entries=[e1, e2])
    await test_db.commit()
    assert result[e1["household_id"]] == str(existing)
    assert (await _org(test_db, existing)).name == "new.user"  # not renamed
    assert (await _org(test_db, result[e2["household_id"]])).slug == f"ww-{new_user.id}-2"
    assert await _count(test_db, AppTenant) == 2
