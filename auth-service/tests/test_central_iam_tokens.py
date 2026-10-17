import os
import sys
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from jose import jwt

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import get_settings
from models import AppTenant, OAuth2AuthCode, Organization, RefreshToken, RegisteredApp, UserOrganization
from routes.oauth import _hash_code
from services.token_service import TokenService
from tests.test_auth import client, test_db  # noqa: F401  (fixtures)

settings = get_settings()
REDIRECT = "https://app.example.com/cb"


def test_access_token_carries_profile_claims():
    uid, oid = uuid4(), uuid4()
    tok = TokenService.create_access_token(
        uid, oid, [], email="a@b.c", aud="client_x",
        name="Ann", picture="https://p/x.png", email_verified=True,
    )
    p = TokenService.verify_access_token(tok)
    assert p["name"] == "Ann" and p["picture"] == "https://p/x.png" and p["email_verified"] is True


def test_optional_claims_omitted_by_default():
    tok = TokenService.create_access_token(uuid4(), uuid4(), [], email="a@b.c")
    p = TokenService.verify_access_token(tok)
    for k in ("name", "picture", "email_verified", "org_role", "permissions", "product_admin"):
        assert k not in p


def test_iam_claims_included_when_given():
    tok = TokenService.create_access_token(
        uuid4(), uuid4(), [], org_role="admin", permissions=["a:b"], product_admin=True,
    )
    p = TokenService.verify_access_token(tok)
    assert p["org_role"] == "admin" and p["permissions"] == ["a:b"] and p["product_admin"] is True


async def _seed(db, lifetime=900):
    org = Organization(id=uuid4(), name="Org")
    db.add(org)
    await db.commit()
    from services.user_service import UserService
    user, err = await UserService.register_user(
        db=db, organization_id=org.id, email="u@example.com",
        password="securepassword123", username="u",
    )
    assert err is None
    user.display_name = "Ann"
    user.avatar_url = "https://p/x.png"
    user.email_verified = True
    apps = []
    for i in range(2):
        a = RegisteredApp(
            id=uuid4(), organization_id=org.id, app_name=f"app{i}", client_id=f"client_{i}_{uuid4().hex[:6]}",
            api_key=uuid4().hex, redirect_uris=[REDIRECT], allowed_scopes=["openid"],
            allowed_grant_types=["authorization_code", "refresh_token"],
            is_confidential=False, access_token_lifetime=lifetime,
        )
        db.add(a)
        apps.append(a)
    await db.commit()
    db.add_all([AppTenant(app_id=a.id, org_id=org.id) for a in apps])  # org is a tenant of both
    await db.commit()
    return org, user, apps


async def _auth_code_exchange(client, db, org, user, app):
    raw = uuid4().hex
    db.add(OAuth2AuthCode(
        app_id=app.id, user_id=user.id, org_id=org.id, code_hash=_hash_code(raw),
        redirect_uri=REDIRECT, scopes=["openid"], expires_at=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=5),
    ))
    await db.commit()
    return client.post("/oauth/token", data={
        "grant_type": "authorization_code", "code": raw, "redirect_uri": REDIRECT,
        "client_id": app.client_id,
    })


async def test_refresh_grant_rejects_other_clients_token(client, test_db):
    org, user, (app_a, app_b) = await _seed(test_db)
    r = await _auth_code_exchange(client, test_db, org, user, app_a)
    assert r.status_code == 200, r.text
    rt_a = r.json()["refresh_token"]

    r = client.post("/oauth/token", data={
        "grant_type": "refresh_token", "refresh_token": rt_a, "client_id": app_b.client_id,
    })
    assert r.status_code == 400 and "client" in r.json()["detail"].lower()

    # Same client still works and the new token carries profile claims
    r = client.post("/oauth/token", data={
        "grant_type": "refresh_token", "refresh_token": rt_a, "client_id": app_a.client_id,
    })
    assert r.status_code == 200, r.text
    p = jwt.get_unverified_claims(r.json()["access_token"])
    assert p["name"] == "Ann" and p["email_verified"] is True


