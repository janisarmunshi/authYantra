"""
One-off: create an authYantra tenant org for every pre-existing WorthWise household.

Run from auth-service/ on the VPS with the production venv:
    python scripts/backfill_worthwise_tenants.py households.json [--client-id CLIENT_ID] > org_map.json

``households.json`` is a list of ``{"owner_email", "household_id", "household_name"}``.
--client-id defaults to $AUTHYANTRA_WORTHWISE_CLIENT_ID.

Per owner (entries are grouped by owner first; input order never matters):
  * the PRIMARY household is the owner's entry with the lowest ``household_id`` (string sort),
    chosen before any entry is processed, so a failed entry or a reordered file cannot change it.
    It gets the owner's auto-provision org (slug ``ww-<user_id>``, ``provisioned_for_user_id =
    user.id``); an existing ``ww-<user_id>`` org or an existing linked active membership is reused
    rather than duplicated;
  * every other household gets its own org keyed by the household: slug
    ``ww-<user_id>-<household_id>``, named after the household, owner membership, ``app_tenants``
    row with no provisioned user.

Idempotent by slug: a re-run (in any order) creates nothing and prints the same map. Stdout is the JSON map
``{household_id: org_id}``; diagnostics go to stderr. Everything is committed once at the end
(each entry runs in a savepoint, so a failing entry rolls back only itself). Exit 1 if any entry
failed.
"""
import argparse
import asyncio
import json
import os
import sys
from typing import Optional
from uuid import UUID

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from config import get_settings
from models import AppTenant, Organization, RegisteredApp, User, UserOrganization
from services.tenant_service import TenantService


async def _ensure_link(
    db: AsyncSession, *, app: RegisteredApp, org_id: UUID, provisioned_for: Optional[UUID]
) -> None:
    exists = (await db.execute(
        select(AppTenant.org_id).where(AppTenant.app_id == app.id, AppTenant.org_id == org_id)
    )).first()
    if exists is None:
        db.add(AppTenant(app_id=app.id, org_id=org_id, provisioned_for_user_id=provisioned_for))
        await db.flush()


async def _org_by_slug(db: AsyncSession, slug: str) -> Optional[Organization]:
    return (await db.execute(select(Organization).where(Organization.slug == slug))).scalar_one_or_none()


async def _ensure_owner_membership(db: AsyncSession, *, org_id: UUID, user_id: UUID) -> None:
    exists = (await db.execute(
        select(UserOrganization.org_id).where(
            UserOrganization.org_id == org_id, UserOrganization.user_id == user_id)
    )).first()
    if exists is None:
        db.add(UserOrganization(user_id=user_id, org_id=org_id, role="owner", is_default=False))
        await db.flush()


async def _org_for_entry(
    db: AsyncSession, *, app: RegisteredApp, user: User, primary: bool, household_id: str, name: str
) -> UUID:
    if primary:
        slug = f"ww-{user.id}"
        existing = await _org_by_slug(db, slug)
        if existing is not None:
            org_id = existing.id
            await _ensure_owner_membership(db, org_id=org_id, user_id=user.id)
        else:
            org_id = await TenantService._find_linked_membership_org(db, app_id=app.id, user_id=user.id)
            if org_id is None:
                org = await TenantService._create_org_with_owner(
                    db, user_id=user.id, name=name, slug=slug)
                org_id = org.id
        await _ensure_link(db, app=app, org_id=org_id, provisioned_for=user.id)
        return org_id

    slug = f"ww-{user.id}-{household_id}"
    existing = await _org_by_slug(db, slug)
    if existing is not None:
        org_id = existing.id
        await _ensure_owner_membership(db, org_id=org_id, user_id=user.id)
    else:
        org_id = (await TenantService._create_org_with_owner(
            db, user_id=user.id, name=name, slug=slug)).id
    await _ensure_link(db, app=app, org_id=org_id, provisioned_for=None)
    return org_id


