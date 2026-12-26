"""The access page names the app ("CountPanda is requesting access") instead of showing its client id."""
from tests.test_app_role_catalog import REDIRECT, _world
from tests.test_auth import client, test_db  # noqa: F401  (fixtures)


async def test_access_page_gets_the_app_name(client, test_db):
    _, app = await _world(test_db)
    r = client.get("/oauth/client-info", params={"client_id": app.client_id, "redirect_uri": REDIRECT})
    assert r.status_code == 200, r.text
    assert r.json() == {"app_name": app.app_name}


async def test_name_only_for_a_registered_return_address(client, test_db):
    # the same check sign-in makes, so the lookup cannot be used to list app names
    _, app = await _world(test_db)
    r = client.get("/oauth/client-info", params={"client_id": app.client_id, "redirect_uri": "https://evil.test/cb"})
    assert r.status_code == 404


async def test_unknown_app_is_not_found(client, test_db):
    r = client.get("/oauth/client-info", params={"client_id": "nope", "redirect_uri": REDIRECT})
    assert r.status_code == 404
