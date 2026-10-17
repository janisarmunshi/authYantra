"""
One-time setup script: registers the WorthWise OAuth2 client in authYantra.

Run from auth-service/ directory:
    python scripts/register_worthwise_client.py

Safe to run multiple times — it checks before inserting.
"""
import asyncio
import secrets
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker

from config import get_settings
from models import Organization, RegisteredApp

settings = get_settings()

WORTHWISE_CLIENT_ID = "client_aHGnlanlnPqoWo1exjQlXA"
WORTHWISE_APP_NAME = "WorthWise"

REDIRECT_URIS = [
    "http://localhost:5175/callback",
    "http://127.0.0.1:5175/callback",
    "https://worthwise.marketmantra.tech/callback",
]


async def main():
    engine = create_async_engine(settings.DATABASE_URL, echo=False)
    Session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with Session() as db:
        existing = await db.execute(
            select(RegisteredApp).where(
                (RegisteredApp.client_id == WORTHWISE_CLIENT_ID)
                | (RegisteredApp.app_name == WORTHWISE_APP_NAME)
            )
        )
        app = existing.scalar_one_or_none()
        if app:
            print(f"[OK] WorthWise client already registered (id={app.id})")
            print(f"  client_id:     {app.client_id}")
            print(f"  redirect_uris: {app.redirect_uris}")
            print(f"  is_active:     {app.is_active}")
            print()
            print("Updating redirect_uris to include all configured URIs...")
            current = set(app.redirect_uris or [])
            merged = sorted(current | set(REDIRECT_URIS))
            app.redirect_uris = merged
            app.allowed_grant_types = ["authorization_code", "refresh_token"]
            app.is_active = True
            app.is_confidential = False
            await db.commit()
            print(f"  [OK] redirect_uris updated: {merged}")
            print(f"  [OK] allowed_grant_types:   {app.allowed_grant_types}")
            await engine.dispose()
            return

        org_result = await db.execute(select(Organization).limit(1))
        org = org_result.scalar_one_or_none()

        if org is None:
            print("No organisation found — creating a system org …")
            org = Organization(
                name="System",
                slug="system",
                is_active=True,
            )
            db.add(org)
            await db.flush()
            await db.refresh(org)
            print(f"  Created org: {org.name} (id={org.id})")
        else:
            print(f"Using existing org: {org.name} (id={org.id})")

        new_app = RegisteredApp(
            organization_id=org.id,
            app_name=WORTHWISE_APP_NAME,
            app_type="web",
            client_id=WORTHWISE_CLIENT_ID,
            client_secret_hash=None,          # public client — no secret (PKCE only)
            api_key=secrets.token_urlsafe(32),
            redirect_uris=REDIRECT_URIS,
            allowed_scopes=["openid", "profile", "email", "offline_access"],
            allowed_grant_types=["authorization_code", "refresh_token"],
            access_token_lifetime=900,
            refresh_token_lifetime=604800,
            is_active=True,
            is_confidential=False,
        )
        db.add(new_app)
        await db.commit()
        await db.refresh(new_app)

        print()
        print("WorthWise OAuth2 client registered successfully!")
        print(f"   client_id:     {new_app.client_id}")
        print(f"   app_id:        {new_app.id}")
        print(f"   org_id:        {new_app.organization_id}")
        print(f"   redirect_uris: {new_app.redirect_uris}")
        print(f"   confidential:  {new_app.is_confidential}")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
