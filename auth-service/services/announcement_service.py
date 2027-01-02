"""Announcements: general messages to every user of one app, pushed over the app's signed webhook.

* Only platform super users write them (the routes check; see routes/platform_announcements.py).
* A link must be ``https://`` on exactly the app's own host (the host of its webhook URL): no other
  host, port or user part, so a compromised console account cannot send people to a lookalike site.
  The app checks again when it receives the message.
* Only drafts change. Publishing sends ``announcement.published``; withdrawing sends
  ``announcement.withdrawn``. The row records the latest delivery's outcome: ``delivered`` only when
  the app answers 200 with ``{"accepted": "<id>"}``, else ``failed``; a ``sending`` row left more than
  ``STALE_SENDING`` (the service restarted mid-retry) shows as ``unknown`` so it can be resent.
* Times are stored as naive UTC and always sent with an explicit ``+00:00`` offset.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import urlsplit
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from models import Announcement, RegisteredApp

KINDS = ("service", "promo")
TITLE_MAX = 80
BODY_MAX = 500
LABEL_MAX = 30
STALE_SENDING = timedelta(minutes=10)
EDITABLE = ("kind", "title", "body", "link_url", "link_label", "show_from", "show_until")


class NotDraft(Exception):
    """Only a draft can be edited or published."""


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _naive_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None or value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _text(fields: dict, key: str, limit: int, *, required: bool) -> Optional[str]:
    value = fields.get(key)
    if value is None or value == "":
        if required:
            raise ValueError(f"{key} is required")
        return None
    if not isinstance(value, str) or len(value) > limit or not value.strip():
        raise ValueError(f"{key} must be 1 to {limit} characters")
    return value


def app_host(app: RegisteredApp) -> Optional[str]:
    if not app.webhook_url:
        return None
    try:
        return urlsplit(app.webhook_url).hostname
    except ValueError:
        return None


def link_allowed(url: str, host: Optional[str]) -> bool:
    if not host:
        return False
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return (parts.scheme == "https" and parts.hostname == host and port is None
            and parts.username is None and parts.password is None and parts.netloc == host)


def validate(fields: dict, app: RegisteredApp) -> dict:
    """The stored values for a draft; ``ValueError`` with a reason the console can show."""
    kind = fields.get("kind")
    if kind not in KINDS:
        raise ValueError("kind must be service or promo")
    link_url = _text(fields, "link_url", 500, required=False)
    link_label = _text(fields, "link_label", LABEL_MAX, required=link_url is not None)
    if link_url is None and link_label is not None:
        raise ValueError("a link label needs a link")
    if link_url is not None and not link_allowed(link_url, app_host(app)):
        raise ValueError("the link must be https:// on the app's own address")
    show_from = _naive_utc(fields.get("show_from"))
    show_until = _naive_utc(fields.get("show_until"))
    if show_from is not None and show_until is not None and show_until <= show_from:
        raise ValueError("show until must be after show from")
    return {
        "kind": kind,
        "title": _text(fields, "title", TITLE_MAX, required=True),
        "body": _text(fields, "body", BODY_MAX, required=True),
        "link_url": link_url,
        "link_label": link_label,
        "show_from": show_from,
        "show_until": show_until,
    }


def display_delivery(row: Announcement, now: Optional[datetime] = None) -> str:
    now = now or utcnow()
    if row.delivery_status == "sending" and row.updated_at is not None and row.updated_at < now - STALE_SENDING:
        return "unknown"
    return row.delivery_status


async def create_draft(db: AsyncSession, app: RegisteredApp, fields: dict, user_id: Optional[UUID]) -> Announcement:
    values = validate(fields, app)
    row = Announcement(app_id=app.id, status="draft", delivery_status="not_sent", created_by=user_id, **values)
    db.add(row)
    await db.flush()
    return row


async def edit_draft(db: AsyncSession, row: Announcement, app: RegisteredApp, fields: dict) -> Announcement:
    if row.status != "draft":
        raise NotDraft("only a draft can be edited; withdraw it and write a new one")
    merged = {k: getattr(row, k) for k in EDITABLE} | {k: v for k, v in fields.items() if k in EDITABLE}
    for key, value in validate(merged, app).items():
        setattr(row, key, value)
    row.updated_at = utcnow()
    await db.flush()
    return row


def _iso(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc).isoformat()


def published_payload(row: Announcement) -> dict[str, Any]:
    return {
        "id": str(row.id), "kind": row.kind, "title": row.title, "body": row.body,
        "link_url": row.link_url, "link_label": row.link_label,
        "show_from": _iso(row.show_from), "show_until": _iso(row.show_until), "published_at": _iso(row.published_at),
    }


def withdrawn_payload(row: Announcement) -> dict[str, Any]:
    return {"id": str(row.id), "withdrawn_at": _iso(row.withdrawn_at)}
