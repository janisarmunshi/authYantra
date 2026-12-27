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


# --- Task 2: the lockout gives nothing away and sends one email -------------------------------------------

@pytest.fixture
def lock_emails(monkeypatch):
    sent = []

    async def fake(email, minutes):
        sent.append(email)

    monkeypatch.setattr(auth_routes, "send_account_locked_email", fake)
    return sent


def _login(client, email, password, **extra):
    return client.post("/auth/login", json={"email": email, "password": password, **extra})


async def test_locked_account_answers_the_same_to_any_password(client, test_db, lock_emails):
    org, _ = await _world(test_db)
    await _user(test_db, org, "lk@example.com", "owner")
    for _ in range(auth_routes.MAX_FAILED_ATTEMPTS):
        assert _login(client, "lk@example.com", "wrong-password").status_code == 401
    right = _login(client, "lk@example.com", PASSWORD)
    wrong = _login(client, "lk@example.com", "wrong-password")
    assert right.status_code == wrong.status_code == 423
    assert right.json() == wrong.json()


async def test_lock_email_is_sent_once_per_lock(client, test_db, lock_emails):
    org, _ = await _world(test_db)
    await _user(test_db, org, "once@example.com", "owner")
    for _ in range(auth_routes.MAX_FAILED_ATTEMPTS + 4):
        _login(client, "once@example.com", "wrong-password")
    assert lock_emails == ["once@example.com"]


async def test_lock_expires_and_counting_restarts(client, test_db, lock_emails):
    org, _ = await _world(test_db)
    u = await _user(test_db, org, "exp@example.com", "owner")
    for _ in range(auth_routes.MAX_FAILED_ATTEMPTS):
        _login(client, "exp@example.com", "wrong-password")
    u.locked_until = datetime.utcnow() - timedelta(seconds=1)
    await test_db.commit()
    assert _login(client, "exp@example.com", "wrong-password").status_code == 401  # a fresh count, not a new lock
    assert _login(client, "exp@example.com", PASSWORD).status_code == 200
    await test_db.refresh(u)
    assert u.failed_login_attempts == 0 and not u.is_locked


# --- Task 3: two-step codes can't be guessed -------------------------------------------------------------

@pytest.fixture
async def mfa_user(test_db, monkeypatch):
    from services.mfa_service import MfaService

    async def check(db, user_id, code):
        return code == "246810"

    monkeypatch.setattr(MfaService, "verify_totp_code", staticmethod(check))
    org, _ = await _world(test_db)
    u = await _user(test_db, org, "mfa@example.com", "owner")
    u.mfa_enabled = True
    await test_db.commit()
    return u


async def test_wrong_codes_lock_the_account_on_the_challenge_path(client, test_db, mfa_user, lock_emails):
    for _ in range(auth_routes.MAX_FAILED_ATTEMPTS):
        token = _login(client, "mfa@example.com", PASSWORD).json()["mfa_token"]  # a fresh challenge each time
        r = client.post("/auth/mfa-challenge", params={"mfa_token": token, "code": "000000"})
        assert r.status_code == 401
    token_attempt = _login(client, "mfa@example.com", PASSWORD)
    assert token_attempt.status_code == 423
    assert lock_emails == ["mfa@example.com"]


async def test_a_challenge_is_refused_once_locked_even_with_the_right_code(client, test_db, mfa_user, lock_emails):
    token = _login(client, "mfa@example.com", PASSWORD).json()["mfa_token"]
    for _ in range(auth_routes.MAX_FAILED_ATTEMPTS):
        client.post("/auth/mfa-challenge", params={"mfa_token": token, "code": "000000"})
    r = client.post("/auth/mfa-challenge", params={"mfa_token": token, "code": "246810"})
    assert r.status_code == 423


async def test_wrong_codes_count_on_the_login_path(client, test_db, mfa_user, lock_emails):
    for _ in range(auth_routes.MAX_FAILED_ATTEMPTS):
        assert _login(client, "mfa@example.com", PASSWORD, mfa_code="000000").status_code == 401
    assert _login(client, "mfa@example.com", PASSWORD, mfa_code="246810").status_code == 423


async def test_the_right_code_signs_in_and_clears_the_count(client, test_db, mfa_user, lock_emails):
    _login(client, "mfa@example.com", PASSWORD, mfa_code="000000")
    assert _login(client, "mfa@example.com", PASSWORD, mfa_code="246810").status_code == 200
    await test_db.refresh(mfa_user)
    assert mfa_user.failed_login_attempts == 0


