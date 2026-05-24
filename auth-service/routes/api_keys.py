"""
API key management routes — rotation, scoping, expiry, usage tracking.

URL pattern:
  GET    /orgs/{org_id}/apps/{app_id}/api-keys           list keys for app
  POST   /orgs/{org_id}/apps/{app_id}/api-keys           create new key
  GET    /orgs/{org_id}/apps/{app_id}/api-keys/{key_id}  key detail + stats
  PATCH  /orgs/{org_id}/apps/{app_id}/api-keys/{key_id}  update name/scopes/expiry
  POST   /orgs/{org_id}/apps/{app_id}/api-keys/rotate    rotate active key
  POST   /orgs/{org_id}/apps/{app_id}/api-keys/{key_id}/revoke  revoke key
  DELETE /orgs/{org_id}/apps/{app_id}/api-keys/{key_id}  hard delete
"""
import hashlib
import secrets
from datetime import datetime, timedelta
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db_session
from models import AppApiKey, RegisteredApp
from services.auth_service import AuthService

router = APIRouter(prefix="/orgs/{org_id}/apps/{app_id}/api-keys", tags=["api_keys"])


# ── Schemas ───────────────────────────────────────────────────────────────────

class ApiKeyCreate(BaseModel):
    name: Optional[str] = None
    allowed_scopes: List[str] = []
    expires_in_days: Optional[int] = None  # None = never expires


class ApiKeyUpdate(BaseModel):
    name: Optional[str] = None
    allowed_scopes: Optional[List[str]] = None
    expires_at: Optional[datetime] = None


class ApiKeyRotateRequest(BaseModel):
    grace_period_hours: int = 24  # old key valid for this many hours after rotation
    name: Optional[str] = None
    allowed_scopes: Optional[List[str]] = None


class ApiKeyResponse(BaseModel):
    id: str
    app_id: str
    name: Optional[str]
    key_prefix: str
    allowed_scopes: List[str]
    status: str
    expires_at: Optional[datetime]
    grace_expires_at: Optional[datetime]
    last_used_at: Optional[datetime]
    request_count: int
    created_at: datetime
    revoked_at: Optional[datetime]


# ── Helpers ───────────────────────────────────────────────────────────────────

def _hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _generate_api_key(prefix: str = "ayk") -> tuple[str, str]:
    """Return (raw_key, key_prefix). Raw key is shown once; only hash is stored."""
    random_part = secrets.token_urlsafe(32)
    raw = f"{prefix}_{random_part}"
    return raw, raw[:12]


async def _require_admin(db: AsyncSession, authorization: str, org_id: UUID) -> dict:
    info = AuthService.verify_and_get_user(authorization)
    if not info:
        raise HTTPException(status_code=401, detail="Authentication required")
    is_admin = await AuthService.is_org_admin(db, info["user_id"], org_id)
    is_super = await AuthService.is_super_user(db, info["user_id"], info.get("org_id"))
    if not is_admin and not is_super:
        raise HTTPException(status_code=403, detail="Admin access required")
    return info


async def _get_app(db: AsyncSession, app_id: UUID, org_id: UUID) -> RegisteredApp:
    result = await db.execute(
        select(RegisteredApp).where(
            RegisteredApp.id == app_id,
            RegisteredApp.organization_id == org_id,
        )
    )
    app = result.scalar_one_or_none()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")
    return app


def _to_response(key: AppApiKey) -> ApiKeyResponse:
    return ApiKeyResponse(
        id=str(key.id),
        app_id=str(key.app_id),
        name=key.name,
        key_prefix=key.key_prefix,
        allowed_scopes=key.allowed_scopes or [],
        status=key.status,
        expires_at=key.expires_at,
        grace_expires_at=key.grace_expires_at,
        last_used_at=key.last_used_at,
        request_count=key.request_count,
        created_at=key.created_at,
        revoked_at=key.revoked_at,
    )


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.get("", response_model=List[ApiKeyResponse])
async def list_api_keys(
    org_id: UUID,
    app_id: UUID,
    authorization: str = Header(...),
    status: Optional[str] = Query(default=None, description="Filter by status"),
    db: AsyncSession = Depends(get_db_session),
):
    """List all API keys for an application."""
    await _require_admin(db, authorization, org_id)
    await _get_app(db, app_id, org_id)

    q = select(AppApiKey).where(AppApiKey.app_id == app_id)
    if status:
        q = q.where(AppApiKey.status == status)
    result = await db.execute(q)
    keys = result.scalars().all()
    return [_to_response(k) for k in keys]


