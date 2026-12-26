# Platform admin: safe account actions and a Platform section for the super user

Date: 2026-12-26. Repo: authYantra (auth-service + ui).

## Why

The owner of authYantra (the platform super user) needs to see and control everything from the console:
every organization, every user with their roles, drill into either, and block, unblock or delete an account.
Organization admins (for example a CountPanda household owner) must manage only their own members and never
anyone's whole account.

Reading the code on 2026-12-26 showed the opposite in two places:

1. `DELETE /users/{org_id}/{user_id}` (routes/roles.py) is allowed for any org owner/admin and calls
   `UserService.remove_user_from_org(..., delete_user=True)`, which deletes the person's entire account row,
   including their other organizations and other apps. The console does not call it, but any admin token can.
2. `POST /orgs/{org_id}/users/{user_id}/block` sets the account-wide `User.is_blocked` (and revokes every
   token) for any org admin of any org the person belongs to. `.../unblock` has no membership check at all, so
   any org admin can lift any block, including one the super user placed.

The server already has super-user-only lists (`GET /admin/orgs`, `GET /admin/users`, `GET /admin/stats`) and
an org snapshot (`GET /admin/orgs/{org_id}/detail`), but the console never shows them: the Organizations and
Dashboard pages list only the signed-in person's own organizations (`/auth/my-orgs`), even for the super user.

## Goals

- Close both holes: deleting an account and blocking/unblocking an account become super-user only.
  Org admins keep what is safe and already exists: remove a member from their organization, deactivate or
  reactivate a member there, change their role.
- A **Platform** section in the console, shown only to the super user:
  - **All organizations**: search, list (name, slug, members, active), drill into one.
  - **Organization detail**: members with role and status, apps, invites, recent activity; change a member's
    role, deactivate/reactivate, remove from the organization.
  - **All users**: search by email; filters blocked / locked / deletion pending / inactive; list.
  - **User detail**: profile (email, name, created, last sign-in, MFA), every organization they belong to with
    their role, status (blocked with reason/by/when, locked, deletion pending with erase date), and actions
    **Block** (reason required), **Unblock**, **Delete account**.
- **Delete account uses the existing waiting period** (the user chose this, 2026-12-26): the account closes at
  once (signed out everywhere, no sign-in, apps told `user.sessions_revoked`), the person is emailed a
  "keep my account" link valid for `GRACE_DAYS` (7), and it is anonymised by the existing `purge_due` after that.
- Every platform action is written to the audit log with the super user as the actor.

## Non-goals

- No "erase now". The waiting period is the only path.
- No editing a person's email, name or password from the console (my call; not asked for, and email changes
  have their own verification concerns).
- No bulk actions, no CSV export of users.
- No change to how org admins see their own organization's pages, beyond losing the two dangerous actions.
- Signing in as another user ("impersonation") is out.

## Anti-goals (would make this a failure even if it works)

- An org admin, or anyone who is not the platform super user, seeing any Platform page or calling any
  Platform endpoint successfully. The UI hiding the menu is not the protection; every endpoint checks.
