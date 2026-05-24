"""
Org webhook management routes.

URL pattern:
  GET    /orgs/{org_id}/webhooks           list webhooks
  POST   /orgs/{org_id}/webhooks           create webhook
  GET    /orgs/{org_id}/webhooks/{wh_id}   detail
  PATCH  /orgs/{org_id}/webhooks/{wh_id}   update
  DELETE /orgs/{org_id}/webhooks/{wh_id}   delete
  POST   /orgs/{org_id}/webhooks/{wh_id}/test  send a test ping
  GET    /orgs/{org_id}/webhooks/{wh_id}/deliveries  delivery log
"""
import secrets
import ipaddress
import socket
from typing import List, Optional
from urllib.parse import urlparse
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, HttpUrl
from sqlalchemy import select, desc
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db_session
from models import OrgWebhook, WebhookDelivery
from services.auth_service import AuthService
from services.crypto_service import encrypt as crypto_encrypt, decrypt as crypto_decrypt
from services.webhook_service import WebhookService
from config import get_settings

router = APIRouter(prefix="/orgs/{org_id}/webhooks", tags=["webhooks"])
settings = get_settings()


# ── Schemas ───────────────────────────────────────────────────────────────────

class WebhookCreate(BaseModel):
    url: str
    event_types: List[str] = ["*"]  # ["*"] = all events
    description: Optional[str] = None


class WebhookUpdate(BaseModel):
    url: Optional[str] = None
    event_types: Optional[List[str]] = None
    description: Optional[str] = None
    is_active: Optional[bool] = None


class WebhookResponse(BaseModel):
    id: str
    org_id: str
    url: str
    event_types: List[str]
    is_active: bool
    description: Optional[str]
    created_at: str


# ── Helpers ───────────────────────────────────────────────────────────────────

async def _require_admin(db: AsyncSession, authorization: str, org_id: UUID) -> dict:
    info = AuthService.verify_and_get_user(authorization)
    if not info:
        raise HTTPException(status_code=401, detail="Authentication required")
    is_admin = await AuthService.is_org_admin(db, info["user_id"], org_id)
    is_super = await AuthService.is_super_user(db, info["user_id"], info.get("org_id"))
    if not is_admin and not is_super:
        raise HTTPException(status_code=403, detail="Admin access required")
    return info


async def _get_webhook(db: AsyncSession, wh_id: UUID, org_id: UUID) -> OrgWebhook:
    result = await db.execute(
        select(OrgWebhook).where(OrgWebhook.id == wh_id, OrgWebhook.org_id == org_id)
    )
    hook = result.scalar_one_or_none()
    if not hook:
        raise HTTPException(status_code=404, detail="Webhook not found")
    return hook


def _to_response(hook: OrgWebhook) -> WebhookResponse:
    return WebhookResponse(
        id=str(hook.id),
        org_id=str(hook.org_id),
        url=hook.url,
        event_types=hook.event_types or [],
        is_active=hook.is_active,
        description=hook.description,
        created_at=hook.created_at.isoformat(),
    )


