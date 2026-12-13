"""Org-scoped WorthWise roles: app_role_permissions.org_id

Revision ID: 010_org_role_catalog
Revises: 009_central_iam
Create Date: 2026-12-13 00:00:00.000000

NULL org_id rows stay the built-in catalog; rows with an org_id are that org's custom roles or its edit
of a built-in role.
"""
from alembic import op
import sqlalchemy as sa

revision = "010_org_role_catalog"
down_revision = "009_central_iam"
branch_labels = None
depends_on = None


def _exec(sql: str) -> None:
    op.execute(sa.text(sql))


def upgrade() -> None:
    _exec(
        "ALTER TABLE app_role_permissions ADD COLUMN IF NOT EXISTS org_id UUID "
        "REFERENCES organizations(id) ON DELETE CASCADE"
    )
    _exec("ALTER TABLE app_role_permissions DROP CONSTRAINT IF EXISTS uq_app_role_permissions_app_role")
    # one built-in row per role, one row per role per org
    _exec(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_app_role_permissions_builtin "
        "ON app_role_permissions (app_id, role) WHERE org_id IS NULL"
    )
    _exec(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_app_role_permissions_app_org_role "
        "ON app_role_permissions (app_id, org_id, role) WHERE org_id IS NOT NULL"
    )


def downgrade() -> None:
    _exec("DELETE FROM app_role_permissions WHERE org_id IS NOT NULL")
    _exec("DROP INDEX IF EXISTS uq_app_role_permissions_app_org_role")
    _exec("DROP INDEX IF EXISTS uq_app_role_permissions_builtin")
    _exec("ALTER TABLE app_role_permissions DROP COLUMN IF EXISTS org_id")
    _exec(
        "ALTER TABLE app_role_permissions ADD CONSTRAINT uq_app_role_permissions_app_role "
        "UNIQUE (app_id, role)"
    )
