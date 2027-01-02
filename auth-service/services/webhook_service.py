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
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models import AppTenant, OrgWebhook, RegisteredApp, UserOrganization, WebhookDelivery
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
    async def resolve_app_targets(db: AsyncSession, org_id: UUID) -> List[Tuple[UUID, str, str]]:
        """(app_id, url, decrypted_secret) for each active app linked to org_id with a webhook.

        Call this BEFORE a change that may cascade-delete the app_tenants rows
        (org deletion, removal of the last member), then dispatch after commit.
        """
        result = await db.execute(
            select(RegisteredApp)
            .join(AppTenant, AppTenant.app_id == RegisteredApp.id)
            .where(
                AppTenant.org_id == org_id,
                RegisteredApp.is_active == True,
                RegisteredApp.webhook_url.is_not(None),
                RegisteredApp.webhook_url != "",
            )
        )
        targets: List[Tuple[UUID, str, str]] = []
        for app in result.scalars().all():
            try:
                secret = crypto_decrypt(app.webhook_secret_encrypted)
            except Exception:
                logger.warning("Could not decrypt webhook secret for app %s — skipping", app.id)
                continue
            targets.append((app.id, app.webhook_url, secret))
        return targets

    @staticmethod
    def dispatch_app_event(
        targets: List[Tuple[UUID, str, str]], event_type: str, payload: Dict[str, Any]
    ) -> None:
        """Schedule background delivery of an app event to pre-resolved targets."""
        for app_id, url, secret in targets:
            asyncio.create_task(
                WebhookService._deliver_app(
                    app_id=app_id, url=url, secret=secret,
                    event_type=event_type, payload=payload,
                )
            )

    @staticmethod
    async def fire_app_event(
        db: AsyncSession, org_id: UUID, event_type: str, payload: Dict[str, Any]
    ) -> None:
        """Notify every active app linked to org_id that has a webhook_url."""
        targets = await WebhookService.resolve_app_targets(db, org_id)
        WebhookService.dispatch_app_event(targets, event_type, payload)

    @staticmethod
    async def resolve_user_targets(
        db: AsyncSession, user_id: UUID
    ) -> List[Tuple[UUID, str, str]]:
        """Targets for every org the user is an active member of, each app once (a user-level event is the
        same for every org, so an app linked to several of them hears it once)."""
        result = await db.execute(
            select(UserOrganization.org_id).where(
                UserOrganization.user_id == user_id,
                UserOrganization.is_active == True,
            )
        )
        targets: List[Tuple[UUID, str, str]] = []
        for org_id in result.scalars().all():
            targets.extend(await WebhookService.resolve_app_targets(db, org_id))
        return list(dict.fromkeys(targets))

    @staticmethod
    async def _post_with_retry(
        url: str,
        make_request: Callable[[], Tuple[bytes, Dict[str, str]]],
        attempt: int = 1,
        accept: Optional[Callable[[httpx.Response], bool]] = None,
    ) -> bool:
        """POST with retry/backoff; True once an attempt succeeds. make_request is called per attempt (fresh
        timestamp/signature). ``accept`` decides what counts as success (default: any 2xx)."""
        body, headers = make_request()
        status_code = error = None
        ok = False
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.post(url, content=body, headers=headers)
            status_code = resp.status_code
            ok = accept(resp) if accept is not None else resp.is_success
        except Exception as exc:
            error = str(exc)[:500]
        if ok:
            return True
        logger.warning("Webhook delivery failed (attempt %d) for %s: %s",
                       attempt, url, error or f"HTTP {status_code}")
        if attempt < MAX_RETRIES:
            await asyncio.sleep(RETRY_DELAYS[attempt - 1])
            return await WebhookService._post_with_retry(url, make_request, attempt + 1, accept)
        return False

    @staticmethod
    def signed_app_request(
        secret: str, event_type: str, payload: Dict[str, Any]
    ) -> Callable[[], Tuple[bytes, Dict[str, str]]]:
        """A request maker for an app-level event: signs f"{ts}." + body with a fresh timestamp each call."""
        full_payload = {
            "event": event_type,
            "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
            "data": payload,
        }
        body = json.dumps(full_payload, default=str).encode()

        def make_request() -> Tuple[bytes, Dict[str, str]]:
            ts = str(int(time.time()))
            signature = WebhookService._sign_payload(secret, f"{ts}.".encode() + body)
            return body, {
                "Content-Type": "application/json",
                "X-AuthYantra-Event": event_type,
                "X-AuthYantra-Timestamp": ts,
                "X-AuthYantra-Signature-256": f"sha256={signature}",
            }

        return make_request

    @staticmethod
    async def _deliver_app(
        app_id: UUID,
        url: str,
        secret: str,
        event_type: str,
        payload: Dict[str, Any],
        attempt: int = 1,
    ) -> None:
        """Deliver an app-level event. Signs f"{ts}." + body; writes no WebhookDelivery rows."""
        make_request = WebhookService.signed_app_request(secret, event_type, payload)
        await WebhookService._post_with_retry(url, make_request, attempt)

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
