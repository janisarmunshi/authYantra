"""
Seed the WorthWise role -> permission catalog in authYantra. Idempotent upsert.

Run from auth-service/:
    python scripts/seed_worthwise_role_catalog.py [--client-id CLIENT_ID]

--client-id defaults to $AUTHYANTRA_WORTHWISE_CLIENT_ID.
"""
import argparse
import asyncio
import os
import sys
from uuid import UUID

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from config import get_settings
from models import AppRolePermission, RegisteredApp

_MANAGER_PERMISSIONS = [
    "project.manage", "transaction.create", "transaction.view_shadow", "instrument.manage",
    "vault.read", "vault.manage", "budget.manage", "report.view", "member.manage",
    "account.manage", "transaction.journal",
]

DEFAULT_ROLE_PERMISSIONS: dict[str, list[str]] = {
    "owner": list(_MANAGER_PERMISSIONS),
    "admin": list(_MANAGER_PERMISSIONS),
    # enters entries and creates accounts
    "editor": ["transaction.create", "account.manage", "instrument.manage", "report.view"],
    # enters entries with the accounts that exist
    "member": ["transaction.create", "report.view"],
    "viewer": ["report.view"],
    # journal entries without cash lines; full amounts only once an admin switches them on in WorthWise
    "auditor": ["transaction.journal", "report.view", "transaction.view_shadow"],
}


async def seed_catalog(db: AsyncSession, app_id: UUID) -> None:
    """Upsert DEFAULT_ROLE_PERMISSIONS as the app's built-in catalog (org_id NULL); org rows are left alone."""
    for role, perms in DEFAULT_ROLE_PERMISSIONS.items():
        row = (await db.execute(
            select(AppRolePermission).where(
                AppRolePermission.app_id == app_id, AppRolePermission.role == role,
                AppRolePermission.org_id.is_(None),
            )
        )).scalar_one_or_none()
        if row:
            row.permissions = list(perms)
        else:
            db.add(AppRolePermission(app_id=app_id, role=role, permissions=list(perms)))
    await db.commit()


async def main(client_id: str) -> int:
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
            await seed_catalog(db, app.id)
            print(f"[OK] Seeded roles {list(DEFAULT_ROLE_PERMISSIONS)} for app {app.app_name} (id={app.id})")
            return 0
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client-id", default=os.environ.get("AUTHYANTRA_WORTHWISE_CLIENT_ID"))
    args = parser.parse_args()
    if not args.client_id:
        print("[ERROR] Provide --client-id or set AUTHYANTRA_WORTHWISE_CLIENT_ID", file=sys.stderr)
        sys.exit(1)
    sys.exit(asyncio.run(main(args.client_id)))
