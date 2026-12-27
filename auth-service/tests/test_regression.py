"""Current-contract regression tests for core authYantra workflows."""

import os
import sys
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import get_db_session
from main import app
from models import Base
from services.rate_limiter import limiter


@pytest.fixture
async def test_db():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        echo=False,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as session:
        yield session

    await engine.dispose()


@pytest.fixture
async def client(test_db):
    async def override_get_db():
        yield test_db

    app.dependency_overrides[get_db_session] = override_get_db
    limiter.enabled = False
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def register_and_login(client: AsyncClient, email: str):
    password = "TestPassword123!"
    await client.post(
        "/auth/register",
        json={
            "email": email,
            "username": f"u{uuid4().hex[:12]}",
            "password": password,
        },
    )
    response = await client.post(
        "/auth/login",
        json={"email": email, "password": password},
    )
    assert response.status_code == 200, response.text
    return response.json(), password


async def create_org(client: AsyncClient, name: str):
    login, _password = await register_and_login(client, f"{uuid4().hex}@example.com")
    response = await client.post(
        "/orgs",
        json={"name": name, "entra_id_tenant_id": str(uuid4())},
        headers={"Authorization": f"Bearer {login['access_token']}"},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    return data["id"], data["access_token"], data


@pytest.mark.asyncio
async def test_root_and_health(client):
    root = await client.get("/")
    assert root.status_code == 200
    assert root.headers["content-type"].startswith(("application/json", "text/html"))

    health = await client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "healthy"


@pytest.mark.asyncio
async def test_register_login_and_current_user(client):
    email = f"{uuid4().hex}@example.com"
    login, _password = await register_and_login(client, email)

    response = await client.get(
        "/auth/me",
        headers={"Authorization": f"Bearer {login['access_token']}"},
    )
    assert response.status_code == 200
    assert response.json()["email"] == email


@pytest.mark.asyncio
async def test_create_organization_creates_default_roles(client):
    org_id, token, org = await create_org(client, "Test Organization")
    assert org["name"] == "Test Organization"

    response = await client.get(
        f"/roles/{org_id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200, response.text
    role_names = {role["name"] for role in response.json()}
    assert {"admin", "user"}.issubset(role_names)


@pytest.mark.asyncio
async def test_password_change_and_token_refresh(client):
    email = f"{uuid4().hex}@example.com"
    login, old_password = await register_and_login(client, email)

    change = await client.post(
        "/auth/change-password",
        json={"old_password": old_password, "new_password": "NewPassword123!"},
        headers={"Authorization": f"Bearer {login['access_token']}"},
    )
    assert change.status_code == 200, change.text

    bad_login = await client.post(
        "/auth/login",
        json={"email": email, "password": old_password},
    )
    assert bad_login.status_code == 401

    # a password change ends every session (security audit 2026-12-27): the old refresh token is refused
    refresh = await client.post(
        "/auth/token/refresh",
        json={"refresh_token": login["refresh_token"]},
    )
    assert refresh.status_code == 401, refresh.text


@pytest.mark.asyncio
async def test_token_verify(client):
    login, _password = await register_and_login(client, f"{uuid4().hex}@example.com")

    valid = await client.post("/auth/token/verify", json={"token": login["access_token"]})
    assert valid.status_code == 200
    assert valid.json()["valid"] is True

    invalid = await client.post("/auth/token/verify", json={"token": "invalid.token"})
    assert invalid.status_code == 200
    assert invalid.json()["valid"] is False


@pytest.mark.asyncio
async def test_endpoint_registration_and_listing(client):
    org_id, token, _org = await create_org(client, "Endpoint Org")

    created = await client.post(
        f"/endpoints/{org_id}/register",
        json={
            "endpoint": "/api/users",
            "actions": ["read", "write"],
            "description": "User management",
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert created.status_code == 200, created.text

    listed = await client.get(
        f"/endpoints/{org_id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert listed.status_code == 200, listed.text
    assert "/api/users" in {item["endpoint"] for item in listed.json()}


@pytest.mark.asyncio
async def test_create_custom_role(client):
    org_id, token, _org = await create_org(client, "Role Org")

    response = await client.post(
        f"/roles/{org_id}",
        json={
            "name": "viewer",
            "permissions": {"/api/users": {"read": True}},
            "is_active": True,
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["name"] == "viewer"


@pytest.mark.asyncio
async def test_cross_org_access_denied(client):
    _org1_id, token1, _org1 = await create_org(client, "Org One")
    org2_id, _token2, _org2 = await create_org(client, "Org Two")

    response = await client.get(
        f"/orgs/{org2_id}",
        headers={"Authorization": f"Bearer {token1}"},
    )
    assert response.status_code == 403
