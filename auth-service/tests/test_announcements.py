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


# ---------------------------------------------------------------------------
# Task 12: superuser-only routes
# ---------------------------------------------------------------------------
from sqlalchemy import select  # noqa: E402

from config import get_settings  # noqa: E402
from models import AuditLog, Organization  # noqa: E402
from routes import platform_announcements as routes_mod  # noqa: E402
from tests.test_app_role_catalog import _hdr, _make_super_user, _user  # noqa: E402


@pytest.fixture
def sent(monkeypatch):
    """Record what would be delivered; nothing is posted."""
    calls = []

    def fake_deliver(announcement_id, event, **kw):
        calls.append((str(announcement_id), event))

        async def _noop():
            return None
        return _noop()

    monkeypatch.setattr(routes_mod, "deliver", fake_deliver)
    monkeypatch.setattr(routes_mod, "in_background", lambda coro: coro.close())
    return calls


async def _platform(test_db, app_row, monkeypatch):
    platform = await test_db.get(Organization, app_row.organization_id)
    monkeypatch.setattr(get_settings(), "PLATFORM_ORG_ID", str(platform.id))
    return platform


def _base(app_row):
    return f"/admin/platform/apps/{app_row.id}/announcements"


def _six(client, base, h, some_id):
    body = {"kind": "service", "title": "T", "body": "B"}
    return [
        client.get(base, headers=h),
        client.post(base, json=body, headers=h),
        client.patch(f"{base}/{some_id}", json={"title": "X"}, headers=h),
        client.post(f"{base}/{some_id}/publish", headers=h),
        client.post(f"{base}/{some_id}/withdraw", headers=h),
        client.post(f"{base}/{some_id}/resend", headers=h),
    ]


async def _draft_row(test_db, app_row):
    row = await svc.create_draft(test_db, app_row, _fields(), None)
    await test_db.commit()
    return row


async def test_org_admin_gets_403_everywhere(client, test_db, app_row, monkeypatch, sent):
    await _platform(test_db, app_row, monkeypatch)
    tenant = Organization(id=uuid4(), name="Household")
    test_db.add(tenant)
    await test_db.commit()
    owner = await _user(test_db, tenant, "owner@example.com", "owner")
    row = await _draft_row(test_db, app_row)
    for r in _six(client, _base(app_row), _hdr(owner, tenant), row.id):
        assert r.status_code == 403, r.text
    assert sent == []


async def test_plain_user_403(client, test_db, app_row, monkeypatch, sent):
    platform = await _platform(test_db, app_row, monkeypatch)
    plain = await _user(test_db, platform, "plain@example.com", "member")
    row = await _draft_row(test_db, app_row)
    for r in _six(client, _base(app_row), _hdr(plain, platform), row.id):
        assert r.status_code == 403, r.text
    assert (await test_db.get(Announcement, row.id)).status == "draft"


async def test_no_token_401(client, test_db, app_row):
    assert client.get(_base(app_row), headers={"Authorization": "Bearer nope"}).status_code == 401


