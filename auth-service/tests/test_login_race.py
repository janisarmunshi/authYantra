"""A sign-in that checked the old password can't finish once a password change has landed: the password
path re-reads the password under the user's lock, and a two-step challenge is tied to the password it was
issued under."""
import pytest
from sqlalchemy import update

from models import RefreshToken, User
from services.rate_limiter import limiter
from services.user_service import UserService
from tests.test_app_role_catalog import _user, _world
from tests.test_auth import client, test_db  # noqa: F401  (fixtures)
from tests.test_security_batch2 import PASSWORD, _live_tokens, _login, mfa_user  # noqa: F401


@pytest.fixture(autouse=True)
def no_rate_limits():
    limiter.enabled = False
    yield
    limiter.enabled = True


def _password_change_lands_during_sign_in(monkeypatch, db):
    """Stand in for a password change that commits after the sign-in checked the old password."""
    real = UserService.lock_user

    async def change_then_lock(session, user_id):
        new_hash = await UserService.ahash_password("Brand-New-Pass99")
        await db.execute(update(User).where(User.id == user_id).values(password_hash=new_hash)
                         .execution_options(synchronize_session=False))
        await db.execute(update(RefreshToken).where(RefreshToken.user_id == user_id)
                         .values(is_revoked=True).execution_options(synchronize_session=False))
        await db.commit()
        monkeypatch.setattr(UserService, "lock_user", staticmethod(real))
        return await real(session, user_id)

    monkeypatch.setattr(UserService, "lock_user", staticmethod(change_then_lock))


async def test_a_sign_in_that_checked_the_old_password_is_refused(client, test_db, monkeypatch):
    org, _ = await _world(test_db)
    u = await _user(test_db, org, "lr1@example.com", "owner")
    _password_change_lands_during_sign_in(monkeypatch, test_db)
    r = _login(client, "lr1@example.com", PASSWORD)
    assert r.status_code == 401
    assert r.json()["detail"] == "Invalid email or password"
    assert await _live_tokens(test_db, u) == 0
    assert _login(client, "lr1@example.com", "Brand-New-Pass99").status_code == 200


async def test_a_plain_sign_in_takes_the_users_lock(client, test_db, monkeypatch):
    org, _ = await _world(test_db)
    u = await _user(test_db, org, "lr2@example.com", "owner")
    locked = []
    real = UserService.lock_user

    async def spy(session, user_id):
        locked.append(user_id)
        return await real(session, user_id)

    monkeypatch.setattr(UserService, "lock_user", staticmethod(spy))
    assert _login(client, "lr2@example.com", PASSWORD).status_code == 200
    assert locked == [u.id]


async def test_a_two_step_challenge_from_before_a_password_change_is_refused(client, test_db, mfa_user):
    token = _login(client, "mfa@example.com", PASSWORD).json()["mfa_token"]
    new_hash = await UserService.ahash_password("Brand-New-Pass99")
    await test_db.execute(update(User).where(User.id == mfa_user.id).values(password_hash=new_hash)
                          .execution_options(synchronize_session=False))
    await test_db.commit()
    r = client.post("/auth/mfa-challenge", params={"mfa_token": token, "code": "246810"})
    assert r.status_code == 401
    assert await _live_tokens(test_db, mfa_user) == 0


async def test_a_two_step_challenge_still_works(client, test_db, mfa_user):
    token = _login(client, "mfa@example.com", PASSWORD).json()["mfa_token"]
    r = client.post("/auth/mfa-challenge", params={"mfa_token": token, "code": "246810"})
    assert r.status_code == 200, r.text
    assert r.json()["access_token"]


async def test_the_challenge_token_does_not_carry_the_password_hash(client, test_db, mfa_user):
    from services.token_service import TokenService
    token = _login(client, "mfa@example.com", PASSWORD).json()["mfa_token"]
    payload = TokenService.verify_token(token)
    await test_db.refresh(mfa_user)
    assert mfa_user.password_hash not in str(payload)


async def test_a_plain_sign_in_still_records_when_it_happened(client, test_db):
    """As in production, nothing is written early (autoflush off): the re-check keeps the sign-in's changes."""
    org, _ = await _world(test_db)
    u = await _user(test_db, org, "lr3@example.com", "owner")
    test_db.sync_session.autoflush = False
    assert _login(client, "lr3@example.com", PASSWORD).status_code == 200
    await test_db.refresh(u)
    assert u.last_login_at is not None


async def test_a_stale_challenge_is_refused_before_the_code_is_looked_at(client, test_db, mfa_user):
    """Someone with the old password can't use an old challenge to lock the account or try codes."""
    from services.mfa_service import MfaService
    token = _login(client, "mfa@example.com", PASSWORD).json()["mfa_token"]
    new_hash = await UserService.ahash_password("Brand-New-Pass99")
    await test_db.execute(update(User).where(User.id == mfa_user.id).values(password_hash=new_hash)
                          .execution_options(synchronize_session=False))
    await test_db.commit()
    tried = []
    real = MfaService.verify_totp_code

    async def spy(db, user_id, code):
        tried.append(code)
        return await real(db, user_id, code)

    import pytest as _pytest  # noqa: F401
    MfaService.verify_totp_code = staticmethod(spy)
    try:
        for code in ("000000", "246810"):
            r = client.post("/auth/mfa-challenge", params={"mfa_token": token, "code": code})
            assert r.status_code == 401
            assert r.json()["detail"] == "Invalid or expired MFA token"
    finally:
        MfaService.verify_totp_code = staticmethod(real)
    assert tried == []
    await test_db.refresh(mfa_user)
    assert (mfa_user.failed_login_attempts or 0) == 0
