"""
Simplified Regression Test Suite for Auth Service
Tests core endpoints and workflows
"""

import pytest
from uuid import uuid4
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from sqlalchemy.pool import StaticPool
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from main import app
from models import Base
from database import get_db_session
from services.rate_limiter import limiter


async def create_authenticated_org(client, name: str):
    suffix = uuid4().hex
    email = f"{name.lower()}-{suffix}@example.com"
    password = "BootstrapPass123!"
    await client.post(
        "/auth/register",
        json={"email": email, "username": f"u{suffix[:12]}", "password": password},
    )
    login_resp = await client.post(
        "/auth/login",
        json={"email": email, "password": password},
    )
    token = login_resp.json()["access_token"]
    org_resp = await client.post(
        "/orgs",
        json={"name": name, "entra_id_tenant_id": str(uuid4())},
        headers={"Authorization": f"Bearer {token}"},
    )
    return org_resp, org_resp.json().get("access_token")


@pytest.fixture
async def test_db():
    """Create isolated in-memory test database."""
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        echo=False,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    AsyncSessionLocal = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )

    async with AsyncSessionLocal() as session:
        yield session

    await engine.dispose()


@pytest.fixture
async def client(test_db):
    """Create test client with test database"""
    async def override_get_db():
        yield test_db

    app.dependency_overrides[get_db_session] = override_get_db
    limiter.enabled = False
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


# ============== ENDPOINT TESTS ==============

@pytest.mark.asyncio
async def test_01_root(client):
    """Test root endpoint"""
    response = await client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith(("application/json", "text/html"))


@pytest.mark.asyncio
async def test_02_health(client):
    """Test health check"""
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


@pytest.mark.asyncio
async def test_03_org_creation(client):
    """Test organization creation"""
    response, _token = await create_authenticated_org(client, "TestOrg")
    assert response.status_code == 200
    assert response.json()["name"] == "TestOrg"


@pytest.mark.asyncio
async def test_04_user_register(client):
    """Test user registration"""
    # Create org first
    org_resp, _token = await create_authenticated_org(client, "TestOrg")
    org_id = org_resp.json()["id"]
    
    # Register user
    response = await client.post(
        "/auth/register",
        json={
            "organization_id": org_id,
            "email": "test@example.com",
            "username": "testuser",
            "password": "TestPass123!"
        }
    )
    assert response.status_code == 200
    assert "user_id" in response.json()


@pytest.mark.asyncio
async def test_05_user_login(client):
    """Test user login"""
    # Create org
    org_resp, _token = await create_authenticated_org(client, "LoginTestOrg")
    org_id = org_resp.json()["id"]
    
    # Register user
    await client.post(
        "/auth/register",
        json={
            "organization_id": org_id,
            "email": "login@example.com",
            "username": "loginuser",
            "password": "LoginPass123!"
        }
    )
    
    # Login
    response = await client.post(
        "/auth/login",
        json={"email": "login@example.com", "password": "LoginPass123!"},
        headers={"organization-id": org_id}
    )
    assert response.status_code == 200
    assert "access_token" in response.json()
    assert "refresh_token" in response.json()


@pytest.mark.asyncio
async def test_06_token_verify(client):
    """Test token verification"""
    # Get a token first
    org_resp, _token = await create_authenticated_org(client, "TokenTestOrg")
    org_id = org_resp.json()["id"]
    
    await client.post(
        "/auth/register",
        json={
            "organization_id": org_id,
            "email": "token@example.com",
            "username": "tokenuser",
            "password": "TokenPass123!"
        }
    )
    
    login_resp = await client.post(
        "/auth/login",
        json={"email": "token@example.com", "password": "TokenPass123!"},
        headers={"organization-id": org_id}
    )
    token = login_resp.json()["access_token"]
    
    # Verify token
    response = await client.post(
        "/auth/token/verify",
        json={"token": token}
    )
    assert response.status_code == 200
    assert response.json()["valid"] is True
    
    # Verify invalid token
    response = await client.post(
        "/auth/token/verify",
        json={"token": "invalid.token"}
    )
    assert response.status_code == 200
    assert response.json()["valid"] is False


@pytest.mark.asyncio
async def test_07_list_roles(client):
    """Test listing organization roles"""
    # Create org (auto-creates admin and user roles)
    org_resp, token = await create_authenticated_org(client, "RoleTestOrg")
    org_id = org_resp.json()["id"]
    
    # List roles
    response = await client.get(
        f"/roles/{org_id}",
        headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 200
    roles = response.json()
    assert len(roles) >= 2
    role_names = [r["name"] for r in roles]
    assert "admin" in role_names
    assert "user" in role_names


@pytest.mark.asyncio
async def test_08_complete_workflow(client):
    """Test complete workflow: create org, register user, login, and access endpoints"""
    # 1. Create organization
    org_resp, token = await create_authenticated_org(client, "CompleteWorkflowOrg")
    assert org_resp.status_code == 200
    org_id = org_resp.json()["id"]
    
    # 2. Register user
    user_resp = await client.post(
        "/auth/register",
        json={
            "organization_id": org_id,
            "email": "workflow@example.com",
            "username": "workflowuser",
            "password": "WorkflowPass123!"
        }
    )
    assert user_resp.status_code == 200
    
    # 3. Login
    login_resp = await client.post(
        "/auth/login",
        json={"email": "workflow@example.com", "password": "WorkflowPass123!"},
        headers={"organization-id": org_id}
    )
    assert login_resp.status_code == 200
    
    # 4. Get current user
    me_resp = await client.get(
        "/auth/me",
        headers={"Authorization": f"Bearer {token}"}
    )
    assert me_resp.status_code == 200
    assert "email" in me_resp.json()
    
    # 5. List org roles
    roles_resp = await client.get(
        f"/roles/{org_id}",
        headers={"Authorization": f"Bearer {token}"}
    )
    assert roles_resp.status_code == 200
    assert len(roles_resp.json()) >= 2


if __name__ == "__main__":
    pytest.main([__file__, "-v", "-s"])