async def test_superuser_full_flow(client, test_db, app_row, monkeypatch, sent):
    platform = await _platform(test_db, app_row, monkeypatch)
    su = await _make_super_user(test_db, platform, "su@example.com")
    h, base = _hdr(su, platform), _base(app_row)

    r = client.post(base, json={"kind": "service", "title": "Planned maintenance", "body": "Down 22:00-23:00 IST.",
                                "link_url": "https://countpanda.com/status", "link_label": "Status"}, headers=h)
    assert r.status_code == 201, r.text
    created = r.json()
    aid = created["id"]
    assert created["status"] == "draft" and created["delivery_status"] == "not_sent"

    r = client.patch(f"{base}/{aid}", json={"title": "Planned downtime"}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["title"] == "Planned downtime" and r.json()["body"] == "Down 22:00-23:00 IST."

    r = client.post(f"{base}/{aid}/publish", headers=h)
    assert r.status_code == 200, r.text
    pub = r.json()
    assert pub["status"] == "published" and pub["published_at"] and pub["show_from"]
    assert pub["published_by_email"] == "su@example.com"

    r = client.post(f"{base}/{aid}/withdraw", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "withdrawn" and r.json()["withdrawn_at"]

    assert sent == [(aid, "announcement.published"), (aid, "announcement.withdrawn")]

    r = client.post(f"{base}/{aid}/resend", headers=h)
    assert r.status_code == 200, r.text
    assert sent[-1] == (aid, "announcement.withdrawn")

    listed = client.get(base, headers=h)
    assert listed.status_code == 200
    assert [x["id"] for x in listed.json()] == [aid]
    assert listed.json()[0]["delivery_status"] in ("not_sent", "sending", "delivered", "failed", "unknown")


async def test_list_newest_first_and_shows_unknown(client, test_db, app_row, monkeypatch, sent):
    platform = await _platform(test_db, app_row, monkeypatch)
    su = await _make_super_user(test_db, platform, "su@example.com")
    old = await _draft_row(test_db, app_row)
    old.created_at = datetime(2026, 12, 1)
    old.status, old.delivery_status, old.updated_at = "published", "sending", datetime(2026, 12, 1)
    await test_db.commit()
    new = await _draft_row(test_db, app_row)
    rows = client.get(_base(app_row), headers=_hdr(su, platform)).json()
    assert [x["id"] for x in rows] == [str(new.id), str(old.id)]
    assert rows[1]["delivery_status"] == "unknown"


async def test_bad_link_422(client, test_db, app_row, monkeypatch, sent):
    platform = await _platform(test_db, app_row, monkeypatch)
    su = await _make_super_user(test_db, platform, "su@example.com")
    r = client.post(_base(app_row), json={"kind": "promo", "title": "Offer", "body": "Half price",
                                          "link_url": "https://countpanda.com.evil.io/x", "link_label": "Go"},
                    headers=_hdr(su, platform))
    assert r.status_code == 422
    assert "own address" in r.text


async def test_other_apps_announcement_404(client, test_db, app_row, monkeypatch, sent):
    platform = await _platform(test_db, app_row, monkeypatch)
    su = await _make_super_user(test_db, platform, "su@example.com")
    _, other = await _platform_app(test_db)
    row = await _draft_row(test_db, app_row)
    r = client.post(f"/admin/platform/apps/{other.id}/announcements/{row.id}/publish", headers=_hdr(su, platform))
    assert r.status_code == 404
    assert client.get(f"/admin/platform/apps/{uuid4()}/announcements", headers=_hdr(su, platform)).status_code == 404
    assert sent == []


async def test_publish_published_409(client, test_db, app_row, monkeypatch, sent):
    platform = await _platform(test_db, app_row, monkeypatch)
    su = await _make_super_user(test_db, platform, "su@example.com")
    row = await _draft_row(test_db, app_row)
    h, base = _hdr(su, platform), _base(app_row)
    assert client.post(f"{base}/{row.id}/publish", headers=h).status_code == 200
    assert client.post(f"{base}/{row.id}/publish", headers=h).status_code == 409
    assert len(sent) == 1


async def test_edit_published_409(client, test_db, app_row, monkeypatch, sent):
    platform = await _platform(test_db, app_row, monkeypatch)
    su = await _make_super_user(test_db, platform, "su@example.com")
    row = await _draft_row(test_db, app_row)
    h, base = _hdr(su, platform), _base(app_row)
    client.post(f"{base}/{row.id}/publish", headers=h)
    r = client.patch(f"{base}/{row.id}", json={"title": "Changed"}, headers=h)
    assert r.status_code == 409
    await test_db.refresh(row)
    assert row.title == "Planned maintenance"


async def test_withdraw_draft_409(client, test_db, app_row, monkeypatch, sent):
    platform = await _platform(test_db, app_row, monkeypatch)
    su = await _make_super_user(test_db, platform, "su@example.com")
    row = await _draft_row(test_db, app_row)
    assert client.post(f"{_base(app_row)}/{row.id}/withdraw", headers=_hdr(su, platform)).status_code == 409
    assert sent == []


async def test_resend_draft_409(client, test_db, app_row, monkeypatch, sent):
    platform = await _platform(test_db, app_row, monkeypatch)
    su = await _make_super_user(test_db, platform, "su@example.com")
    row = await _draft_row(test_db, app_row)
    assert client.post(f"{_base(app_row)}/{row.id}/resend", headers=_hdr(su, platform)).status_code == 409
    assert sent == []


async def test_audit_written_without_body(client, test_db, app_row, monkeypatch, sent):
    platform = await _platform(test_db, app_row, monkeypatch)
    su = await _make_super_user(test_db, platform, "su@example.com")
    h, base = _hdr(su, platform), _base(app_row)
    aid = client.post(base, json={"kind": "service", "title": "Secret title", "body": "Secret body"},
                      headers=h).json()["id"]
    client.patch(f"{base}/{aid}", json={"body": "Secret body two"}, headers=h)
    client.post(f"{base}/{aid}/publish", headers=h)
    client.post(f"{base}/{aid}/resend", headers=h)
    client.post(f"{base}/{aid}/withdraw", headers=h)
    logs = (await test_db.execute(select(AuditLog).where(AuditLog.action.like("announcement.%")))).scalars().all()
    assert sorted(x.action for x in logs) == sorted([
        "announcement.create", "announcement.edit", "announcement.publish",
        "announcement.resend", "announcement.withdraw"])
    for entry in logs:
        assert entry.resource_id == aid and str(entry.user_id) == str(su.id)
        assert "Secret" not in json.dumps(entry.details or {})


async def test_announcement_apps_super_only_and_minimal(client, test_db, app_row, monkeypatch, sent):
    platform = await _platform(test_db, app_row, monkeypatch)
    _, no_hook = await _platform_app(test_db)  # an app without a webhook is left out
    plain = await _user(test_db, platform, "plain@example.com", "member")
    su = await _make_super_user(test_db, platform, "su@example.com")
    assert client.get("/admin/platform/announcement-apps", headers=_hdr(plain, platform)).status_code == 403
    r = client.get("/admin/platform/announcement-apps", headers=_hdr(su, platform))
    assert r.status_code == 200, r.text
    assert r.json() == [{"id": str(app_row.id), "app_name": app_row.app_name, "host": "countpanda.com"}]

# ---------------------------------------------------------------------------
# Final review fix: a delivery outcome never overwrites a newer state
# ---------------------------------------------------------------------------
@respx.mock
async def test_outcome_dropped_when_withdrawn_during_publish_send(test_db, app_row, no_wait):
    row = await _published(test_db, app_row)

    def withdraw_meanwhile(request):
        row.status, row.withdrawn_at = "withdrawn", NOW  # the admin withdrew while the publish was in flight
        row.delivery_status = "sending"
        return httpx.Response(200, json={"accepted": str(row.id)})

    respx.post(HOOK_URL).mock(side_effect=withdraw_meanwhile)
    await svc.deliver(row.id, "announcement.published", session_factory=_factory(test_db))
    await test_db.refresh(row)
    assert row.status == "withdrawn" and row.delivery_status == "sending"


@respx.mock
async def test_stale_event_not_sent(test_db, app_row, no_wait):
    row = await _published(test_db, app_row)
    row.status, row.withdrawn_at, row.delivery_status = "withdrawn", NOW, "sending"
    await test_db.commit()
    route = respx.post(HOOK_URL).mock(return_value=httpx.Response(200, json={"accepted": str(row.id)}))
    await svc.deliver(row.id, "announcement.published", session_factory=_factory(test_db))
    await test_db.refresh(row)
    assert route.call_count == 0 and row.delivery_status == "sending"


async def test_routes_mark_sending_before_background(client, test_db, app_row, monkeypatch, sent):
    platform = await _platform(test_db, app_row, monkeypatch)
    su = await _make_super_user(test_db, platform, "su@example.com")
    row = await _draft_row(test_db, app_row)
    row.delivery_status = "delivered"
    await test_db.commit()
    h, base = _hdr(su, platform), _base(app_row)
    assert client.post(f"{base}/{row.id}/publish", headers=h).json()["delivery_status"] == "sending"
    assert client.post(f"{base}/{row.id}/withdraw", headers=h).json()["delivery_status"] == "sending"