- An org admin deleting or blocking someone's whole account by any route.
- A delete from the console that cannot be undone during the waiting period (the person's link and the super
  user's Restore both undo it).

## Approaches considered

- **A. Separate Platform section (chosen).** New pages and `/admin/...` endpoints used only by the super user;
  existing org pages unchanged. Keeps "my organization" and "the whole platform" apart, so a missed check on an
  org page cannot widen what an owner sees.
- **B. Widen the existing Organizations/Users pages for the super user.** Less UI, but every page and endpoint
  branches on "is super user", and one missed branch is the kind of leak being closed. Rejected.
- For deletion: **immediate erase** and **both (waiting period + erase now)** were offered; the user chose the
  waiting period only.

## Server changes (auth-service)

1. **`DELETE /users/{org_id}/{user_id}`** (routes/roles.py): removes the person from that organization only
   (`delete_user=False`) for everyone, super user included. Account deletion has its own endpoint (5).
   Keep the last-owner protection and "cannot remove yourself" as today.
2. **Org-scoped block/unblock** (`POST /orgs/{org_id}/users/{user_id}/block|unblock`): super user only; org
   admins get 403. (No console page calls them today.) The platform pages use the new endpoints in (4).
3. **`GET /admin/users/{user_id}`** (super user only): profile fields as in `GET /admin/users`, plus
   `blocked_reason`, `blocked_at`, `blocked_by` (email of the blocker if still present), `deletion_requested_at`,
   `erase_on`, `is_super_user`, `erased_with_account` (see below), and `memberships`: list of `{org_id, org_name, role, is_active, is_default}`.
4. **`POST /admin/users/{user_id}/block`** `{reason}` and **`POST /admin/users/{user_id}/unblock`** (super user
   only). Same effect as today's block (set fields, revoke all refresh tokens, webhook `user.blocked`) and
   unblock. Audit `user.blocked` / `user.unblocked` with `org_id` null and the super user as actor.
5. **`POST /admin/users/{user_id}/deletion`** `{reason}` (super user only):
   - refuses deleting yourself (400) and deleting another platform super user (409, "remove their super_user
     role first") — my call, so the platform can never lose its last owner by accident;
   - refuses, like self-deletion, while the person is the only active owner of organizations other people use:
     409 `{code: "hand_over_first", organizations: [...]}` — the super user hands those over (role change in
     the organization detail) and tries again;
   - otherwise runs the same steps as `account_deletion.request` but with admin wording in the email:
     "An administrator has closed your CountPanda/authYantra account… It will be erased on <date>. If you think
     this is a mistake, keep your account with this link…" (exact copy left to the builder; must not claim the
     person asked for it). Factor the shared steps so self-deletion is unchanged;
   - returns `{erase_on, grace_days}`; audit `user.deletion_requested` with `details.by_admin = true` and reason.
   - Already pending → 409 "already closed, erased on <date>".
6. **`GET /admin/users`**: add filter `deletion_pending: bool` and return `deletion_requested_at` and
   `org_count`. **`GET /admin/orgs`**: return `member_count`.
7. **`GET /auth/console-access`**: add `super_user: true|false` so the console knows whether to show Platform.
8. **`POST /admin/users/{user_id}/restore`** (super user only; my call): cancels a pending deletion so a wrong
   click or a bounced email is never final — clears `deletion_requested_at` and `deletion_token_hash`, sets
   `is_active=True`, audit `user.deletion_cancelled` with `by_admin`. A block, if any, stays.
9. **Platform organization guard** (my call): on the platform organization (`settings.PLATFORM_ORG_ID`),
   removing or deactivating a member who holds `super_user`, or changing their org role, is refused (409) from
   these endpoints, so the platform cannot lose its owner through the member screens. Granting/removing the
   `super_user` role itself stays as today (super user only).
10. No migration: every column used already exists.

### Settled after the builder check (my calls unless noted)

- **Callers of the locked-down routes:** CountPanda (checked 2026-12-26) calls only `GET /orgs/{id}/members`,
  `POST /orgs/{id}/invite`, `GET /orgs/{id}/role-catalogs` and `POST /auth/me/deletion`; nothing calls the
  org-scoped block/unblock or `DELETE /users/{org_id}/{user_id}`. No deprecation step needed.
- **What erasure takes with it:** `GET /admin/users/{id}` also returns `erased_with_account`: the organizations
  where the person is the only active member (the ones `purge_due` deletes, telling apps to erase their data).
  The delete confirmation lists them by name, and `POST .../deletion` returns them too.
- **Hand-over check:** reuse `account_deletion.orgs_to_hand_over` unchanged.
- **All organizations list:** shows every organization, including personal ones and the platform organization,
  with a "Hide one-person organizations" toggle that is on by default; `member_count` counts active members.
  The platform organization is labelled as such.
- **User filters:** combine with AND. "Inactive" means `is_active = false` and no pending deletion; "deletion
  pending" means `deletion_requested_at` is set; "blocked" and "locked" are the existing flags.
- **Blocked, then deleted:** a person who uses the keep link gets their account back but stays blocked, and a
  blocked account cannot sign in, so the link gives an abuser nothing. No change to `cancel`.

A blocked account that the person keeps during the waiting period stays blocked (block and deletion are
independent fields). Unblocking does not cancel a pending deletion.

## Console changes (ui)

- Sidebar: a "Platform" group with **All organizations** and **All users**, rendered only when
  `consoleAccess().super_user` is true. Routes `/platform/organizations`, `/platform/organizations/:orgId`,
  `/platform/users`, `/platform/users/:userId`; a non-super user landing on them sees a plain "not available"
  message (the server would refuse anyway).
- Organization detail reuses the existing member actions (`PATCH /orgs/{org_id}/members/{user_id}`,
  `DELETE /orgs/{org_id}/members/{user_id}`), which already allow the super user on any organization; each
  member links to their user detail.
- User detail: Block opens a reason box (required); Delete account opens a confirmation that states the
  waiting period and erase date and names the organizations that will be erased with the account, and shows
  the hand-over list on a 409. While a deletion is pending the page shows the erase date and a **Restore
  account** button.
- Plain wording, sentence case, matching the existing console. No new libraries.

## Testing

- Server: tests for each guard (org admin 403 on block/unblock and account delete; `DELETE /users/...` leaves
  the account and other memberships intact), the new endpoints, the admin email text, the hand-over refusal,
  self and other-super-user refusals, audit entries, and that non-super users get 403 on every `/admin/...`
  route added. Existing self-deletion tests must still pass unchanged.
- UI: Platform menu hidden for non-super users; user detail actions call the right endpoints; delete shows the
  erase date and the hand-over list.

## Left to the builder

Page layouts within the existing console style, pagination (the lists already take limit/offset), search
debounce, exact email copy within the rule above, and how the confirmation dialogs look.

## Deploy notes

auth-service files + console static, restart `authyantra-api`; no migration. Follow the console build checks
(no `localhost` API address in the bundle).
