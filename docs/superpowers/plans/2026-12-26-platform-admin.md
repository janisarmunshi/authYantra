# Platform Admin Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Org admins can no longer delete or block whole accounts; the platform super user gets a Platform section (all organizations, all users, drill-down, block/unblock/delete-with-waiting-period/restore).

**Architecture:** Server guards tighten on the two dangerous routes; new super-user-only `/admin/...` endpoints (in `routes/admin.py`) reuse `services/account_deletion.py` for the waiting period. The console learns `super_user` from `/auth/console-access` and shows four new pages under `/platform/...`.

**Tech Stack:** FastAPI, async SQLAlchemy, pytest (asyncio auto); React 19 + TS, react-query, react-router, vitest + testing-library.

**Spec:** `docs/superpowers/specs/2026-12-26-platform-admin-design.md`

## Global Constraints

- Every new `/admin/...` endpoint checks `AuthService.is_super_user(db, user_id)` itself; 403 `"Super-admin access required"` otherwise. Hiding the menu is not the protection.
- Deletion is the waiting period only: `account_deletion.GRACE_DAYS` (7); no "erase now".
- Admin deletion email must not say the person asked for it.
- No migration; no new libraries.
- Audit every platform action with the super user as actor (`AuditService.log(..., user_id=<super user>, resource_type="user", resource_id=<target>)`).
- Self-deletion (`POST /auth/me/deletion`) behaviour and its tests stay unchanged.
- Console copy: plain words, sentence case, existing console style.
- Run server tests from `auth-service/` with `.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider`; UI from `ui/` with `npx vitest run` (PowerShell) and `npx tsc -b --noEmit`.

## Review Focus

1. A super user whose token is for a non-platform org (their personal org) must still pass every super-user check → Task 2 test `test_super_user_signed_in_elsewhere_still_sees_platform`.
2. An org owner calling each new `/admin/...` endpoint gets 403 → Task 2 and Task 3 tests.
3. Deleting a user already pending → 409; restoring a user not pending → 409 → Task 3 tests.
4. A blocked user who is restored (or keeps via link) stays blocked and cannot sign in → Task 3 test `test_restore_keeps_block`.
5. One-person organizations hidden by default, shown with the toggle; the platform org is labelled → Task 4 UI test.

---

### Task 1: Close the two holes

**Files:**
- Modify: `auth-service/routes/roles.py` (`delete_user`, ~line 685)
- Modify: `auth-service/routes/organizations.py` (`block_user` ~475, `unblock_user` ~530)
- Test: `auth-service/tests/test_platform_admin_guards.py`

**Interfaces:**
- Produces: `DELETE /users/{org_id}/{user_id}` removes only the membership; org-scoped block/unblock require super user.

- [ ] **Step 1: Write the failing tests** (helpers from `tests.test_app_role_catalog`: `_world`, `_user`, `_hdr`, `_make_super_user`; platform org via `monkeypatch.setattr(get_settings(), "PLATFORM_ORG_ID", str(home.id))`)

```python
async def test_org_admin_delete_removes_membership_only(client, test_db):
    org, _ = await _world(test_db)
    owner = await _user(test_db, org, "o@example.com", "owner")
    member = await _user(test_db, org, "m@example.com", "editor")
    other = Organization(id=uuid4(), name="Elsewhere"); test_db.add(other); await test_db.commit()
    test_db.add(UserOrganization(user_id=member.id, org_id=other.id, role="owner")); await test_db.commit()
    r = client.delete(f"/users/{org.id}/{member.id}", headers=_hdr(owner, org))
    assert r.status_code == 200
    # account and other membership survive
    assert (await test_db.get(User, member.id)) is not None
    assert await _membership(test_db, member, other) is not None
    assert await _membership(test_db, member, org) is None

async def test_org_admin_cannot_block_or_unblock(client, test_db):  # both 403; target unchanged
async def test_super_user_can_still_block_via_org_route(client, test_db, monkeypatch):  # 200, is_blocked True
```