async def test_expires_in_matches_jwt_exp(client, test_db):
    org, user, (app_a, _) = await _seed(test_db, lifetime=1234)
    r = await _auth_code_exchange(client, test_db, org, user, app_a)
    assert r.status_code == 200, r.text
    body = r.json()
    p = jwt.get_unverified_claims(body["access_token"])
    assert body["expires_in"] == 1234 == p["exp"] - p["iat"]
    assert p["name"] == "Ann" and p["picture"] == "https://p/x.png"

    r2 = client.post("/oauth/token", data={
        "grant_type": "refresh_token", "refresh_token": body["refresh_token"], "client_id": app_a.client_id,
    })
    assert r2.status_code == 200, r2.text
    b2 = r2.json()
    p2 = jwt.get_unverified_claims(b2["access_token"])
    assert b2["expires_in"] == 1234 == p2["exp"] - p2["iat"]


async def test_refresh_token_row_bound_to_app(client, test_db):
    from sqlalchemy import select
    org, user, (app_a, _) = await _seed(test_db)
    r = await _auth_code_exchange(client, test_db, org, user, app_a)
    assert r.status_code == 200
    rows = (await test_db.execute(select(RefreshToken))).scalars().all()
    assert [x.app_id for x in rows] == [app_a.id]


def test_discovery_issuer_is_fixed_setting(client):
    assert client.get("/.well-known/openid-configuration").json()["issuer"] == settings.ISSUER


async def test_first_party_refresh_rejects_app_bound_token(client, test_db):
    org, user, (app_a, app_b) = await _seed(test_db)
    r = await _auth_code_exchange(client, test_db, org, user, app_a)
    assert r.status_code == 200, r.text
    rt_a = r.json()["refresh_token"]

    r = client.post("/auth/token/refresh", json={"refresh_token": rt_a})
    assert r.status_code == 400 and "/oauth/token" in r.json()["detail"]

    r = client.post("/oauth/token", data={
        "grant_type": "refresh_token", "refresh_token": rt_a, "client_id": app_b.client_id,
    })
    assert r.status_code == 400 and "client" in r.json()["detail"].lower()


async def test_unbound_refresh_token_is_rejected_by_oauth_grant(client, test_db):
    """R33: a NULL-app (first-party) refresh token is invalid_grant at /oauth/token."""
    org, user, (app_a, _) = await _seed(test_db)
    raw = TokenService.create_refresh_token(user.id, org.id)
    test_db.add(RefreshToken(
        user_id=user.id, token_hash=TokenService.hash_token(raw), app_id=None,
        expires_at=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=1),
    ))
    await test_db.commit()

    r = client.post("/oauth/token", data={
        "grant_type": "refresh_token", "refresh_token": raw, "client_id": app_a.client_id,
    })
    assert r.status_code == 400, r.text
    assert "invalid_grant" in r.json()["detail"]
    assert "access_token" not in r.json()


async def test_app_refresh_token_carrying_platform_org_is_reresolved_to_tenant(client, test_db):
    """R33: an app-bound refresh token whose org is not a linked tenant is re-resolved."""
    from tests.test_tenant_provisioning import _new_user, _platform_app
    platform, app = await _platform_app(test_db)
    user = await _new_user(test_db, email="legacy@example.com")
    test_db.add(UserOrganization(user_id=user.id, org_id=platform.id, role="member"))
    await test_db.commit()
    raw = TokenService.create_refresh_token(user.id, platform.id, aud=app.client_id)
    test_db.add(RefreshToken(
        user_id=user.id, token_hash=TokenService.hash_token(raw), app_id=app.id,
        expires_at=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=1),
    ))
    await test_db.commit()

    r = client.post("/oauth/token", data={
        "grant_type": "refresh_token", "refresh_token": raw, "client_id": app.client_id,
    })
    assert r.status_code == 200, r.text
    p = jwt.get_unverified_claims(r.json()["access_token"])
    assert p["org_id"] != str(platform.id)
    org = await test_db.get(Organization, UUID(p["org_id"]))
    assert org.slug == f"ww-{user.id}"
    assert p["org_role"] == "owner"
    # the rotated refresh token carries the tenant org too
    p2 = jwt.get_unverified_claims(r.json()["refresh_token"])
    assert p2["org_id"] == p["org_id"]
