"""users.sessions_ended_at: when a password change or "sign out everywhere" last ended every session

An access token issued before this time cannot start a new session (switch organisation, app sign-in,
creating an organisation) or read the account.

Revision ID: 013_sessions_ended_at
Revises: 012_account_deletion
Create Date: 2026-12-27 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = "013_sessions_ended_at"
down_revision = "012_account_deletion"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text("ALTER TABLE users ADD COLUMN IF NOT EXISTS sessions_ended_at TIMESTAMP"))


def downgrade() -> None:
    op.execute(sa.text("ALTER TABLE users DROP COLUMN IF EXISTS sessions_ended_at"))
