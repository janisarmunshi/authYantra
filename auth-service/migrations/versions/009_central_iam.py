"""Central IAM: app-bound refresh tokens, role catalog, app tenants

Revision ID: 009_central_iam
Revises: 008_phases1_to_4_enhancements
Create Date: 2026-10-17 00:00:00.000000

Shared by the central-IAM tasks; each task appends its DDL here.
"""
from alembic import op
import sqlalchemy as sa

revision = "009_central_iam"
down_revision = "008_phases1_to_4_enhancements"
branch_labels = None
depends_on = None


def _exec(sql: str) -> None:
    op.execute(sa.text(sql))


def upgrade() -> None:
    # ── refresh_tokens.app_id ────────────────────────────────────────────────
    _exec(
        "ALTER TABLE refresh_tokens ADD COLUMN IF NOT EXISTS app_id UUID "
        "REFERENCES registered_apps(id) ON DELETE SET NULL"
    )
    _exec("CREATE INDEX IF NOT EXISTS ix_refresh_tokens_app_id ON refresh_tokens (app_id)")

    # ── app_role_permissions ─────────────────────────────────────────────────
    _exec(
        "CREATE TABLE IF NOT EXISTS app_role_permissions ("
        "id UUID PRIMARY KEY, "
        "app_id UUID NOT NULL REFERENCES registered_apps(id) ON DELETE CASCADE, "
        "role VARCHAR(50) NOT NULL, "
        "permissions JSON NOT NULL DEFAULT '[]', "
        "CONSTRAINT uq_app_role_permissions_app_role UNIQUE (app_id, role))"
    )

    # ── registered_apps.auto_provision_org ───────────────────────────────────
    _exec(
        "ALTER TABLE registered_apps ADD COLUMN IF NOT EXISTS auto_provision_org "
        "BOOLEAN NOT NULL DEFAULT false"
    )

    # ── app_tenants ──────────────────────────────────────────────────────────
    _exec(
        "CREATE TABLE IF NOT EXISTS app_tenants ("
        "app_id UUID NOT NULL REFERENCES registered_apps(id) ON DELETE CASCADE, "
        "org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE, "
        "provisioned_for_user_id UUID NULL REFERENCES users(id) ON DELETE SET NULL, "
        "created_at TIMESTAMP NOT NULL DEFAULT now(), "
        "PRIMARY KEY (app_id, org_id))"
    )
    _exec(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_app_tenants_app_provisioned_user "
        "ON app_tenants (app_id, provisioned_for_user_id)"
    )

    # ── registered_apps app-level webhook ────────────────────────────────────
    _exec("ALTER TABLE registered_apps ADD COLUMN IF NOT EXISTS webhook_url VARCHAR(500) NULL")
    _exec("ALTER TABLE registered_apps ADD COLUMN IF NOT EXISTS webhook_secret_encrypted TEXT NULL")


def downgrade() -> None:
    _exec("ALTER TABLE registered_apps DROP COLUMN IF EXISTS webhook_secret_encrypted")
    _exec("ALTER TABLE registered_apps DROP COLUMN IF EXISTS webhook_url")
    _exec("DROP INDEX IF EXISTS uq_app_tenants_app_provisioned_user")
    _exec("DROP TABLE IF EXISTS app_tenants")
    _exec("ALTER TABLE registered_apps DROP COLUMN IF EXISTS auto_provision_org")
    _exec("DROP TABLE IF EXISTS app_role_permissions")
    _exec("DROP INDEX IF EXISTS ix_refresh_tokens_app_id")
    op.drop_column("refresh_tokens", "app_id")
