"""Announcements to every user of one app (for example planned downtime on CountPanda).

Platform super users only: every route checks ``_require_super`` before it reads anything, and
every change writes an audit entry naming the action and the announcement, never its text.
Delivery runs in the background; the row records the outcome (see services/announcement_service.py).
"""
from datetime import datetime
from typing import Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db_session
from models import Announcement, RegisteredApp, User
from routes.admin import _require_super
from services.announcement_service import (
    NotDraft, app_host, create_draft, deliver, display_delivery, edit_draft, utcnow, validate,
)
from services.audit_service import AuditService
from services.background import in_background

router = APIRouter(prefix="/admin/platform/apps/{app_id}/announcements", tags=["platform"])
apps_router = APIRouter(prefix="/admin/platform/announcement-apps", tags=["platform"])


@apps_router.get("")
async def announcement_apps(authorization: str = Header(...), db: AsyncSession = Depends(get_db_session)):
    """Apps that can take announcements (they have a webhook): id, name and the host links must use.
    Nothing else, so no keys or secrets reach the console."""
    await _require_super(db, authorization)
    apps = (await db.execute(select(RegisteredApp).where(RegisteredApp.webhook_url.isnot(None))
                             .order_by(RegisteredApp.app_name))).scalars().all()
    out = []
    for app in apps:
        host = app_host(app)
        if host:
            out.append({"id": str(app.id), "app_name": app.app_name, "host": host})
    return out


class AnnouncementIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["service", "promo"]
    title: str
    body: str
    link_url: Optional[str] = None
    link_label: Optional[str] = None
    show_from: Optional[datetime] = None
    show_until: Optional[datetime] = None


class AnnouncementPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Optional[Literal["service", "promo"]] = None
    title: Optional[str] = None
    body: Optional[str] = None
    link_url: Optional[str] = None
    link_label: Optional[str] = None
    show_from: Optional[datetime] = None
    show_until: Optional[datetime] = None


def _uid(info: dict) -> Optional[UUID]:
    try:
        return UUID(str(info.get("user_id")))
    except (TypeError, ValueError):
        return None


async def _app(db: AsyncSession, app_id: UUID) -> RegisteredApp:
    app = await db.get(RegisteredApp, app_id)
    if app is None:
        raise HTTPException(status_code=404, detail="App not found")
    return app


async def _row(db: AsyncSession, app_id: UUID, announcement_id: UUID) -> Announcement:
    row = await db.get(Announcement, announcement_id)
    if row is None or row.app_id != app_id:
        raise HTTPException(status_code=404, detail="Announcement not found")
    return row


def _out(row: Announcement, emails: dict) -> dict:
    def iso(value):
        return value.isoformat() if value else None
    return {
        "id": str(row.id), "app_id": str(row.app_id), "kind": row.kind, "title": row.title, "body": row.body,
        "link_url": row.link_url, "link_label": row.link_label,
        "show_from": iso(row.show_from), "show_until": iso(row.show_until),
        "status": row.status, "delivery_status": display_delivery(row),
        "last_delivery_error": row.last_delivery_error,
        "created_at": iso(row.created_at), "published_at": iso(row.published_at),
        "withdrawn_at": iso(row.withdrawn_at),
        "published_by_email": emails.get(row.published_by),
    }


async def _emails(db: AsyncSession, rows: list) -> dict:
    ids = {r.published_by for r in rows if r.published_by}
    if not ids:
        return {}
    found = await db.execute(select(User.id, User.email).where(User.id.in_(ids)))
    return {uid: email for uid, email in found.all()}


async def _audit(db: AsyncSession, action: str, info: dict, row: Announcement) -> None:
    await AuditService.log(db, action, user_id=_uid(info), resource_type="announcement",
                           resource_id=str(row.id), details={"app_id": str(row.app_id), "kind": row.kind})