@router.post("", status_code=201)
async def create_api_key(
    org_id: UUID,
    app_id: UUID,
    body: ApiKeyCreate,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Create a new API key for an application.

    **The raw key is returned only once — store it securely.**
    """
    info = await _require_admin(db, authorization, org_id)
    await _get_app(db, app_id, org_id)

    raw_key, prefix = _generate_api_key()
    expires_at = (
        datetime.utcnow() + timedelta(days=body.expires_in_days)
        if body.expires_in_days
        else None
    )
    key = AppApiKey(
        app_id=app_id,
        org_id=org_id,
        key_hash=_hash_key(raw_key),
        key_prefix=prefix,
        name=body.name,
        allowed_scopes=body.allowed_scopes,
        expires_at=expires_at,
        status="active",
        created_by=UUID(info["user_id"]),
    )
    db.add(key)
    await db.commit()
    await db.refresh(key)

    return {
        **_to_response(key).model_dump(),
        "key": raw_key,  # shown ONCE
        "warning": "Store this key securely — it will not be shown again.",
    }


@router.get("/{key_id}", response_model=ApiKeyResponse)
async def get_api_key(
    org_id: UUID,
    app_id: UUID,
    key_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """Get API key metadata and usage statistics."""
    await _require_admin(db, authorization, org_id)
    result = await db.execute(
        select(AppApiKey).where(AppApiKey.id == key_id, AppApiKey.app_id == app_id)
    )
    key = result.scalar_one_or_none()
    if not key:
        raise HTTPException(status_code=404, detail="API key not found")
    return _to_response(key)


@router.patch("/{key_id}", response_model=ApiKeyResponse)
async def update_api_key(
    org_id: UUID,
    app_id: UUID,
    key_id: UUID,
    body: ApiKeyUpdate,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """Update name, scopes, or expiry of an API key."""
    await _require_admin(db, authorization, org_id)
    result = await db.execute(
        select(AppApiKey).where(AppApiKey.id == key_id, AppApiKey.app_id == app_id)
    )
    key = result.scalar_one_or_none()
    if not key:
        raise HTTPException(status_code=404, detail="API key not found")
    if key.status in ("revoked", "expired"):
        raise HTTPException(status_code=400, detail=f"Cannot update a {key.status} key")

    if body.name is not None:
        key.name = body.name
    if body.allowed_scopes is not None:
        key.allowed_scopes = body.allowed_scopes
    if body.expires_at is not None:
        key.expires_at = body.expires_at

    await db.commit()
    await db.refresh(key)
    return _to_response(key)


@router.post("/rotate")
async def rotate_api_key(
    org_id: UUID,
    app_id: UUID,
    body: ApiKeyRotateRequest,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Rotate the active API key.

    The current active key transitions to 'rotating' status and remains valid
    for `grace_period_hours` (default 24 h).  A new active key is generated.

    **The new raw key is returned only once — store it securely.**
    """
    info = await _require_admin(db, authorization, org_id)
    await _get_app(db, app_id, org_id)

    # Find current active key (pick latest if multiple)
    result = await db.execute(
        select(AppApiKey)
        .where(AppApiKey.app_id == app_id, AppApiKey.status == "active")
        .order_by(AppApiKey.created_at.desc())
        .limit(1)
    )
    old_key = result.scalar_one_or_none()

    # Mark old key as rotating
    if old_key:
        old_key.status = "rotating"
        old_key.grace_expires_at = datetime.utcnow() + timedelta(hours=body.grace_period_hours)

    # New key inherits scopes from old key unless overridden
    new_scopes = body.allowed_scopes if body.allowed_scopes is not None else (
        old_key.allowed_scopes if old_key else []
    )
    raw_key, prefix = _generate_api_key()
    new_key = AppApiKey(
        app_id=app_id,
        org_id=org_id,
        key_hash=_hash_key(raw_key),
        key_prefix=prefix,
        name=body.name or (old_key.name if old_key else None),
        allowed_scopes=new_scopes,
        status="active",
        created_by=UUID(info["user_id"]),
    )
    db.add(new_key)
    await db.commit()
    await db.refresh(new_key)

    return {
        "new_key": {
            **_to_response(new_key).model_dump(),
            "key": raw_key,
            "warning": "Store this key securely — it will not be shown again.",
        },
        "old_key": _to_response(old_key).model_dump() if old_key else None,
        "grace_period_hours": body.grace_period_hours,
    }


@router.post("/{key_id}/revoke")
async def revoke_api_key(
    org_id: UUID,
    app_id: UUID,
    key_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """Immediately revoke an API key."""
    info = await _require_admin(db, authorization, org_id)
    result = await db.execute(
        select(AppApiKey).where(AppApiKey.id == key_id, AppApiKey.app_id == app_id)
    )
    key = result.scalar_one_or_none()
    if not key:
        raise HTTPException(status_code=404, detail="API key not found")
    if key.status == "revoked":
        raise HTTPException(status_code=400, detail="Key is already revoked")

    key.status = "revoked"
    key.revoked_at = datetime.utcnow()
    key.revoked_by = UUID(info["user_id"])
    await db.commit()
    return {"message": "API key revoked", "key_id": str(key_id)}


@router.delete("/{key_id}", status_code=204)
async def delete_api_key(
    org_id: UUID,
    app_id: UUID,
    key_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """Permanently delete an API key record."""
    await _require_admin(db, authorization, org_id)
    result = await db.execute(
        select(AppApiKey).where(AppApiKey.id == key_id, AppApiKey.app_id == app_id)
    )
    key = result.scalar_one_or_none()
    if not key:
        raise HTTPException(status_code=404, detail="API key not found")
    await db.delete(key)
    await db.commit()
