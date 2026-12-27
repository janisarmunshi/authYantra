# authYantra security batch 2 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** close the authYantra findings of the 2026-12-27 security audit.
**Architecture:** small changes in routes/auth.py, services/user_service.py, services/mfa_service.py, config.py,
schemas.py and the routes that echo exception text; package upgrades in requirements.txt; repo clean-up.
**Tech stack:** FastAPI, SQLAlchemy async, passlib/bcrypt, python-jose, slowapi; tests on in-memory SQLite.
**Spec:** the audit summary (CountPanda conversation 2026-12-27), items 4–7, the medium "default secrets /
account exists" item and the low items "internal error text", "passwords over 72 characters", "committed venv".

## Global constraints
- Never touch the user's untracked files: `*.pptx`, `auth-service/scripts/update_worthwise_client.py`, `nginx/`.
- Every behaviour change gets a test that fails first; full suite green at the end (baseline 221 passed).
- No secrets printed; no `.env` copies in backups; deploy only on the user's yes.
- Messages stay plain and say what to do; the same wording for "wrong password" and "no such account".

## Review focus
1. A locked account answers exactly the same to a right and a wrong password (status and body).
2. A two-step code can't be guessed: wrong codes count toward the lockout on both the login and the challenge path.
3. Password change/reset revokes every refresh token (password and OAuth sessions) and tells apps (user.sessions_revoked).
4. The service refuses to start in production with the built-in JWT or encryption key.
5. Package upgrades don't change token format: tokens issued before still verify after.

## Already fine (checked 2026-12-27; no change)
- Sign-in rate limits see real visitor addresses: uvicorn trusts nginx's X-Forwarded-For from 127.0.0.1; the
  last 30 days of sign-ins came from 16 addresses, none 127.0.0.1.

### Task 1: a password change or reset ends every session
- Test `tests/test_security_batch2.py::test_password_change_ends_every_session` and
  `::test_password_reset_ends_every_session`: a user with a password refresh token and an OAuth refresh token;
  after change/reset both are revoked, `/auth/token/refresh` gives 401, and `WebhookService.dispatch_app_event`
  is called with `"user.sessions_revoked"` and the user's id; the audit log has `user.password_changed` /
  `user.password_reset`.
- Code: `services/user_service.py::UserService.update_password` revokes the user's refresh tokens in the same
  commit; the two routes resolve targets before and dispatch after the commit (as account_deletion does).
- Console: after "change password" succeeds, the console signs out with "Password changed. Sign in again with
  your new password." (the session it used is revoked too).

### Task 2: the lockout gives nothing away and sends one email
- Tests: `test_locked_account_answers_the_same_to_any_password` (423, identical body for right and wrong
  password); `test_lock_email_is_sent_once_per_lock` (wrong tries 5..9 send exactly one email);
  `test_lock_expires_and_counting_restarts`.
- Code: `login` loads the user by email first; if locked and not expired → 423 before any password check, no
  counting, no email; the email is sent only when the count reaches the limit (the lock begins).

### Task 3: two-step codes can't be guessed
- Tests: `test_wrong_codes_lock_the_account_on_the_challenge_path` (5 wrong codes on /auth/mfa-challenge → 423,
  even with the right code next); `test_wrong_codes_count_on_the_login_path`; `test_challenge_is_rate_limited`
  (decorator present: `@limiter.limit("5/minute")`).
- Code: a helper `_count_failure(db, user)` shared by the password and code paths; `/auth/mfa-challenge` checks
  the lock first and gets the 5/minute limit.

### Task 4: safe defaults and no "account exists" hint at sign-in
- Tests: `test_production_refuses_built_in_keys` (DEBUG false + default ENCRYPTION_KEY, or default
  JWT_SECRET_KEY without RS256 keys → `config.check_production_secrets` raises); `test_sso_only_account_gets_the_
  ordinary_sign_in_error` ("Invalid email or password").
- Code: `config.check_production_secrets(settings)` called at app start-up (main.py lifespan/startup).
- Ruling: sign-up keeps "Email already registered" — a person must be told to sign in instead; sign-up is
  limited to 10/minute per address, which makes harvesting slow — cost if wrong: emails can still be probed slowly.

### Task 5: no internal error text, no silent 72-character cut
- Tests: `test_errors_do_not_echo_internal_text` (a route whose service raises returns a fixed message, not the
  exception text); `test_passwords_longer_than_72_bytes_are_refused` on register, change, reset and accept-invite.
- Code: replace `{str(e)}` in HTTP details (routes/organizations.py, routes/roles.py, services/*) with fixed
  messages and log the exception; a shared validator `_bcrypt_safe(v)` (≤72 UTF-8 bytes) on every new-password field.

### Task 6: packages without known holes
- Upgrade: python-jose 3.5.0, python-multipart, cryptography, Pillow, aiosmtplib, jinja2, and fastapi/starlette
  to versions without the 2024–2026 advisories; full suite; a token made before the upgrade still verifies.
- Deploy: install into the server venv after a backup of `pip freeze`.

### Task 7: repo clean-up
- `git rm -r --cached envAuth` (files stay on disk); root `.gitignore` for envAuth/, __pycache__/, tmpclaude-*.

### Left to the server script (item 5 of the agreed order)
- Security headers for auth.marketyantra.com pages are set in nginx with the CountPanda ones.