async def _finish(db: AsyncSession, action: str, info: dict, row: Announcement, event: Optional[str] = None) -> dict:
    if event:
        # in the same commit as the change, so the console never shows the previous send's outcome,
        # and a restart before the task starts leaves "sending" (shown as unknown, with Resend)
        row.delivery_status, row.last_delivery_error, row.updated_at = "sending", None, utcnow()
    await _audit(db, action, info, row)
    await db.commit()
    await db.refresh(row)
    if event:
        in_background(deliver(row.id, event))
    return _out(row, await _emails(db, [row]))


@router.get("")
async def list_announcements(app_id: UUID, authorization: str = Header(...),
                             db: AsyncSession = Depends(get_db_session)):
    await _require_super(db, authorization)
    await _app(db, app_id)
    rows = (await db.execute(select(Announcement).where(Announcement.app_id == app_id)
                             .order_by(Announcement.created_at.desc(), Announcement.id.desc()))).scalars().all()
    emails = await _emails(db, rows)
    return [_out(r, emails) for r in rows]


@router.post("", status_code=201)
async def create_announcement(app_id: UUID, body: AnnouncementIn, authorization: str = Header(...),
                              db: AsyncSession = Depends(get_db_session)):
    info = await _require_super(db, authorization)
    app = await _app(db, app_id)
    try:
        row = await create_draft(db, app, body.model_dump(), _uid(info))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return await _finish(db, "announcement.create", info, row)


@router.patch("/{announcement_id}")
async def edit_announcement(app_id: UUID, announcement_id: UUID, body: AnnouncementPatch,
                            authorization: str = Header(...), db: AsyncSession = Depends(get_db_session)):
    info = await _require_super(db, authorization)
    app = await _app(db, app_id)
    row = await _row(db, app_id, announcement_id)
    try:
        await edit_draft(db, row, app, body.model_dump(exclude_unset=True))
    except NotDraft as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return await _finish(db, "announcement.edit", info, row)


@router.post("/{announcement_id}/publish")
async def publish_announcement(app_id: UUID, announcement_id: UUID, authorization: str = Header(...),
                               db: AsyncSession = Depends(get_db_session)):
    info = await _require_super(db, authorization)
    app = await _app(db, app_id)
    row = await _row(db, app_id, announcement_id)
    if row.status != "draft":
        raise HTTPException(status_code=409, detail="Only a draft can be published")
    now = utcnow()
    fields = {k: getattr(row, k) for k in ("kind", "title", "body", "link_url", "link_label", "show_until")}
    fields["show_from"] = row.show_from or now
    try:
        values = validate(fields, app)  # the app's host may have changed since the draft was saved
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    row.show_from = values["show_from"]
    row.status, row.published_at, row.published_by, row.updated_at = "published", now, _uid(info), now
    return await _finish(db, "announcement.publish", info, row, "announcement.published")


@router.post("/{announcement_id}/withdraw")
async def withdraw_announcement(app_id: UUID, announcement_id: UUID, authorization: str = Header(...),
                                db: AsyncSession = Depends(get_db_session)):
    info = await _require_super(db, authorization)
    await _app(db, app_id)
    row = await _row(db, app_id, announcement_id)
    if row.status != "published":
        raise HTTPException(status_code=409, detail="Only a published announcement can be withdrawn")
    now = utcnow()
    row.status, row.withdrawn_at, row.withdrawn_by, row.updated_at = "withdrawn", now, _uid(info), now
    return await _finish(db, "announcement.withdraw", info, row, "announcement.withdrawn")


@router.post("/{announcement_id}/resend")
async def resend_announcement(app_id: UUID, announcement_id: UUID, authorization: str = Header(...),
                              db: AsyncSession = Depends(get_db_session)):
    info = await _require_super(db, authorization)
    await _app(db, app_id)
    row = await _row(db, app_id, announcement_id)
    events = {"published": "announcement.published", "withdrawn": "announcement.withdrawn"}
    if row.status not in events:
        raise HTTPException(status_code=409, detail="A draft has nothing to send")
    return await _finish(db, "announcement.resend", info, row, events[row.status])