- [ ] **Step 2: Run** `pytest tests/test_platform_admin_guards.py` — Expected: FAIL (user row deleted; 200 on block).
- [ ] **Step 3: Implement** — `delete_user` passes `delete_user=False`; docstring "Remove a user from an organization (the account stays)". `block_user`/`unblock_user`: replace `_assert_org_admin` with a super-user check (403 `"Super-admin access required"`).
- [ ] **Step 4: Run** the new file plus `tests/test_member_removal.py tests/test_last_owner.py` — Expected: PASS.
- [ ] **Step 5: Commit** `fix(admin): org admins cannot delete or block whole accounts`

### Task 2: Platform read side

**Files:**
- Modify: `auth-service/routes/admin.py` (`list_all_users`, `list_all_organizations`; add `get_user_detail`)
- Modify: `auth-service/routes/auth.py` (`console_access`)
- Modify: `auth-service/services/account_deletion.py` (add `orgs_erased_with(db, user_id) -> list[str]`)
- Test: `auth-service/tests/test_platform_admin_read.py`

**Interfaces:**
- Produces: `GET /admin/users/{user_id}` → `{id, email, username, display_name, is_active, is_locked, is_blocked, blocked_reason, blocked_at, blocked_by, mfa_enabled, last_login_at, created_at, deletion_requested_at, erase_on, is_super_user, erased_with_account: [org name], memberships: [{org_id, org_name, role, is_active, is_default}]}`; `GET /admin/users?deletion_pending=` + each row adds `deletion_requested_at`, `org_count`; "inactive" filter (`is_active=false`) excludes pending deletions; `GET /admin/orgs` rows add `member_count` (active members) and `is_platform`; `GET /auth/console-access` adds `super_user: bool`.
- `orgs_erased_with` returns names of organizations where the person is the only active member (the same set `purge_due` deletes).