async def backfill(
    db: AsyncSession,
    *,
    app: RegisteredApp,
    entries: list[dict],
    errors: Optional[list[str]] = None,
) -> dict[str, str]:
    """Create/link orgs for ``entries``; return ``{household_id: org_id}``.

    Flushes but never commits (the caller commits). Per-entry failures are appended to ``errors``
    and the remaining entries still run.
    """
    errors = errors if errors is not None else []
    result: dict[str, str] = {}

    # Pass 1: resolve owners and pick each owner's primary household (lowest id) up front.
    resolved: list[tuple[dict, User]] = []
    households_by_user: dict[UUID, set[str]] = {}
    for entry in entries:
        email, hid = entry.get("owner_email"), entry.get("household_id")
        try:
            if not email or not hid:
                raise ValueError("owner_email and household_id are required")
            user = (await db.execute(
                select(User).where(func.lower(User.email) == email.strip().lower())
            )).scalar_one_or_none()
            if user is None:
                raise LookupError(f"no authYantra user with email {email!r}")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"household {hid} ({email}): {exc}")
            continue
        resolved.append((entry, user))
        households_by_user.setdefault(user.id, set()).add(str(hid))
    primary_of = {uid: min(hids) for uid, hids in households_by_user.items()}

    # Pass 2: create/link. Primaries go first so a secondary org created earlier in
    # the run is never picked up as the primary by the linked-membership fallback.
    resolved.sort(key=lambda eu: str(eu[0]["household_id"]) != primary_of[eu[1].id])
    for entry, user in resolved:
        hid = str(entry["household_id"])
        try:
            if hid in result:
                raise ValueError("duplicate household_id in input")
            name = entry.get("household_name") or user.display_name or user.email.split("@", 1)[0]
            async with db.begin_nested():
                org_id = await _org_for_entry(
                    db, app=app, user=user, primary=hid == primary_of[user.id],
                    household_id=hid, name=name)
            result[hid] = str(org_id)
        except Exception as exc:  # noqa: BLE001 - report and continue with the other entries
            errors.append(f"household {hid} ({entry['owner_email']}): {exc}")
    return result


def validate_entries(data) -> list[dict]:
    if not isinstance(data, list) or not all(isinstance(e, dict) for e in data):
        raise ValueError("input must be a JSON list of objects "
                         "{owner_email, household_id, household_name}")
    return data


async def main(client_id: str, entries: list[dict]) -> int:
    engine = create_async_engine(get_settings().DATABASE_URL, echo=False)
    Session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with Session() as db:
            app = (await db.execute(
                select(RegisteredApp).where(RegisteredApp.client_id == client_id)
            )).scalar_one_or_none()
            if not app:
                print(f"[ERROR] No registered app with client_id={client_id!r}", file=sys.stderr)
                return 1
            errors: list[str] = []
            result = await backfill(db, app=app, entries=entries, errors=errors)
            await db.commit()
            for msg in errors:
                print(f"[ERROR] {msg}", file=sys.stderr)
            print(f"[OK] {len(result)} mapped, {len(errors)} failed", file=sys.stderr)
            print(json.dumps(result, indent=2))
            return 1 if errors else 0
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("input", help="JSON file: [{owner_email, household_id, household_name}]")
    parser.add_argument("--client-id", default=os.environ.get("AUTHYANTRA_WORTHWISE_CLIENT_ID"))
    args = parser.parse_args()
    if not args.client_id:
        print("[ERROR] Provide --client-id or set AUTHYANTRA_WORTHWISE_CLIENT_ID", file=sys.stderr)
        sys.exit(1)
    try:
        with open(args.input, encoding="utf-8") as fh:
            data = validate_entries(json.load(fh))
    except (OSError, ValueError) as exc:  # includes json.JSONDecodeError
        print(f"[ERROR] {args.input}: {exc}", file=sys.stderr)
        sys.exit(1)
    sys.exit(asyncio.run(main(args.client_id, data)))
