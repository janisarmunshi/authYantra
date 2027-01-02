"""Announcements: general messages to every user of an app (CountPanda's bell), written by a platform
super user in the console and pushed to the app over its signed webhook."""
import hashlib
import hmac
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
import pytest
import respx

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models import Announcement, RegisteredApp  # noqa: E402
from services import announcement_service as svc  # noqa: E402
from services.crypto_service import encrypt  # noqa: E402
from tests.test_auth import client, test_db  # noqa: E402,F401  (fixtures)
from tests.test_tenant_provisioning import _platform_app  # noqa: E402

SECRET = "whsec_test_secret"
HOOK_URL = "https://countpanda.com/webhooks/authyantra"
NOW = datetime(2027, 1, 2, 10, 0, 0)  # naive UTC, as authYantra stores times


@pytest.fixture
async def app_row(test_db):
    _, app = await _platform_app(test_db)
    app.webhook_url = HOOK_URL
    app.webhook_secret_encrypted = encrypt(SECRET)
    await test_db.commit()
    return app


def _fields(**over):
    data = {"kind": "service", "title": "Planned maintenance", "body": "CountPanda will be down 22:00-23:00 IST.",
            "link_url": None, "link_label": None, "show_from": None, "show_until": None}
    data.update(over)
    return data


# --- Task 10: validation and state ---------------------------------------------------------------

@pytest.mark.parametrize("over", [
    {"title": "x" * 81}, {"title": ""}, {"title": "   "}, {"body": "x" * 501}, {"body": ""},
    {"kind": "news"},
    {"link_url": "https://countpanda.com/", "link_label": None},
    {"link_url": None, "link_label": "Open"},
    {"link_label": "x" * 31, "link_url": "https://countpanda.com/"},
    {"show_from": NOW, "show_until": NOW},
    {"show_from": NOW, "show_until": NOW - timedelta(hours=1)},
])
async def test_validate_limits(app_row, over):
    with pytest.raises(ValueError):
        svc.validate(_fields(**over), app_row)


@pytest.mark.parametrize("url", [
    "http://countpanda.com/x",
    "https://countpanda.com.evil.io/",
    "https://evil.io/?countpanda.com",
    "https://www.countpanda.com/",
    "https://user@countpanda.com/",
    "https://countpanda.com:8443/",
])
async def test_validate_link_host_exact(app_row, url):
    with pytest.raises(ValueError):
        svc.validate(_fields(link_url=url, link_label="Open"), app_row)


