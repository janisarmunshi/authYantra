"""Phase 1-4 schema enhancements: block/unblock, catalogs, social auth, webhooks, API keys

Revision ID: 008_phases1_to_4_enhancements
Revises: 007_org_membership_and_invites
Create Date: 2026-05-24 00:00:00.000000

Covers all schema additions made in phases 1.x through 4.x that were previously
applied only via the startup _run_safe_migrations() function.  Using IF NOT EXISTS
guards throughout so this migration is safe to run against databases that already
had the columns applied via the old startup path.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision = "008_phases1_to_4_enhancements"
down_revision = "007_org_membership_and_invites"
branch_labels = None
depends_on = None


def _exec(sql: str) -> None:
    op.execute(sa.text(sql))


def upgrade() -> None:
    # ── users ────────────────────────────────────────────────────────────────
    _exec("ALTER TABLE users ADD COLUMN IF NOT EXISTS is_blocked BOOLEAN DEFAULT FALSE")
    _exec("ALTER TABLE users ADD COLUMN IF NOT EXISTS blocked_reason VARCHAR(255)")
    _exec("ALTER TABLE users ADD COLUMN IF NOT EXISTS blocked_at TIMESTAMP")
    _exec("ALTER TABLE users ADD COLUMN IF NOT EXISTS blocked_by_id UUID REFERENCES users(id) ON DELETE SET NULL")
    _exec("ALTER TABLE users ADD COLUMN IF NOT EXISTS google_id VARCHAR(255)")
    _exec("CREATE INDEX IF NOT EXISTS ix_users_google_id ON users (google_id)")

    # ── organizations ────────────────────────────────────────────────────────
    _exec("ALTER TABLE organizations ADD COLUMN IF NOT EXISTS session_timeout_minutes INTEGER DEFAULT 15")
    _exec("ALTER TABLE organizations ADD COLUMN IF NOT EXISTS invite_expire_hours INTEGER DEFAULT 72")

    # ── org_invites ──────────────────────────────────────────────────────────
    _exec("ALTER TABLE org_invites ADD COLUMN IF NOT EXISTS invite_type VARCHAR(20) DEFAULT 'membership'")

    # ── user_organizations ───────────────────────────────────────────────────
    _exec("ALTER TABLE user_organizations ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE NOT NULL")
    _exec("ALTER TABLE user_organizations ADD COLUMN IF NOT EXISTS invited_by UUID REFERENCES users(id) ON DELETE SET NULL")
    _exec("ALTER TABLE user_organizations ADD COLUMN IF NOT EXISTS invited_at TIMESTAMP")

    # ── Performance indexes ──────────────────────────────────────────────────
    _exec("CREATE INDEX IF NOT EXISTS ix_refresh_tokens_token_hash ON refresh_tokens (token_hash)")
    _exec("CREATE INDEX IF NOT EXISTS ix_refresh_tokens_is_revoked ON refresh_tokens (is_revoked)")
    _exec("CREATE INDEX IF NOT EXISTS ix_audit_logs_org_created ON audit_logs (org_id, created_at)")
    _exec("CREATE INDEX IF NOT EXISTS ix_user_roles_user_id ON user_roles (user_id)")
    _exec("CREATE INDEX IF NOT EXISTS ix_user_roles_role_id ON user_roles (role_id)")

    # ── New tables ────────────────────────────────────────────────────────────
    # Role catalogs
    op.create_table(
        "role_catalogs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", UUID(as_uuid=True), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.String(500), nullable=True),
        sa.Column("is_active", sa.Boolean(), default=True),
        sa.Column("created_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("organization_id", "name", name="uq_role_catalog_org_name"),
        if_not_exists=True,
    )
    _exec("CREATE INDEX IF NOT EXISTS ix_role_catalogs_org_id ON role_catalogs (organization_id)")

    op.create_table(
        "role_catalog_entries",
        sa.Column("catalog_id", UUID(as_uuid=True), sa.ForeignKey("role_catalogs.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("role_id", UUID(as_uuid=True), sa.ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("added_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        if_not_exists=True,
    )
    _exec("CREATE INDEX IF NOT EXISTS ix_role_catalog_entries_catalog_id ON role_catalog_entries (catalog_id)")

    # Endpoint catalogs
    op.create_table(
        "endpoint_catalogs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", UUID(as_uuid=True), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.String(500), nullable=True),
        sa.Column("is_active", sa.Boolean(), default=True),
        sa.Column("created_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("organization_id", "name", name="uq_endpoint_catalog_org_name"),
        if_not_exists=True,
    )
    _exec("CREATE INDEX IF NOT EXISTS ix_endpoint_catalogs_org_id ON endpoint_catalogs (organization_id)")

    op.create_table(
        "endpoint_catalog_entries",
        sa.Column("catalog_id", UUID(as_uuid=True), sa.ForeignKey("endpoint_catalogs.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("endpoint_id", UUID(as_uuid=True), sa.ForeignKey("registered_endpoints.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("can_create", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("can_read", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("can_update", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("can_delete", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("can_execute", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("added_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        if_not_exists=True,
    )
    _exec("CREATE INDEX IF NOT EXISTS ix_endpoint_catalog_entries_catalog_id ON endpoint_catalog_entries (catalog_id)")

    # Per-org rate limits
    op.create_table(
        "org_rate_limits",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("org_id", UUID(as_uuid=True), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("requests_per_minute", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("login_attempts_per_minute", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("register_attempts_per_minute", sa.Integer(), nullable=False, server_default="10"),
        sa.Column("updated_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        if_not_exists=True,
    )
    _exec("CREATE INDEX IF NOT EXISTS ix_org_rate_limits_org_id ON org_rate_limits (org_id)")

    # Google OAuth sessions
    op.create_table(
        "google_oauth_sessions",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("state", sa.String(255), nullable=False, unique=True),
        sa.Column("code_verifier", sa.String(255), nullable=False),
        sa.Column("redirect_uri", sa.String(500), nullable=False),
        sa.Column("org_id", UUID(as_uuid=True), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True),
        sa.Column("user_id", UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        if_not_exists=True,
    )
    _exec("CREATE INDEX IF NOT EXISTS ix_google_oauth_sessions_state ON google_oauth_sessions (state)")
    _exec("CREATE INDEX IF NOT EXISTS ix_google_oauth_sessions_expires_at ON google_oauth_sessions (expires_at)")

    # Generic social OAuth sessions (LinkedIn, Facebook, GitHub)
    op.create_table(
        "social_oauth_sessions",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("provider", sa.String(50), nullable=False),
        sa.Column("state", sa.String(255), nullable=False, unique=True),
        sa.Column("redirect_uri", sa.String(500), nullable=False),
        sa.Column("org_id", UUID(as_uuid=True), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True),
        sa.Column("user_id", UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        if_not_exists=True,
    )
    _exec("CREATE INDEX IF NOT EXISTS ix_social_oauth_sessions_state ON social_oauth_sessions (state)")
    _exec("CREATE INDEX IF NOT EXISTS ix_social_oauth_sessions_provider ON social_oauth_sessions (provider)")

    # Social connections (user ↔ LinkedIn/Facebook/GitHub identity)
    op.create_table(
        "social_connections",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("provider", sa.String(50), nullable=False),
        sa.Column("provider_user_id", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("provider", "provider_user_id", name="uq_social_conn_provider_uid"),
        sa.UniqueConstraint("user_id", "provider", name="uq_social_conn_user_provider"),
        if_not_exists=True,
    )
    _exec("CREATE INDEX IF NOT EXISTS ix_social_connections_user_id ON social_connections (user_id)")

    # Webhooks
    op.create_table(
        "org_webhooks",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("org_id", UUID(as_uuid=True), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("url", sa.String(500), nullable=False),
        sa.Column("secret_encrypted", sa.Text(), nullable=False),
        sa.Column("event_types", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("is_active", sa.Boolean(), default=True),
        sa.Column("description", sa.String(255), nullable=True),
        sa.Column("created_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        if_not_exists=True,
    )
    _exec("CREATE INDEX IF NOT EXISTS ix_org_webhooks_org_id ON org_webhooks (org_id)")

    op.create_table(
        "webhook_deliveries",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("webhook_id", UUID(as_uuid=True), sa.ForeignKey("org_webhooks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_type", sa.String(100), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column("response_body", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("delivered_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        if_not_exists=True,
    )
    _exec("CREATE INDEX IF NOT EXISTS ix_webhook_deliveries_webhook_id ON webhook_deliveries (webhook_id)")
    _exec("CREATE INDEX IF NOT EXISTS ix_webhook_deliveries_created_at ON webhook_deliveries (created_at)")

    # API keys
    op.create_table(
        "app_api_keys",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("app_id", UUID(as_uuid=True), sa.ForeignKey("registered_apps.id", ondelete="CASCADE"), nullable=False),
        sa.Column("org_id", UUID(as_uuid=True), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("key_hash", sa.String(255), nullable=False, unique=True),
        sa.Column("key_prefix", sa.String(12), nullable=False),
        sa.Column("name", sa.String(255), nullable=True),
        sa.Column("allowed_scopes", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.Column("grace_expires_at", sa.DateTime(), nullable=True),
        sa.Column("last_used_at", sa.DateTime(), nullable=True),
        sa.Column("request_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("revoked_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        if_not_exists=True,
    )
    _exec("CREATE INDEX IF NOT EXISTS ix_app_api_keys_app_id ON app_api_keys (app_id)")
    _exec("CREATE INDEX IF NOT EXISTS ix_app_api_keys_key_hash ON app_api_keys (key_hash)")
    _exec("CREATE INDEX IF NOT EXISTS ix_app_api_keys_status ON app_api_keys (status)")


def downgrade() -> None:
    # Drop in reverse order
    op.drop_table("app_api_keys", if_exists=True)
    op.drop_table("webhook_deliveries", if_exists=True)
    op.drop_table("org_webhooks", if_exists=True)
    op.drop_table("social_connections", if_exists=True)
    op.drop_table("social_oauth_sessions", if_exists=True)
    op.drop_table("google_oauth_sessions", if_exists=True)
    op.drop_table("org_rate_limits", if_exists=True)
    op.drop_table("endpoint_catalog_entries", if_exists=True)
    op.drop_table("endpoint_catalogs", if_exists=True)
    op.drop_table("role_catalog_entries", if_exists=True)
    op.drop_table("role_catalogs", if_exists=True)

    op.drop_index("ix_users_google_id", "users", if_exists=True)
    op.drop_column("users", "google_id")
    op.drop_column("users", "blocked_by_id")
    op.drop_column("users", "blocked_at")
    op.drop_column("users", "blocked_reason")
    op.drop_column("users", "is_blocked")
    op.drop_column("organizations", "invite_expire_hours")
    op.drop_column("organizations", "session_timeout_minutes")
