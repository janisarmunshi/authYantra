"""
Move the live WorthWise client to its new name and address: CountPanda on https://countpanda.com.

Adds the new sign-in callback (keeping every existing one, so the old address works until it forwards),
points the account-change webhook at the new address, and renames the app. Safe to run twice.

Run from /opt/authyantra/auth-service/ on the VPS:
    venv/bin/python scripts/move_worthwise_client.py           # shows what would change
    venv/bin/python scripts/move_worthwise_client.py --apply   # writes it
Prints names and addresses only, never secrets.
"""
import asyncio
import os
import sys

NEW_CALLBACK = "https://countpanda.com/callback"
NEW_WEBHOOK = "https://countpanda.com/webhooks/authyantra"
NEW_NAME = "CountPanda"
# the live client is the one named exactly "WorthWise" (or already "CountPanda" on a second run);
# an older entry named "worthwise" in lower case is not used by the live settings and is left alone
NAMES = ("WorthWise", NEW_NAME)


def select_app(rows):
    """The one app to move, chosen by its exact name; LookupError if none or several match."""
    hits = [r for r in rows if _get(r, "app_name") in NAMES]
    if len(hits) != 1:
        raise LookupError(f"expected one app named {' or '.join(NAMES)}, found {len(hits)}")
    return hits[0]


def moved(app):
    """The app's new values as a dict: the new callback added once, the new webhook, the new name."""
    uris = list(_get(app, "redirect_uris") or [])
    if NEW_CALLBACK not in uris:
        uris.append(NEW_CALLBACK)
    return {"app_name": NEW_NAME, "redirect_uris": uris, "webhook_url": NEW_WEBHOOK}


def _get(row, key):
    return row[key] if isinstance(row, dict) else getattr(row, key)


async def main(apply: bool) -> None:
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
    from sqlalchemy.orm import sessionmaker

    from config import get_settings
    from models import RegisteredApp

    engine = create_async_engine(get_settings().DATABASE_URL, echo=False)
    Session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with Session() as db:
            app = select_app((await db.execute(select(RegisteredApp))).scalars().all())
            new = moved(app)
            print(f"app:          {app.app_name} -> {new['app_name']}")
            print(f"redirect_uris: {app.redirect_uris} -> {new['redirect_uris']}")
            print(f"webhook_url:  {app.webhook_url} -> {new['webhook_url']}")
            if not apply:
                print("dry run: nothing written (add --apply to write)")
                return
            app.app_name, app.redirect_uris, app.webhook_url = new["app_name"], new["redirect_uris"], new["webhook_url"]
            await db.commit()
            print("[OK] written")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main("--apply" in sys.argv[1:]))