def test_the_code_challenge_is_rate_limited():
    assert "routes.auth.mfa_challenge" in limiter._route_limits


# --- Task 4: safe defaults and no "account exists" hint at sign-in ----------------------------------------

def _settings(**values):
    from config import Settings

    return Settings(_env_file=None, **values)


def test_production_refuses_built_in_keys():
    from config import check_production_secrets

    strong = {"ENCRYPTION_KEY": "k" * 44, "JWT_SECRET_KEY": "s" * 48}
    with pytest.raises(RuntimeError, match="ENCRYPTION_KEY"):
        check_production_secrets(_settings(ENV="production", JWT_SECRET_KEY="s" * 48))
    with pytest.raises(RuntimeError, match="JWT"):
        check_production_secrets(_settings(ENV="production", ENCRYPTION_KEY="k" * 44))
    check_production_secrets(_settings(ENV="production", **strong))  # its own keys: starts
    check_production_secrets(_settings(ENV="development"))  # a developer's machine: starts


def test_a_missing_settings_file_means_production():
    assert _settings().ENV == "production"


async def test_sso_only_account_gets_the_ordinary_sign_in_error(client, test_db):
    org, _ = await _world(test_db)
    u = await _user(test_db, org, "sso@example.com", "owner")
    u.password_hash = None
    await test_db.commit()
    r = client.post("/auth/login", json={"email": "sso@example.com", "password": "anything-at-all"})
    nobody = client.post("/auth/login", json={"email": "nobody@example.com", "password": "anything-at-all"})
    assert r.status_code == nobody.status_code == 401
    assert r.json() == nobody.json() == {"detail": "Invalid email or password"}


# --- Task 5: no internal error text, no silent 72-byte cut ------------------------------------------------

async def test_errors_do_not_echo_internal_text(client, test_db, monkeypatch):
    from services.user_service import UserService

    async def broken(password):
        raise RuntimeError("connection to server at 10.0.0.5 failed: internal-detail-xyz")

    monkeypatch.setattr(UserService, "ahash_password", staticmethod(broken))
    r = client.post("/auth/register", json={"email": "err@example.com", "password": "Good-Pass-123"})
    assert r.status_code >= 400
    assert "internal-detail-xyz" not in r.text and "10.0.0.5" not in r.text


def test_no_route_or_service_puts_exception_text_in_a_message():
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[1]
    leaks = []
    for path in [*root.glob("routes/*.py"), *root.glob("services/*.py")]:
        if path.name == "webhook_service.py":  # delivery errors about the org's own endpoint, shown to its admin
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"\{str\((e|exc)\)\}", line):
                leaks.append(f"{path.name}:{n}")
    assert leaks == []


LONG = "Aa1!" + "x" * 69  # 73 bytes: bcrypt would silently ignore the end
LONG_ACCENTED = "Aa1!" + "é" * 35  # 39 characters but 74 bytes


async def test_passwords_longer_than_72_bytes_are_refused(client, test_db):
    org, _ = await _world(test_db)
    u = await _user(test_db, org, "long@example.com", "owner")
    for pw in (LONG, LONG_ACCENTED):
        r = client.post("/auth/register", json={"email": "new@example.com", "password": pw})
        assert r.status_code == 422 and "72" in r.text
        r = client.post("/auth/change-password", headers=_hdr(u, org), json={"old_password": PASSWORD, "new_password": pw})
        assert r.status_code == 422 and "72" in r.text
        r = client.post("/auth/reset-password", json={"token": "t", "new_password": pw})
        assert r.status_code == 422 and "72" in r.text
    ok = "Aa1!" + "x" * 68  # exactly 72 bytes is fine
    r = client.post("/auth/change-password", headers=_hdr(u, org), json={"old_password": PASSWORD, "new_password": ok})
    assert r.status_code == 200, r.text


# --- final review fixes ---------------------------------------------------------------------------------

def test_built_in_jwt_secret_is_refused_even_with_rs256_keys():
    """The HS256 fallback in token_service still checks JWT_SECRET_KEY, so it must never be the public default."""
    from config import check_production_secrets

    with pytest.raises(RuntimeError, match="JWT"):
        check_production_secrets(_settings(ENV="production", ENCRYPTION_KEY="k" * 44, JWT_PRIVATE_KEY_B64="cHJpdmF0ZQ=="))


