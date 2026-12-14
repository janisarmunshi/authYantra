"""prompt=login: an app can require a fresh sign-in; the token then says when it happened (auth_time)."""
import time
from urllib.parse import parse_qs, urlparse

from jose import jwt

import routes.oauth as oauth_routes
from tests.test_app_role_catalog import REDIRECT, _hdr, _user, _world
from tests.test_auth import client, test_db  # noqa: F401  (fixtures)


def _authorize(client, app, headers, **extra):
    params = {"client_id": app.client_id, "redirect_uri": REDIRECT, "response_type": "code", "state": "s", **extra}
    return client.get("/oauth/authorize", params=params, headers=headers, follow_redirects=False)


def _exchange(client, app, redirect_url):
    code = parse_qs(urlparse(redirect_url).query)["code"][0]
    r = client.post("/oauth/token", data={"grant_type": "authorization_code", "code": code,
                                           "redirect_uri": REDIRECT, "client_id": app.client_id})
    assert r.status_code == 200, r.text
    return jwt.get_unverified_claims(r.json()["access_token"])


async def test_fresh_session_gets_auth_time(client, test_db):
    org, app = await _world(test_db)
    u = await _user(test_db, org, "f@example.com", "owner")
    r = _authorize(client, app, _hdr(u, org), prompt="login")
    assert r.status_code == 200, r.text
    claims = _exchange(client, app, r.json()["redirect_url"])
    assert abs(claims["auth_time"] - time.time()) < 30


async def test_stale_session_must_sign_in_again(client, test_db, monkeypatch):
    org, app = await _world(test_db)
    u = await _user(test_db, org, "s@example.com", "owner")
    h = _hdr(u, org)
    monkeypatch.setattr(oauth_routes.time, "time", lambda: time.time_ns() / 1e9 + 600)
    r = _authorize(client, app, h, prompt="login")
    assert r.status_code == 401 and r.json()["detail"] == "login_required"


async def test_normal_sign_in_has_no_auth_time(client, test_db):
    org, app = await _world(test_db)
    u = await _user(test_db, org, "n@example.com", "owner")
    r = _authorize(client, app, _hdr(u, org))
    assert "auth_time" not in _exchange(client, app, r.json()["redirect_url"])


async def test_prompt_is_passed_to_the_sign_in_page(client, test_db):
    _, app = await _world(test_db)
    r = _authorize(client, app, {}, prompt="login")
    assert r.status_code == 302 and "prompt=login" in r.headers["location"]
