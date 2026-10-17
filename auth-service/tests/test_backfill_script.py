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
    ids = sorted(str(uuid4()) for _ in range(3))
    e1, e2, e3 = (_entry(new_user.email, n, h) for n, h in zip(("First", "Second", "Third"), ids))
    result = await backfill(test_db, app=app_auto, entries=[e1, e2, e3])
    await test_db.commit()

    orgs = [await _org(test_db, result[e["household_id"]]) for e in (e1, e2, e3)]
    assert [o.slug for o in orgs] == [f"ww-{new_user.id}", f"ww-{new_user.id}-{e2['household_id']}", f"ww-{new_user.id}-{e3['household_id']}"]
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
    ids = sorted(str(uuid4()) for _ in range(2))
    e1, e2 = _entry(new_user.email, "First", ids[0]), _entry(new_user.email, "Second", ids[1])
    result = await backfill(test_db, app=app_auto, entries=[e1, e2])
    await test_db.commit()
    assert result[e1["household_id"]] == str(existing)
    assert (await _org(test_db, existing)).name == "new.user"  # not renamed
    assert (await _org(test_db, result[e2["household_id"]])).slug == f"ww-{new_user.id}-{e2['household_id']}"
    assert await _count(test_db, AppTenant) == 2


async def test_reordered_rerun_returns_identical_map(test_db, app_auto, new_user):
    a, b = (_entry(new_user.email, n) for n in ("A", "B"))
    first = await backfill(test_db, app=app_auto, entries=[a, b])
    await test_db.commit()
    before = (await _count(test_db, Organization), await _count(test_db, AppTenant),
              await _count(test_db, UserOrganization))
    second = await backfill(test_db, app=app_auto, entries=[b, a])
    await test_db.commit()
    assert first == second
    assert (await _count(test_db, Organization), await _count(test_db, AppTenant),
            await _count(test_db, UserOrganization)) == before
    primary = min(a["household_id"], b["household_id"])
    assert (await _org(test_db, first[primary])).slug == f"ww-{new_user.id}"


async def test_unknown_primary_owner_does_not_block_others(test_db, app_auto, new_user):
    bad = _entry("nobody@example.com", hid="00000000-0000-0000-0000-000000000000")
    good = _entry(new_user.email)
    errors = []
    result = await backfill(test_db, app=app_auto, entries=[bad, good], errors=errors)
    assert list(result) == [good["household_id"]] and len(errors) == 1


async def test_failed_primary_does_not_hand_its_slot_to_secondary(test_db, app_auto, new_user, monkeypatch):
    import scripts.backfill_worthwise_tenants as mod
    ids = sorted(str(uuid4()) for _ in range(2))
    p, s = _entry(new_user.email, "P", ids[0]), _entry(new_user.email, "S", ids[1])
    real = mod._org_for_entry

    async def flaky(db, **kw):
        if kw["primary"]:
            raise RuntimeError("boom")
        return await real(db, **kw)

    monkeypatch.setattr(mod, "_org_for_entry", flaky)
    errors = []
    result = await backfill(test_db, app=app_auto, entries=[s, p], errors=errors)
    await test_db.commit()
    assert list(result) == [s["household_id"]] and len(errors) == 1
    assert (await _org(test_db, result[s["household_id"]])).slug == f"ww-{new_user.id}-{ids[1]}"
    assert await mod._org_by_slug(test_db, f"ww-{new_user.id}") is None


async def test_existing_primary_org_gets_owner_membership_ensured(test_db, app_auto, new_user):
    org = Organization(id=uuid4(), name="Pre", slug=f"ww-{new_user.id}")
    test_db.add(org)
    await test_db.commit()
    e = _entry(new_user.email)
    result = await backfill(test_db, app=app_auto, entries=[e])
    await test_db.commit()
    assert result[e["household_id"]] == str(org.id)
    m = (await test_db.execute(select(UserOrganization).where(
        UserOrganization.org_id == org.id, UserOrganization.user_id == new_user.id))).scalar_one()
    assert m.role == "owner"


def test_validate_entries_rejects_bad_shapes():
    import pytest
    from scripts.backfill_worthwise_tenants import validate_entries
    for bad in ({"a": 1}, ["x"], "s", None):
        with pytest.raises(ValueError):
            validate_entries(bad)
    assert validate_entries([]) == []


async def test_primary_listed_after_secondary_still_gets_primary_slug(test_db, app_auto, new_user):
    lo, hi = sorted(str(uuid4()) for _ in range(2))
    secondary, primary = _entry(new_user.email, "S", hi), _entry(new_user.email, "P", lo)
    result = await backfill(test_db, app=app_auto, entries=[secondary, primary])
    await test_db.commit()
    assert (await _org(test_db, result[lo])).slug == f"ww-{new_user.id}"
    assert (await _org(test_db, result[hi])).slug == f"ww-{new_user.id}-{hi}"
