"""
Webhook delivery service.

Usage:
  await WebhookService.fire(db, org_id, "user.registered", {"user_id": "...", ...})

The call is non-blocking — it schedules an asyncio background task.
Delivery is attempted up to MAX_RETRIES times with exponential back-off.
"""
import asyncio
import hashlib
import hmac
import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models import OrgWebhook, WebhookDelivery
from services.crypto_service import decrypt as crypto_decrypt

logger = logging.getLogger(__name__)

MAX_RETRIES = 3
RETRY_DELAYS = [5, 30, 120]   # seconds between attempts


class WebhookService:

    @staticmethod
    def _sign_payload(secret: str, body: bytes) -> str:
        """Return HMAC-SHA256 hex signature for the payload bytes."""
        return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

    @staticmethod
    async def fire(
        db: AsyncSession,
        org_id: UUID,
        event_type: str,
        payload: Dict[str, Any],
    ) -> None:
        """
        Find all active webhooks subscribed to event_type for org_id and
        schedule async delivery for each.
        Caller does not need to await — the delivery runs as a background task.
        """
        result = await db.execute(
            select(OrgWebhook).where(
                OrgWebhook.org_id == org_id,
                OrgWebhook.is_active == True,
            )
        )
        hooks = result.scalars().all()

        for hook in hooks:
            event_types = hook.event_types or []
            if "*" not in event_types and event_type not in event_types:
                continue

            try:
                secret = crypto_decrypt(hook.secret_encrypted)
            except Exception:
                logger.warning("Could not decrypt secret for webhook %s — skipping", hook.id)
                continue

            asyncio.create_task(
                WebhookService._deliver(
                    hook_id=hook.id,
                    url=hook.url,
                    secret=secret,
                    event_type=event_type,
                    payload=payload,
                )
            )

    @staticmethod
    async def _deliver(
        hook_id: UUID,
        url: str,
        secret: str,
        event_type: str,
        payload: Dict[str, Any],
        attempt: int = 1,
    ) -> None:
        """Send one webhook delivery attempt. Retries on failure."""
        from database import get_db_session_raw  # lazy import to avoid circular

        full_payload = {
            "event": event_type,
            "timestamp": datetime.utcnow().isoformat(),
            "data": payload,
        }
        body_bytes = json.dumps(full_payload, default=str).encode()
        signature = WebhookService._sign_payload(secret, body_bytes)

        status_code = None
        response_body = None
        error = None
        delivered_at = None

        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.post(
                    url,
                    content=body_bytes,
                    headers={
                        "Content-Type": "application/json",
                        "X-AuthYantra-Event": event_type,
                        "X-AuthYantra-Signature-256": f"sha256={signature}",
                    },
                )
            status_code = resp.status_code
            response_body = resp.text[:1000]
            if resp.is_success:
                delivered_at = datetime.utcnow()
        except Exception as exc:
            error = str(exc)[:500]
            logger.warning("Webhook delivery failed (attempt %d) for %s: %s", attempt, url, error)

        # Log delivery
        async for db in get_db_session_raw():
            db.add(WebhookDelivery(
                webhook_id=hook_id,
                event_type=event_type,
                payload=full_payload,
                attempt=attempt,
                status_code=status_code,
                response_body=response_body,
                error=error,
                delivered_at=delivered_at,
            ))
            await db.commit()

        # Retry if failed and retries remain
        if delivered_at is None and attempt < MAX_RETRIES:
            delay = RETRY_DELAYS[attempt - 1]
            await asyncio.sleep(delay)
            await WebhookService._deliver(
                hook_id=hook_id,
                url=url,
                secret=secret,
                event_type=event_type,
                payload=payload,
                attempt=attempt + 1,
            )

    @staticmethod
    async def test_delivery(
        url: str,
        secret: str,
        event_type: str = "webhook.test",
    ) -> Dict[str, Any]:
        """Send a test ping to verify the endpoint is reachable."""
        payload = {"event": event_type, "timestamp": datetime.utcnow().isoformat(), "data": {"test": True}}
        body_bytes = json.dumps(payload).encode()
        signature = WebhookService._sign_payload(secret, body_bytes)
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.post(
                    url,
                    content=body_bytes,
                    headers={
                        "Content-Type": "application/json",
                        "X-AuthYantra-Event": event_type,
                        "X-AuthYantra-Signature-256": f"sha256={signature}",
                    },
                )
            return {"success": resp.is_success, "status_code": resp.status_code, "response": resp.text[:500]}
        except Exception as exc:
            return {"success": False, "error": str(exc)}