- [ ] **Step 1: Write the failing tests**: `test_user_detail_lists_memberships_and_status` (two orgs with roles; blocked fields; `erased_with_account == ["Just me"]`), `test_users_filters_combine` (`deletion_pending=true` returns only the pending user; `is_active=false` excludes them), `test_orgs_have_member_count_and_platform_flag`, `test_console_access_says_super_user` (True for super user, False for an org owner), `test_org_owner_gets_403_on_admin_reads` (each of the three GETs), `test_super_user_signed_in_elsewhere_still_sees_platform` (token for the super user's personal org).
- [ ] **Step 2: Run** — Expected: FAIL (404 / missing keys).
- [ ] **Step 3: Implement** as in Interfaces; `erase_on = deletion_requested_at + timedelta(days=GRACE_DAYS)` or null; `blocked_by` = email of `blocked_by_id` user if present; `is_platform = str(org.id) == settings.PLATFORM_ORG_ID`.
- [ ] **Step 4: Run** the file plus `tests/test_console_access.py tests/test_account_deletion.py` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(admin): user detail, filters and counts for the platform pages`

### Task 3: Platform actions

**Files:**
- Modify: `auth-service/services/account_deletion.py` (split `request` into `close_account`)
- Modify: `auth-service/routes/admin.py` (block, unblock, deletion, restore)
- Modify: `auth-service/routes/organizations.py` (platform org guard in `update_membership`, `remove_member`)
- Test: `auth-service/tests/test_platform_admin_actions.py`

**Interfaces:**
- Consumes: `orgs_to_hand_over`, `orgs_erased_with` (Task 2).
- Produces: `account_deletion.close_account(db, user, *, by_admin: bool = False, reason: str | None = None) -> datetime` (the existing `request` becomes `close_account(db, user)`; self wording unchanged); `account_deletion.restore(db, user) -> None`.
- Endpoints (all super user only): `POST /admin/users/{id}/block {reason}` (reason required, 1–500 chars), `POST /admin/users/{id}/unblock`, `POST /admin/users/{id}/deletion {reason}` → `{erase_on, grace_days, erased_with_account}`, `POST /admin/users/{id}/restore`.

- [ ] **Step 1: Write the failing tests**:
  - `test_block_and_unblock` (tokens revoked, `user.blocked` webhook, audit with `org_id` None)
  - `test_admin_deletion_closes_and_emails_admin_wording` (is_active False; mail text contains "An administrator" and the erase date and `/account/keep?token=`; does not contain "as you asked"; audit `details.by_admin` True)
  - `test_admin_deletion_refusals`: self → 400; another super user → 409; only owner of a shared org → 409 `{"code": "hand_over_first", ...}`; already pending → 409
  - `test_restore_reopens_account` and `test_restore_not_pending_is_409`
  - `test_restore_keeps_block` (blocked + deleted + restored → still `is_blocked`; `/auth/login` refused)
  - `test_platform_org_super_user_cannot_be_removed_or_demoted` (409 on PATCH role, PATCH is_active False, DELETE member in the platform org)
  - `test_org_owner_gets_403_on_admin_actions` (all four)
  - existing `tests/test_account_deletion.py` passes unchanged
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement.** Admin email copy (exact):

```
An administrator has closed your account. It will be erased on {erase_on:%d %b %Y}.

If you think this is a mistake, keep your account with this link (valid until then):
{link}
```
  Subject: `"Your account has been closed"`. `restore` clears `deletion_requested_at`, `deletion_token_hash`, sets `is_active=True`, audits `user.deletion_cancelled` with `details.by_admin`.
- [ ] **Step 4: Run** the file plus the whole server suite — Expected: PASS.
- [ ] **Step 5: Commit** `feat(admin): block, unblock, delete with waiting period, restore`

### Task 4: Platform section and organizations pages

**Files:**
- Create: `ui/src/api/platform.ts`
- Modify: `ui/src/components/ConsoleGate.tsx` (provide super-user flag), `ui/src/api/auth.ts` (`consoleAccess` type adds `super_user?: boolean`)
- Modify: `ui/src/components/layout/Sidebar.tsx`, `ui/src/App.tsx`
- Create: `ui/src/pages/platform/PlatformOrganizationsPage.tsx`, `ui/src/pages/platform/PlatformOrganizationDetailPage.tsx`
- Test: `ui/src/pages/platform/__tests__/platformOrgs.test.tsx`, add a case to `ui/src/components/__tests__/consoleGate.test.tsx`

**Interfaces:**
- Produces: `usePlatformAccess(): boolean` exported from `ConsoleGate.tsx` (React context set from `consoleAccess().super_user`); `platformApi` with `orgs(params)`, `orgDetail(orgId)`, `users(params)`, `user(id)`, `block(id, reason)`, `unblock(id)`, `deleteAccount(id, reason)`, `restore(id)`.
- Routes `/platform/organizations`, `/platform/organizations/:orgId`; Sidebar group heading "Platform" with "All organizations" and "All users", only when `usePlatformAccess()`.

- [ ] **Step 1: Write the failing tests**: Platform links absent for a non-super user and present for a super user; organizations page hides `member_count <= 1` orgs until "Hide one-person organizations" is unticked; the platform org shows a "Platform" label; detail page lists members with role and links each to `/platform/users/:id`; role change / deactivate / remove call the existing `organizationsApi.updateMember` / `removeMember`.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement**; non-super users on these routes see "This page is for the platform administrator."
- [ ] **Step 4: Run** all UI tests and `tsc` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(console): Platform section with all organizations`

### Task 5: Users pages

**Files:**
- Create: `ui/src/pages/platform/PlatformUsersPage.tsx`, `ui/src/pages/platform/PlatformUserDetailPage.tsx`
- Modify: `ui/src/App.tsx`
- Test: `ui/src/pages/platform/__tests__/platformUsers.test.tsx`

**Interfaces:**
- Consumes: `platformApi`, `usePlatformAccess` (Task 4).

- [ ] **Step 1: Write the failing tests**: email search and filter checkboxes (Blocked, Locked, Deletion pending, Inactive) pass the matching query params; detail shows each membership (org name, role, active); Block requires a reason before calling `platformApi.block`; Delete account confirmation shows the erase date ("in 7 days") and names `erased_with_account`; a 409 `hand_over_first` shows the organizations to hand over; a pending deletion shows the erase date and a "Restore account" button that calls `platformApi.restore`.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** all UI tests, `tsc`, `npm run build` — Expected: PASS; bundle has no `localhost` API address (same three harmless mentions as before).
- [ ] **Step 5: Commit** `feat(console): all users with block, delete and restore` (built `auth-service/static` committed with it).

### Task 6: Whole-branch checks

- [ ] Full server suite and UI suite green; final whole-branch review (privacy/security focus: every `/admin` route guarded, org admins cannot reach account-wide actions); one fix pass; report. Merge/deploy/push only on the user's word.
