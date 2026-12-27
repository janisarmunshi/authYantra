"""Security batch 2 (audit 2026-12-27): sessions end on a password change, the lockout gives nothing away,
two-step codes can't be guessed, safe defaults, no internal error text, no silent 72-byte cut."""
import hashlib
from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

import routes.auth as auth_routes
from models import AuditLog, PasswordResetToken, RefreshToken, User
from services.rate_limiter import limiter
from services.token_service import TokenService
from services.webhook_service import WebhookService
from tests.test_app_role_catalog import _hdr, _user, _world
from tests.test_auth import client, test_db  # noqa: F401  (fixtures)

PASSWORD = "securepassword123"


@pytest.fixture(autouse=True)
def no_rate_limits():
    limiter.enabled = False
    yield
    limiter.enabled = True


@pytest.fixture
def events(monkeypatch):
    sent = []
    monkeypatch.setattr(WebhookService, "dispatch_app_event",
                        staticmethod(lambda targets, event, data: sent.append((event, data))))
    return sent


async def _sessions(db, user, app):
    """A console session (password sign-in) and an app session (OAuth), as refresh tokens."""
    raws = []
    for app_id in (None, app.id):
        raw = TokenService.create_refresh_token(user.id, None)
        db.add(RefreshToken(user_id=user.id, app_id=app_id, token_hash=TokenService.hash_token(raw),
                            expires_at=datetime.utcnow() + timedelta(days=7)))
        raws.append(raw)
    await db.commit()
    return raws


async def _live_tokens(db, user):
    rows = (await db.execute(select(RefreshToken).where(
        RefreshToken.user_id == user.id, RefreshToken.is_revoked == False))).scalars().all()  # noqa: E712
    return len(rows)


async def _actions(db, user):
    return {a.action for a in (await db.execute(select(AuditLog).where(AuditLog.user_id == user.id))).scalars()}


# --- Task 1: a password change or reset ends every session ------------------------------------------------

async def test_password_change_ends_every_session(client, test_db, events):
    org, app = await _world(test_db)
    u = await _user(test_db, org, "pc@example.com", "owner")
    console, _ = await _sessions(test_db, u, app)
    r = client.post("/auth/change-password", headers=_hdr(u, org),
                    json={"old_password": PASSWORD, "new_password": "Brand-New-Pass99"})
    assert r.status_code == 200, r.text
    assert await _live_tokens(test_db, u) == 0
    assert client.post("/auth/token/refresh", json={"refresh_token": console}).status_code == 401
    assert ("user.sessions_revoked", {"user_id": str(u.id)}) in events
    assert "user.password_changed" in await _actions(test_db, u)


async def test_password_reset_ends_every_session(client, test_db, events):
    org, app = await _world(test_db)
    u = await _user(test_db, org, "pr@example.com", "owner")
    await _sessions(test_db, u, app)
    raw = "reset-" + uuid4().hex
    test_db.add(PasswordResetToken(user_id=u.id, token_hash=hashlib.sha256(raw.encode()).hexdigest(),
                                   expires_at=datetime.utcnow() + timedelta(minutes=30)))
    await test_db.commit()
    r = client.post("/auth/reset-password", json={"token": raw, "new_password": "Brand-New-Pass99"})
    assert r.status_code == 200, r.text
    assert await _live_tokens(test_db, u) == 0
    assert ("user.sessions_revoked", {"user_id": str(u.id)}) in events
    assert "user.password_reset" in await _actions(test_db, u)