def _validate_webhook_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise HTTPException(status_code=400, detail="Webhook URL must be an absolute HTTP(S) URL")
    if len(url) > 500:
        raise HTTPException(status_code=400, detail="Webhook URL is too long")

    if settings.DEBUG:
        return url

    try:
        addresses = socket.getaddrinfo(parsed.hostname, parsed.port or None, type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise HTTPException(status_code=400, detail="Webhook hostname could not be resolved")

    for *_, sockaddr in addresses:
        ip = ipaddress.ip_address(sockaddr[0])
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            raise HTTPException(status_code=400, detail="Webhook URL cannot target private or local networks")
    return url


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.get("", response_model=List[WebhookResponse])
async def list_webhooks(
    org_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """List all webhooks for an organization."""
    await _require_admin(db, authorization, org_id)
    result = await db.execute(
        select(OrgWebhook).where(OrgWebhook.org_id == org_id).order_by(OrgWebhook.created_at)
    )
    return [_to_response(h) for h in result.scalars().all()]


@router.post("", status_code=201)
async def create_webhook(
    org_id: UUID,
    body: WebhookCreate,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Create a new webhook subscription.

    A signing secret is auto-generated and returned **once** — store it to
    verify `X-AuthYantra-Signature-256` on incoming deliveries.
    """
    info = await _require_admin(db, authorization, org_id)
    webhook_url = _validate_webhook_url(str(body.url))

    raw_secret = secrets.token_hex(32)
    hook = OrgWebhook(
        org_id=org_id,
        url=webhook_url,
        secret_encrypted=crypto_encrypt(raw_secret),
        event_types=body.event_types,
        description=body.description,
        created_by=UUID(info["user_id"]),
    )
    db.add(hook)
    await db.commit()
    await db.refresh(hook)

    return {
        **_to_response(hook).model_dump(),
        "secret": raw_secret,
        "warning": "Store this secret securely — it will not be shown again.",
    }


@router.get("/{wh_id}", response_model=WebhookResponse)
async def get_webhook(
    org_id: UUID,
    wh_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    await _require_admin(db, authorization, org_id)
    hook = await _get_webhook(db, wh_id, org_id)
    return _to_response(hook)


@router.patch("/{wh_id}", response_model=WebhookResponse)
async def update_webhook(
    org_id: UUID,
    wh_id: UUID,
    body: WebhookUpdate,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """Update webhook URL, event types, description, or active status."""
    await _require_admin(db, authorization, org_id)
    hook = await _get_webhook(db, wh_id, org_id)

    if body.url is not None:
        hook.url = _validate_webhook_url(str(body.url))
    if body.event_types is not None:
        hook.event_types = body.event_types
    if body.description is not None:
        hook.description = body.description
    if body.is_active is not None:
        hook.is_active = body.is_active

    await db.commit()
    await db.refresh(hook)
    return _to_response(hook)


@router.delete("/{wh_id}", status_code=204)
async def delete_webhook(
    org_id: UUID,
    wh_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    await _require_admin(db, authorization, org_id)
    hook = await _get_webhook(db, wh_id, org_id)
    await db.delete(hook)
    await db.commit()


@router.post("/{wh_id}/test")
async def test_webhook(
    org_id: UUID,
    wh_id: UUID,
    authorization: str = Header(...),
    db: AsyncSession = Depends(get_db_session),
):
    """Send a test ping to verify the webhook endpoint is reachable."""
    await _require_admin(db, authorization, org_id)
    hook = await _get_webhook(db, wh_id, org_id)

    try:
        secret = crypto_decrypt(hook.secret_encrypted)
    except Exception:
        raise HTTPException(status_code=500, detail="Could not decrypt webhook secret")

    result = await WebhookService.test_delivery(url=hook.url, secret=secret)
    return result


@router.get("/{wh_id}/deliveries")
async def list_deliveries(
    org_id: UUID,
    wh_id: UUID,
    authorization: str = Header(...),
    limit: int = 50,
    offset: int = 0,
    db: AsyncSession = Depends(get_db_session),
):
    """Get delivery history for a webhook (most recent first)."""
    await _require_admin(db, authorization, org_id)
    await _get_webhook(db, wh_id, org_id)

    result = await db.execute(
        select(WebhookDelivery)
        .where(WebhookDelivery.webhook_id == wh_id)
        .order_by(desc(WebhookDelivery.created_at))
        .offset(offset)
        .limit(limit)
    )
    deliveries = result.scalars().all()
    return [
        {
            "id": str(d.id),
            "event_type": d.event_type,
            "attempt": d.attempt,
            "status_code": d.status_code,
            "error": d.error,
            "delivered_at": d.delivered_at.isoformat() if d.delivered_at else None,
            "created_at": d.created_at.isoformat(),
        }
        for d in deliveries
    ]