async def test_an_email_with_capitals_is_locked_like_any_other(client, test_db, lock_emails):
    org, _ = await _world(test_db)
    await _user(test_db, org, "Alice.Case@example.com", "owner")
    for _ in range(auth_routes.MAX_FAILED_ATTEMPTS):
        assert _login(client, "Alice.Case@example.com", "wrong-password").status_code == 401
    assert _login(client, "Alice.Case@example.com", PASSWORD).status_code == 423


async def test_the_count_goes_up_in_the_database_not_from_a_stale_copy(client, test_db, lock_emails):
    """Parallel wrong guesses each read the old count; the increment must happen in the database."""
    from sqlalchemy import update

    org, _ = await _world(test_db)
    u = await _user(test_db, org, "race@example.com", "owner")
    await test_db.execute(update(User).where(User.id == u.id).values(failed_login_attempts=auth_routes.MAX_FAILED_ATTEMPTS - 1)
                          .execution_options(synchronize_session=False))
    assert u.failed_login_attempts == 0  # this request's copy is stale, as in a parallel request
    await auth_routes._count_failure(test_db, u, "invalid_credentials", None, None)
    row = (await test_db.execute(select(User.failed_login_attempts, User.is_locked).where(User.id == u.id))).one()
    assert row.failed_login_attempts == auth_routes.MAX_FAILED_ATTEMPTS and row.is_locked
    assert lock_emails == ["race@example.com"]
    await auth_routes._count_failure(test_db, u, "invalid_credentials", None, None)  # another request crossing too
    assert lock_emails == ["race@example.com"]  # the email goes once


async def test_a_password_reset_lifts_the_lock(client, test_db, lock_emails, events):
    org, _ = await _world(test_db)
    u = await _user(test_db, org, "rl@example.com", "owner")
    for _ in range(auth_routes.MAX_FAILED_ATTEMPTS):
        _login(client, "rl@example.com", "wrong-password")
    raw = "reset-" + uuid4().hex
    test_db.add(PasswordResetToken(user_id=u.id, token_hash=hashlib.sha256(raw.encode()).hexdigest(),
                                   expires_at=datetime.utcnow() + timedelta(minutes=30)))
    await test_db.commit()
    assert client.post("/auth/reset-password", json={"token": raw, "new_password": "Brand-New-Pass99"}).status_code == 200
    assert _login(client, "rl@example.com", "Brand-New-Pass99").status_code == 200


# --- deferred round: refresh racing a password change, sign-in timing, one notice per app -----------------

def _password_change_lands_while_refresh_waits(monkeypatch, db):
    """Stand in for a password change that commits while a refresh waits for the user's lock."""
    from sqlalchemy import update
    from services.user_service import UserService

    real = UserService.lock_user

    async def lock_then_revoked(session, user_id):
        await db.execute(update(RefreshToken).where(RefreshToken.user_id == user_id)
                         .values(is_revoked=True).execution_options(synchronize_session=False))
        await db.commit()
        return await real(session, user_id)

    monkeypatch.setattr(UserService, "lock_user", staticmethod(lock_then_revoked))


async def test_a_console_refresh_that_waited_for_a_password_change_is_refused(client, test_db, monkeypatch):
    org, app = await _world(test_db)
    u = await _user(test_db, org, "race1@example.com", "owner")
    console, _ = await _sessions(test_db, u, app)
    _password_change_lands_while_refresh_waits(monkeypatch, test_db)
    assert client.post("/auth/token/refresh", json={"refresh_token": console}).status_code == 401
    assert await _live_tokens(test_db, u) == 0


async def test_an_app_refresh_that_waited_for_a_password_change_is_refused(client, test_db, monkeypatch):
    from tests.test_app_role_catalog import _code_flow
    org, app = await _world(test_db)
    u = await _user(test_db, org, "race2@example.com", "owner")
    r = await _code_flow(client, test_db, org, u, app)
    assert r.status_code == 200, r.text
    _password_change_lands_while_refresh_waits(monkeypatch, test_db)
    r2 = client.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": r.json()["refresh_token"],
                                           "client_id": app.client_id})
    assert r2.status_code == 400
    assert await _live_tokens(test_db, u) == 0


