"""WorthWise organizations accept the roles in their catalog: built-in ones and their own custom roles."""
from tests.test_app_role_catalog import _hdr, _tenant, _user, _world
from tests.test_auth import client, test_db  # noqa: F401  (fixtures)


async def test_member_auditor_and_custom_roles_can_be_assigned(client, test_db):
    _, app = await _world(test_db)
    a = await _tenant(test_db, app, "A")
    admin = await _user(test_db, a, "adm@example.com", "admin")
    ed = await _user(test_db, a, "ed@example.com", "editor")
    h = _hdr(admin, a)
    for role in ("member", "auditor"):
        r = client.patch(f"/orgs/{a.id}/members/{ed.id}", json={"role": role}, headers=h)
        assert r.status_code == 200, r.text
    assert client.patch(f"/orgs/{a.id}/members/{ed.id}", json={"role": "accountant"}, headers=h).status_code == 400
    client.put(f"/orgs/{a.id}/apps/{app.id}/role-permissions/accountant", json={"permissions": ["report.view"]}, headers=h)
    assert client.patch(f"/orgs/{a.id}/members/{ed.id}", json={"role": "accountant"}, headers=h).status_code == 200


async def test_another_orgs_custom_role_is_not_assignable(client, test_db):
    _, app = await _world(test_db)
    a = await _tenant(test_db, app, "A")
    b = await _tenant(test_db, app, "B")
    admin_a = await _user(test_db, a, "aa@example.com", "admin")
    admin_b = await _user(test_db, b, "ab@example.com", "admin")
    ed_b = await _user(test_db, b, "eb@example.com", "editor")
    client.put(f"/orgs/{a.id}/apps/{app.id}/role-permissions/accountant", json={"permissions": []}, headers=_hdr(admin_a, a))
    r = client.patch(f"/orgs/{b.id}/members/{ed_b.id}", json={"role": "accountant"}, headers=_hdr(admin_b, b))
    assert r.status_code == 400


async def test_role_catalogs_for_the_org(client, test_db):
    _, app = await _world(test_db)
    a = await _tenant(test_db, app, "A")
    admin = await _user(test_db, a, "adm2@example.com", "admin")
    h = _hdr(admin, a)
    client.put(f"/orgs/{a.id}/apps/{app.id}/role-permissions/accountant", json={"permissions": ["report.view"]}, headers=h)
    body = client.get(f"/orgs/{a.id}/role-catalogs", headers=h).json()
    assert len(body) == 1 and body[0]["app_id"] == str(app.id)
    roles = {r["role"]: r for r in body[0]["roles"]}
    assert {"owner", "admin", "editor", "member", "viewer", "auditor", "accountant"} <= set(roles)
    assert roles["accountant"]["builtin"] is False


async def test_role_catalogs_needs_an_admin(client, test_db):
    _, app = await _world(test_db)
    a = await _tenant(test_db, app, "A")
    ed = await _user(test_db, a, "e3@example.com", "editor")
    assert client.get(f"/orgs/{a.id}/role-catalogs", headers=_hdr(ed, a)).status_code == 403
