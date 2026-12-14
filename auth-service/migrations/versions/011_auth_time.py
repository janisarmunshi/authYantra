"""Fresh sign-in proof: oauth2_auth_codes.auth_time

Revision ID: 011_auth_time
Revises: 010_org_role_catalog
Create Date: 2026-12-14 00:00:00.000000

When an app asks for prompt=login, the code remembers when the person typed their password, and the
access token carries it as ``auth_time``.
"""
from alembic import op
import sqlalchemy as sa

revision = "011_auth_time"
down_revision = "010_org_role_catalog"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text("ALTER TABLE oauth2_auth_codes ADD COLUMN IF NOT EXISTS auth_time INTEGER"))


def downgrade() -> None:
    op.execute(sa.text("ALTER TABLE oauth2_auth_codes DROP COLUMN IF EXISTS auth_time"))