async def test_a_password_change_takes_the_users_lock(client, test_db, monkeypatch, events):
    from services.user_service import UserService
    org, app = await _world(test_db)
    u = await _user(test_db, org, "race3@example.com", "owner")
    locked = []
    real = UserService.lock_user

    async def spy(session, user_id):
        locked.append(user_id)
        return await real(session, user_id)

    monkeypatch.setattr(UserService, "lock_user", staticmethod(spy))
    r = client.post("/auth/change-password", headers=_hdr(u, org),
                    json={"old_password": PASSWORD, "new_password": "Brand-New-Pass99"})
    assert r.status_code == 200, r.text
    assert locked == [u.id]


async def test_an_unknown_email_costs_one_password_check_like_a_real_one(client, test_db, monkeypatch):
    from services.user_service import UserService
    checks = []
    real = UserService.averify_password

    async def counting(plain, hashed):
        checks.append(1)
        return await real(plain, hashed)

    monkeypatch.setattr(UserService, "averify_password", staticmethod(counting))
    assert _login(client, "nobody-at-all@example.com", "wrong-password").status_code == 401
    assert len(checks) == 1


async def test_each_app_hears_once_when_a_user_is_in_several_of_its_organisations(test_db, monkeypatch):
    from models import Organization, UserOrganization
    org, app = await _world(test_db)
    u = await _user(test_db, org, "multi@example.com", "owner")
    second = Organization(id=uuid4(), name="Second")
    test_db.add(second)
    await test_db.commit()
    test_db.add(UserOrganization(user_id=u.id, org_id=second.id, is_active=True))
    await test_db.commit()

    async def same_app(db, org_id):
        return [(app.id, "https://example.com/hook", "secret")]

    monkeypatch.setattr(WebhookService, "resolve_app_targets", staticmethod(same_app))
    assert await WebhookService.resolve_user_targets(test_db, u.id) == [(app.id, "https://example.com/hook", "secret")]


# --- review fix: an access token from before a password change cannot start a new session ----------------

def _sessions_ended(db_user, seconds_from_now):
    db_user.sessions_ended_at = (datetime.utcnow() + timedelta(seconds=seconds_from_now)).replace(microsecond=0)


async def test_a_password_change_records_when_sessions_ended(client, test_db, events):
    org, app = await _world(test_db)
    u = await _user(test_db, org, "ended@example.com", "owner")
    r = client.post("/auth/change-password", headers=_hdr(u, org),
                    json={"old_password": PASSWORD, "new_password": "Brand-New-Pass99"})
    assert r.status_code == 200, r.text
    await test_db.refresh(u)
    assert u.sessions_ended_at is not None


async def test_sign_out_everywhere_records_when_sessions_ended(client, test_db):
    org, app = await _world(test_db)
    u = await _user(test_db, org, "ended2@example.com", "owner")
    assert client.post("/auth/logout-all", headers=_hdr(u, org)).status_code == 200
    await test_db.refresh(u)
    assert u.sessions_ended_at is not None


async def test_an_access_token_from_before_the_end_starts_no_new_session(client, test_db):
    org, app = await _world(test_db)
    u = await _user(test_db, org, "old-token@example.com", "owner")
    old = _hdr(u, org)
    _sessions_ended(u, 5)  # sessions ended after this token was made
    await test_db.commit()
    assert client.post(f"/auth/switch-org/{org.id}", headers=old).status_code == 401
    assert client.post(f"/auth/switch-org/{org.id}?client_id={app.client_id}", headers=old).status_code == 401
    assert client.post("/orgs", json={"name": "Escape"}, headers=old).status_code == 401
    assert client.get("/auth/me", headers=old).status_code == 401
    r = client.get("/oauth/authorize", headers=old, follow_redirects=False, params={
        "client_id": app.client_id, "redirect_uri": "https://app.example.com/cb", "response_type": "code",
        "code_challenge": "x" * 43, "code_challenge_method": "S256"})
    assert r.status_code == 401


async def test_an_access_token_from_after_the_end_still_works(client, test_db):
    org, app = await _world(test_db)
    u = await _user(test_db, org, "new-token@example.com", "owner")
    _sessions_ended(u, -5)
    await test_db.commit()
    fresh = _hdr(u, org)
    assert client.get("/auth/me", headers=fresh).status_code == 200
    assert client.post(f"/auth/switch-org/{org.id}", headers=fresh).status_code == 200
