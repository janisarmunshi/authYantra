"""Account deletion with a grace period: users.deletion_requested_at, users.deletion_token_hash

Revision ID: 012_account_deletion
Revises: 011_auth_time
Create Date: 2026-12-14 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = "012_account_deletion"
down_revision = "011_auth_time"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text("ALTER TABLE users ADD COLUMN IF NOT EXISTS deletion_requested_at TIMESTAMP"))
    op.execute(sa.text("ALTER TABLE users ADD COLUMN IF NOT EXISTS deletion_token_hash VARCHAR(64)"))
    op.execute(sa.text(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_users_deletion_token_hash ON users (deletion_token_hash) "
        "WHERE deletion_token_hash IS NOT NULL"
    ))


def downgrade() -> None:
    op.execute(sa.text("DROP INDEX IF EXISTS uq_users_deletion_token_hash"))
    op.execute(sa.text("ALTER TABLE users DROP COLUMN IF EXISTS deletion_token_hash"))
    op.execute(sa.text("ALTER TABLE users DROP COLUMN IF EXISTS deletion_requested_at"))