async def test_validate_accepts_and_normalises(app_row):
    aware = datetime(2027, 1, 2, 15, 30, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    out = svc.validate(_fields(link_url="https://countpanda.com/loans/", link_label="See loans",
                               show_from=aware, show_until=aware + timedelta(hours=2)), app_row)
    assert out["link_url"] == "https://countpanda.com/loans/"
    assert out["show_from"] == datetime(2027, 1, 2, 10, 0)  # stored as naive UTC
    assert out["show_until"] == datetime(2027, 1, 2, 12, 0)


async def test_app_without_webhook_refused(test_db):
    _, app = await _platform_app(test_db)
    with pytest.raises(ValueError):
        svc.validate(_fields(link_url="https://countpanda.com/", link_label="Open"), app)


def test_display_delivery_unknown_after_10_minutes():
    row = Announcement(delivery_status="sending", updated_at=NOW - timedelta(minutes=11))
    assert svc.display_delivery(row, NOW) == "unknown"
    row.updated_at = NOW - timedelta(minutes=9)
    assert svc.display_delivery(row, NOW) == "sending"
    row.delivery_status = "failed"
    assert svc.display_delivery(row, NOW) == "failed"


async def test_only_drafts_editable(test_db, app_row):
    row = await svc.create_draft(test_db, app_row, _fields(), uuid4())
    assert row.status == "draft" and row.delivery_status == "not_sent"
    await svc.edit_draft(test_db, row, app_row, _fields(title="Changed"))
    assert row.title == "Changed"
    row.status = "published"
    with pytest.raises(svc.NotDraft):
        await svc.edit_draft(test_db, row, app_row, _fields(title="Again"))


def test_payload_times_carry_utc_offset():
    row = Announcement(id=uuid4(), kind="service", title="T", body="B", link_url=None, link_label=None,
                       show_from=NOW, show_until=NOW + timedelta(hours=1), published_at=NOW, status="published")
    data = svc.published_payload(row)
    assert data["show_from"] == "2027-01-02T10:00:00+00:00"
    assert data["show_until"] == "2027-01-02T11:00:00+00:00"
    assert data["published_at"] == "2027-01-02T10:00:00+00:00"
    assert set(data) == {"id", "kind", "title", "body", "link_url", "link_label", "show_from", "show_until", "published_at"}
    row.withdrawn_at = NOW
    assert svc.withdrawn_payload(row) == {"id": str(row.id), "withdrawn_at": "2027-01-02T10:00:00+00:00"}


# --- Task 11: delivery with a recorded outcome ----------------------------------------------------

from contextlib import asynccontextmanager  # noqa: E402

from services import webhook_service  # noqa: E402


@pytest.fixture
def no_wait(monkeypatch):
    monkeypatch.setattr(webhook_service, "RETRY_DELAYS", [0, 0, 0])


def _factory(db):
    @asynccontextmanager
    async def make():
        yield db
    return make


async def _published(db, app):
    row = await svc.create_draft(db, app, _fields(), None)
    row.status, row.published_at, row.show_from = "published", NOW, NOW
    await db.commit()
    return row


@respx.mock
async def test_delivered_on_accepted_200(test_db, app_row, no_wait):
    row = await _published(test_db, app_row)
    respx.post(HOOK_URL).mock(return_value=httpx.Response(200, json={"accepted": str(row.id)}))
    await svc.deliver(row.id, "announcement.published", session_factory=_factory(test_db))
    await test_db.refresh(row)
    assert row.delivery_status == "delivered" and row.last_delivery_error is None


@respx.mock
async def test_204_counts_as_failed(test_db, app_row, no_wait):
    row = await _published(test_db, app_row)
    route = respx.post(HOOK_URL).mock(return_value=httpx.Response(204))
    await svc.deliver(row.id, "announcement.published", session_factory=_factory(test_db))
    await test_db.refresh(row)
    assert row.delivery_status == "failed" and row.last_delivery_error
    assert route.call_count == 3


@respx.mock
async def test_wrong_accepted_id_failed(test_db, app_row, no_wait):
    row = await _published(test_db, app_row)
    respx.post(HOOK_URL).mock(return_value=httpx.Response(200, json={"accepted": str(uuid4())}))
    await svc.deliver(row.id, "announcement.published", session_factory=_factory(test_db))
    await test_db.refresh(row)
    assert row.delivery_status == "failed"


@respx.mock
async def test_retries_then_succeeds(test_db, app_row, no_wait):
    row = await _published(test_db, app_row)
    route = respx.post(HOOK_URL).mock(side_effect=[
        httpx.Response(500), httpx.ConnectError("down"), httpx.Response(200, json={"accepted": str(row.id)})])
    await svc.deliver(row.id, "announcement.published", session_factory=_factory(test_db))
    await test_db.refresh(row)
    assert row.delivery_status == "delivered" and route.call_count == 3


@respx.mock
async def test_signature_matches_countpanda_scheme(test_db, app_row, no_wait):
    row = await _published(test_db, app_row)
    route = respx.post(HOOK_URL).mock(return_value=httpx.Response(200, json={"accepted": str(row.id)}))
    await svc.deliver(row.id, "announcement.published", session_factory=_factory(test_db))
    req = route.calls.last.request
    ts = req.headers["X-AuthYantra-Timestamp"]
    expected = hmac.new(SECRET.encode(), f"{ts}.".encode() + req.content, hashlib.sha256).hexdigest()
    assert req.headers["X-AuthYantra-Signature-256"] == f"sha256={expected}"
    assert req.headers["X-AuthYantra-Event"] == "announcement.published"
    body = json.loads(req.content)
    assert body["event"] == "announcement.published" and body["data"]["id"] == str(row.id)
    assert body["data"]["title"] == "Planned maintenance"


@respx.mock
async def test_withdrawn_event_payload(test_db, app_row, no_wait):
    row = await _published(test_db, app_row)
    row.status, row.withdrawn_at = "withdrawn", NOW
    await test_db.commit()
    route = respx.post(HOOK_URL).mock(return_value=httpx.Response(200, json={"accepted": str(row.id)}))
    await svc.deliver(row.id, "announcement.withdrawn", session_factory=_factory(test_db))
    body = json.loads(route.calls.last.request.content)
    assert body["data"] == {"id": str(row.id), "withdrawn_at": "2027-01-02T10:00:00+00:00"}


async def test_app_without_webhook_fails_without_sending(test_db, no_wait):
    _, app = await _platform_app(test_db)
    row = Announcement(app_id=app.id, kind="service", title="T", body="B", status="published", published_at=NOW)
    test_db.add(row)
    await test_db.commit()
    await svc.deliver(row.id, "announcement.published", session_factory=_factory(test_db))
    await test_db.refresh(row)
    assert row.delivery_status == "failed"
