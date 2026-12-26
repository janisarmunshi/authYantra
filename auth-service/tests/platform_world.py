"""Shared setup for the Platform admin tests: a platform super user, an org owner, and a person in two orgs."""
from datetime import datetime
from uuid import uuid4

import pytest

from config import get_settings
from models import Organization, UserOrganization
from services.token_service import TokenService
from tests.test_app_role_catalog import _make_super_user, _user


def hdr(user, org):
    return {"Authorization": "Bearer " + TokenService.create_access_token(user.id, org.id, [])}


async def org(db, name):
    o = Organization(id=uuid4(), name=name)
    db.add(o)
    await db.commit()
    return o


@pytest.fixture
async def platform(test_db, monkeypatch):
    """home = platform org; su = super user (also owns a personal org); alice owns "Just me" alone and edits
    "Family", which bob owns."""
    home = await org(test_db, "Platform")
    monkeypatch.setattr(get_settings(), "PLATFORM_ORG_ID", str(home.id))
    su = await _make_super_user(test_db, home, "su@example.com")
    su_own = await org(test_db, "Su personal")
    mine = await org(test_db, "Just me")
    family = await org(test_db, "Family")
    alice = await _user(test_db, mine, "alice@example.com", "owner")
    bob = await _user(test_db, family, "bob@example.com", "owner")
    test_db.add_all([
        UserOrganization(user_id=su.id, org_id=su_own.id, role="owner"),
        UserOrganization(user_id=alice.id, org_id=family.id, role="editor"),
    ])
    await test_db.commit()
    return {"home": home, "su": su, "su_own": su_own, "mine": mine, "family": family, "alice": alice, "bob": bob,
            "now": datetime.utcnow()}
