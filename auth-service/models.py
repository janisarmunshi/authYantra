import uuid
from datetime import datetime, timezone
from sqlalchemy import (
    Column, String, Boolean, DateTime, ForeignKey,
    Table, JSON, Index, LargeBinary, Text, Integer, UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import declarative_base, relationship
from sqlalchemy.types import CHAR, TypeDecorator


class UUID(TypeDecorator):
    """Platform-independent UUID type.

    PostgreSQL uses its native UUID column. SQLite stores the UUID as a
    32-character hex string so tests can create the schema in memory.
    """

    impl = CHAR
    cache_ok = True

    def __init__(self, as_uuid: bool = True):
        super().__init__()
        self.as_uuid = as_uuid

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return dialect.type_descriptor(PG_UUID(as_uuid=self.as_uuid))
        return dialect.type_descriptor(CHAR(32))

    def process_bind_param(self, value, dialect):
        if value is None or dialect.name == "postgresql":
            return value
        if not isinstance(value, uuid.UUID):
            value = uuid.UUID(str(value))
        return value.hex

    def process_result_value(self, value, dialect):
        if value is None or isinstance(value, uuid.UUID):
            return value
        return uuid.UUID(str(value))

Base = declarative_base()

# ---------------------------------------------------------------------------
# Association table: user ↔ role
# ---------------------------------------------------------------------------
user_roles_table = Table(
    "user_roles",
    Base.metadata,
    Column("user_id", UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("role_id", UUID(as_uuid=True), ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
    # Composite index for permission resolution queries (user_id → roles)
    Index("ix_user_roles_user_id", "user_id"),
    Index("ix_user_roles_role_id", "role_id"),
)

# Membership privilege ordering (higher = more privileged)
ROLE_HIERARCHY = {
    "owner": 6, "admin": 5, "developer": 4,
    "auditor": 3, "billing": 2, "member": 1,
}

ADMIN_ROLES = {"owner", "admin"}


# ---------------------------------------------------------------------------
class Organization(Base):
    __tablename__ = "organizations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(255), nullable=False)
    slug = Column(String(255), nullable=True, unique=True)
    description = Column(Text, nullable=True)
    logo_url = Column(String(500), nullable=True)
    entra_id_tenant_id = Column(String(255), nullable=True, unique=True)
    entra_id_client_id = Column(String(255), nullable=True)
    entra_id_client_secret = Column(LargeBinary, nullable=True)
    is_active = Column(Boolean, default=True)
    mfa_required = Column(Boolean, default=False)
    allowed_email_domains = Column(JSON, default=list)
    session_timeout_minutes = Column(Integer, default=15, nullable=False)
    invite_expire_hours = Column(Integer, default=72, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    users = relationship("User", back_populates="organization", foreign_keys="User.organization_id")
    roles = relationship("Role", back_populates="organization", cascade="all, delete-orphan", passive_deletes=True)
    apps = relationship("RegisteredApp", back_populates="organization", cascade="all, delete-orphan", passive_deletes=True)
    memberships = relationship("UserOrganization", back_populates="organization", cascade="all, delete-orphan", passive_deletes=True)
    invites = relationship("OrgInvite", back_populates="organization", cascade="all, delete-orphan", foreign_keys="OrgInvite.org_id", passive_deletes=True)
    identity_providers = relationship("IdentityProvider", back_populates="organization", cascade="all, delete-orphan", passive_deletes=True)
    audit_logs = relationship("AuditLog", back_populates="organization", passive_deletes=True)

    __table_args__ = (
        Index("ix_organizations_entra_id_tenant_id", "entra_id_tenant_id"),
        Index("ix_organizations_slug", "slug"),
    )


# ---------------------------------------------------------------------------
class User(Base):
    __tablename__ = "users"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="SET NULL"), nullable=True)
    email = Column(String(255), nullable=False, unique=True)
    email_verified = Column(Boolean, default=False)
    username = Column(String(255), nullable=True)
    display_name = Column(String(255), nullable=True)
    avatar_url = Column(String(500), nullable=True)
    password_hash = Column(String(255), nullable=True)
    entra_id = Column(String(255), nullable=True)
    google_id = Column(String(255), nullable=True)
    is_active = Column(Boolean, default=True)
    is_locked = Column(Boolean, default=False)       # auto-lockout from failed logins
    failed_login_attempts = Column(Integer, default=0)
    locked_until = Column(DateTime, nullable=True)
    is_blocked = Column(Boolean, default=False)      # manual admin block (never auto-expires)
    blocked_reason = Column(String(255), nullable=True)
    blocked_at = Column(DateTime, nullable=True)
    blocked_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    last_login_at = Column(DateTime, nullable=True)
    # account deletion requested: closed now, erased after a grace period unless cancelled by email link
    deletion_requested_at = Column(DateTime, nullable=True)
    # a password change or "sign out everywhere" ended every session at this time (UTC, whole seconds);
    # access tokens issued before it cannot start a new session
    sessions_ended_at = Column(DateTime, nullable=True)
    deletion_token_hash = Column(String(64), nullable=True, unique=True)
    mfa_enabled = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    organization = relationship("Organization", back_populates="users", foreign_keys=[organization_id])
    roles = relationship("Role", secondary=user_roles_table, back_populates="users")
    refresh_tokens = relationship("RefreshToken", back_populates="user", cascade="all, delete-orphan", passive_deletes=True)
    memberships = relationship("UserOrganization", back_populates="user", cascade="all, delete-orphan", passive_deletes=True, foreign_keys="UserOrganization.user_id")
    mfa_credentials = relationship("MfaCredential", back_populates="user", cascade="all, delete-orphan", passive_deletes=True)
    sessions = relationship("Session", back_populates="user", cascade="all, delete-orphan", passive_deletes=True)
    audit_logs = relationship("AuditLog", back_populates="user", passive_deletes=True)
    endpoint_permissions = relationship("UserEndpointPermission", back_populates="user", cascade="all, delete-orphan", passive_deletes=True, foreign_keys="UserEndpointPermission.user_id")
    social_connections = relationship("SocialConnection", back_populates="user", cascade="all, delete-orphan", passive_deletes=True)

    __table_args__ = (
        Index("ix_users_organization_id", "organization_id"),
        Index("ix_users_email", "email"),
        Index("ix_users_entra_id", "entra_id"),
        Index("ix_users_google_id", "google_id"),
        Index("ix_users_username", "username"),
    )


# ---------------------------------------------------------------------------
class UserOrganization(Base):
    """Membership — role: owner | admin | developer | auditor | billing | member"""
    __tablename__ = "user_organizations"

    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True)
    role = Column(String(50), nullable=False, default="member")
    is_default = Column(Boolean, nullable=False, default=False)
    is_active = Column(Boolean, nullable=False, default=True)   # deactivate without removing
    invited_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    invited_at = Column(DateTime, nullable=True)
    joined_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    user = relationship("User", back_populates="memberships", foreign_keys=[user_id])
    organization = relationship("Organization", back_populates="memberships", foreign_keys=[org_id])
    inviter = relationship("User", foreign_keys=[invited_by])

    __table_args__ = (
        Index("ix_user_organizations_user_id", "user_id"),
        Index("ix_user_organizations_org_id", "org_id"),
    )


# ---------------------------------------------------------------------------
class OrgInvite(Base):
    __tablename__ = "org_invites"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    invited_email = Column(String(255), nullable=False)
    token_hash = Column(String(255), nullable=False, unique=True)
    role = Column(String(50), nullable=False, default="member")
    # "membership" = user exists, just joining org
    # "signup"     = user doesn't exist yet, must register first
    invite_type = Column(String(20), nullable=False, default="membership")
    invited_by_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    expires_at = Column(DateTime, nullable=False)
    accepted_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    organization = relationship("Organization", back_populates="invites", foreign_keys=[org_id])

    __table_args__ = (
        Index("ix_org_invites_org_id", "org_id"),
        Index("ix_org_invites_token_hash", "token_hash"),
        Index("ix_org_invites_invited_email", "invited_email"),
    )


# ---------------------------------------------------------------------------
class Role(Base):
    __tablename__ = "roles"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(255), nullable=False)
    description = Column(String(500), nullable=True)
    # permissions schema: {endpoint_id: {create, read, update, delete, execute}}
    # validated in the API layer
    permissions = Column(JSON, default=dict, nullable=False)
    is_active = Column(Boolean, default=True)
    is_system = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    organization = relationship("Organization", back_populates="roles")
    users = relationship("User", secondary=user_roles_table, back_populates="roles")

    __table_args__ = (Index("ix_roles_organization_id", "organization_id"),)


# ---------------------------------------------------------------------------
class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    app_id = Column(UUID(as_uuid=True), ForeignKey("registered_apps.id", ondelete="SET NULL"), nullable=True)
    token_hash = Column(String(255), nullable=False, unique=True)
    expires_at = Column(DateTime, nullable=False)
    is_revoked = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    user = relationship("User", back_populates="refresh_tokens")

    __table_args__ = (
        Index("ix_refresh_tokens_user_id", "user_id"),
        Index("ix_refresh_tokens_token_hash", "token_hash"),   # lookup on every authenticated request
        Index("ix_refresh_tokens_expires_at", "expires_at"),
        Index("ix_refresh_tokens_is_revoked", "is_revoked"),
    )


# ---------------------------------------------------------------------------
class AppRolePermission(Base):
    """Per-app catalog: which permissions an org role grants inside one registered app."""
    __tablename__ = "app_role_permissions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    app_id = Column(UUID(as_uuid=True), ForeignKey("registered_apps.id", ondelete="CASCADE"), nullable=False)
    # NULL: the built-in catalog shared by every tenant. Set: that org's own role or its edit of a built-in.
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True)
    role = Column(String(50), nullable=False)
    permissions = Column(JSON, default=list, nullable=False)

    __table_args__ = (
        UniqueConstraint("app_id", "org_id", "role", name="uq_app_role_permissions_app_org_role"),
    )


def _utcnow_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ---------------------------------------------------------------------------
class AppTenant(Base):
    """Links a registered app to an organization that acts as one of its tenants."""
    __tablename__ = "app_tenants"

    app_id = Column(UUID(as_uuid=True), ForeignKey("registered_apps.id", ondelete="CASCADE"), primary_key=True)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True)
    # Set when the org was auto-provisioned for this user; the unique index makes
    # concurrent first logins for the same user converge on a single org.
    provisioned_for_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)

    __table_args__ = (
        Index("uq_app_tenants_app_provisioned_user", "app_id", "provisioned_for_user_id", unique=True),
    )


# ---------------------------------------------------------------------------
class RegisteredApp(Base):
    __tablename__ = "registered_apps"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    app_name = Column(String(255), nullable=False)
    slug = Column(String(255), nullable=True)          # URL-friendly identifier
    description = Column(Text, nullable=True)
    app_type = Column(String(50), nullable=False, default="web")  # web|desktop|mobile|service
    client_id = Column(String(255), nullable=True, unique=True)
    client_secret_hash = Column(String(255), nullable=True)
    api_key = Column(String(255), nullable=False, unique=True)
    redirect_uris = Column(JSON, default=list, nullable=False)
    allowed_scopes = Column(JSON, default=list, nullable=False)
    allowed_grant_types = Column(JSON, default=list, nullable=False)
    access_token_lifetime = Column(Integer, default=900)
    refresh_token_lifetime = Column(Integer, default=604800)
    is_active = Column(Boolean, default=True)
    is_confidential = Column(Boolean, default=True)
    # When True, a user with no membership in any org linked to this app gets
    # their own org auto-provisioned on /oauth/authorize (see TenantService).
    auto_provision_org = Column(Boolean, default=False, nullable=False)
    logo_url = Column(String(500), nullable=True)
    # App-level lifecycle webhooks (member/user/org events); secret is Fernet-encrypted.
    webhook_url = Column(String(500), nullable=True)
    webhook_secret_encrypted = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    organization = relationship("Organization", back_populates="apps")
    oauth_codes = relationship("OAuth2AuthCode", back_populates="app", cascade="all, delete-orphan", passive_deletes=True)
    endpoints = relationship("RegisteredEndpoint", back_populates="application", cascade="all, delete-orphan", passive_deletes=True)
    sso_providers = relationship("ApplicationSSOProvider", back_populates="application", cascade="all, delete-orphan", passive_deletes=True)
    api_keys = relationship("AppApiKey", back_populates="app", cascade="all, delete-orphan", passive_deletes=True)

    __table_args__ = (
        Index("ix_registered_apps_organization_id", "organization_id"),
        Index("ix_registered_apps_api_key", "api_key"),
        Index("ix_registered_apps_client_id", "client_id"),
        UniqueConstraint("organization_id", "slug", name="uq_app_org_slug"),
    )


# ---------------------------------------------------------------------------
class RegisteredEndpoint(Base):
    __tablename__ = "registered_endpoints"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    application_id = Column(UUID(as_uuid=True), ForeignKey("registered_apps.id", ondelete="CASCADE"), nullable=True)
    name = Column(String(255), nullable=True)          # human-readable name
    code = Column(String(255), nullable=True)          # machine identifier e.g. GET_USERS
    endpoint = Column(String(255), nullable=False)     # path e.g. /api/users
    method = Column(String(10), nullable=True)         # GET|POST|PUT|PATCH|DELETE
    actions = Column(JSON, default=list, nullable=False)  # legacy field kept for compat
    description = Column(String(500), nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    application = relationship("RegisteredApp", back_populates="endpoints")
    user_permissions = relationship("UserEndpointPermission", back_populates="endpoint", cascade="all, delete-orphan", passive_deletes=True)

    __table_args__ = (
        Index("ix_registered_endpoints_org_id", "organization_id"),
        Index("ix_registered_endpoints_app_id", "application_id"),
    )


# ---------------------------------------------------------------------------
class PasswordResetToken(Base):
    __tablename__ = "password_reset_tokens"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    organization_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True)
    token_hash = Column(String(255), nullable=False, unique=True)
    expires_at = Column(DateTime, nullable=False)
    is_used = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    __table_args__ = (
        Index("ix_password_reset_tokens_user_id", "user_id"),
        Index("ix_password_reset_tokens_token_hash", "token_hash"),
        Index("ix_password_reset_tokens_expires_at", "expires_at"),
    )


# ---------------------------------------------------------------------------
class EntraIDSession(Base):
    __tablename__ = "entra_id_sessions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    state = Column(String(255), nullable=False, unique=True)
    code_verifier = Column(String(255), nullable=False)
    redirect_uri = Column(String(500), nullable=False, default="")
    user_id = Column(UUID(as_uuid=True), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    expires_at = Column(DateTime, nullable=False)

    __table_args__ = (
        Index("ix_entra_id_sessions_organization_id", "organization_id"),
        Index("ix_entra_id_sessions_state", "state"),
        Index("ix_entra_id_sessions_expires_at", "expires_at"),
    )


# ---------------------------------------------------------------------------
class GoogleOAuthSession(Base):
    """Temporary PKCE state for Google OAuth 2.0 authorization code flow."""
    __tablename__ = "google_oauth_sessions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    state = Column(String(255), nullable=False, unique=True)
    code_verifier = Column(String(255), nullable=False)
    redirect_uri = Column(String(500), nullable=False)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True)
    user_id = Column(UUID(as_uuid=True), nullable=True)   # set when linking an existing account
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    expires_at = Column(DateTime, nullable=False)

    __table_args__ = (
        Index("ix_google_oauth_sessions_state", "state"),
        Index("ix_google_oauth_sessions_expires_at", "expires_at"),
    )


# ---------------------------------------------------------------------------
class SocialOAuthSession(Base):
    """Temporary state token for LinkedIn / Facebook / GitHub OAuth flows."""
    __tablename__ = "social_oauth_sessions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    provider = Column(String(50), nullable=False)  # linkedin | facebook | github
    state = Column(String(255), nullable=False, unique=True)
    redirect_uri = Column(String(500), nullable=False)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True)
    user_id = Column(UUID(as_uuid=True), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    expires_at = Column(DateTime, nullable=False)

    __table_args__ = (
        Index("ix_social_oauth_sessions_state", "state"),
        Index("ix_social_oauth_sessions_provider", "provider"),
        Index("ix_social_oauth_sessions_expires_at", "expires_at"),
    )


# ---------------------------------------------------------------------------
class SocialConnection(Base):
    """Maps a local user to an external social provider identity."""
    __tablename__ = "social_connections"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    provider = Column(String(50), nullable=False)          # linkedin | facebook | github
    provider_user_id = Column(String(255), nullable=False)  # opaque ID from provider
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    user = relationship("User", back_populates="social_connections")

    __table_args__ = (
        UniqueConstraint("provider", "provider_user_id", name="uq_social_conn_provider_uid"),
        UniqueConstraint("user_id", "provider", name="uq_social_conn_user_provider"),
        Index("ix_social_connections_user_id", "user_id"),
    )


# ===========================================================================
# NEW / EXTENDED TABLES
# ===========================================================================

class UserEndpointPermission(Base):
    """Direct user ↔ endpoint CRUDX permission grant (bypasses role system)."""
    __tablename__ = "user_endpoint_permissions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    endpoint_id = Column(UUID(as_uuid=True), ForeignKey("registered_endpoints.id", ondelete="CASCADE"), nullable=False)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    can_create = Column(Boolean, default=False, nullable=False)
    can_read = Column(Boolean, default=False, nullable=False)
    can_update = Column(Boolean, default=False, nullable=False)
    can_delete = Column(Boolean, default=False, nullable=False)
    can_execute = Column(Boolean, default=False, nullable=False)
    granted_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    user = relationship("User", back_populates="endpoint_permissions", foreign_keys=[user_id])
    endpoint = relationship("RegisteredEndpoint", back_populates="user_permissions")
    granter = relationship("User", foreign_keys=[granted_by])

    __table_args__ = (
        UniqueConstraint("user_id", "endpoint_id", name="uq_user_endpoint_perm"),
        Index("ix_user_endpoint_perms_user_id", "user_id"),
        Index("ix_user_endpoint_perms_endpoint_id", "endpoint_id"),
        Index("ix_user_endpoint_perms_org_id", "org_id"),
    )


class ApplicationSSOProvider(Base):
    """Per-application SSO / social-login provider credentials."""
    __tablename__ = "application_sso_providers"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    application_id = Column(UUID(as_uuid=True), ForeignKey("registered_apps.id", ondelete="CASCADE"), nullable=False)
    # google | microsoft | github | facebook | linkedin | saml | oidc
    provider = Column(String(50), nullable=False)
    display_name = Column(String(255), nullable=True)
    # Fernet-encrypted values
    client_id_encrypted = Column(Text, nullable=True)
    client_secret_encrypted = Column(Text, nullable=True)
    tenant_id_encrypted = Column(Text, nullable=True)   # Microsoft-specific
    redirect_uri = Column(String(500), nullable=False)
    scopes = Column(JSON, default=list, nullable=False)
    extra_config = Column(JSON, default=dict, nullable=False)  # provider-specific extras
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    application = relationship("RegisteredApp", back_populates="sso_providers")

    __table_args__ = (
        UniqueConstraint("application_id", "provider", name="uq_app_sso_provider"),
        Index("ix_app_sso_providers_application_id", "application_id"),
    )


class MfaCredential(Base):
    __tablename__ = "mfa_credentials"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    type = Column(String(50), nullable=False)
    secret_encrypted = Column(Text, nullable=True)
    backup_codes_encrypted = Column(Text, nullable=True)
    is_verified = Column(Boolean, default=False)
    is_active = Column(Boolean, default=True)
    last_used_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    user = relationship("User", back_populates="mfa_credentials")

    __table_args__ = (Index("ix_mfa_credentials_user_id", "user_id"),)


class Session(Base):
    __tablename__ = "sessions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True)
    session_token_hash = Column(String(255), nullable=False, unique=True)
    ip_address = Column(String(50), nullable=True)
    user_agent = Column(String(500), nullable=True)
    expires_at = Column(DateTime, nullable=False)
    last_active_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    user = relationship("User", back_populates="sessions")

    __table_args__ = (
        Index("ix_sessions_user_id", "user_id"),
        Index("ix_sessions_session_token_hash", "session_token_hash"),
        Index("ix_sessions_expires_at", "expires_at"),
    )


class IdentityProvider(Base):
    """Org-level IdP (legacy; new per-app SSO uses ApplicationSSOProvider)."""
    __tablename__ = "identity_providers"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(255), nullable=False)
    type = Column(String(50), nullable=False)
    is_active = Column(Boolean, default=True)
    config_encrypted = Column(Text, nullable=True)
    attribute_mapping = Column(JSON, default=dict, nullable=False)
    auto_provision = Column(Boolean, default=True)
    default_role = Column(String(50), default="member")
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    organization = relationship("Organization", back_populates="identity_providers")

    __table_args__ = (Index("ix_identity_providers_organization_id", "organization_id"),)


class OAuth2AuthCode(Base):
    __tablename__ = "oauth2_auth_codes"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    app_id = Column(UUID(as_uuid=True), ForeignKey("registered_apps.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    code_hash = Column(String(255), nullable=False, unique=True)
    redirect_uri = Column(String(500), nullable=False)
    scopes = Column(JSON, default=list, nullable=False)
    code_challenge = Column(String(255), nullable=True)
    code_challenge_method = Column(String(10), nullable=True)
    nonce = Column(String(255), nullable=True)
    # when the person last typed their password (epoch seconds), for apps that asked prompt=login
    auth_time = Column(Integer, nullable=True)
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    app = relationship("RegisteredApp", back_populates="oauth_codes")

    __table_args__ = (
        Index("ix_oauth2_auth_codes_code_hash", "code_hash"),
        Index("ix_oauth2_auth_codes_app_id", "app_id"),
        Index("ix_oauth2_auth_codes_expires_at", "expires_at"),
    )


class RoleCatalog(Base):
    """A named bundle of roles that can be assigned to a user in one operation."""
    __tablename__ = "role_catalogs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(255), nullable=False)
    description = Column(String(500), nullable=True)
    is_active = Column(Boolean, default=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    entries = relationship("RoleCatalogEntry", back_populates="catalog", cascade="all, delete-orphan", passive_deletes=True)

    __table_args__ = (
        Index("ix_role_catalogs_org_id", "organization_id"),
        UniqueConstraint("organization_id", "name", name="uq_role_catalog_org_name"),
    )


class RoleCatalogEntry(Base):
    """Association between a RoleCatalog and a Role."""
    __tablename__ = "role_catalog_entries"

    catalog_id = Column(UUID(as_uuid=True), ForeignKey("role_catalogs.id", ondelete="CASCADE"), primary_key=True)
    role_id = Column(UUID(as_uuid=True), ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True)
    added_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    catalog = relationship("RoleCatalog", back_populates="entries")
    role = relationship("Role")

    __table_args__ = (Index("ix_role_catalog_entries_catalog_id", "catalog_id"),)


class EndpointCatalog(Base):
    """A named bundle of endpoints for bulk permission assignment."""
    __tablename__ = "endpoint_catalogs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(255), nullable=False)
    description = Column(String(500), nullable=True)
    is_active = Column(Boolean, default=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    entries = relationship("EndpointCatalogEntry", back_populates="catalog", cascade="all, delete-orphan", passive_deletes=True)

    __table_args__ = (
        Index("ix_endpoint_catalogs_org_id", "organization_id"),
        UniqueConstraint("organization_id", "name", name="uq_endpoint_catalog_org_name"),
    )


class EndpointCatalogEntry(Base):
    """Association between an EndpointCatalog and a RegisteredEndpoint with CRUDX flags."""
    __tablename__ = "endpoint_catalog_entries"

    catalog_id = Column(UUID(as_uuid=True), ForeignKey("endpoint_catalogs.id", ondelete="CASCADE"), primary_key=True)
    endpoint_id = Column(UUID(as_uuid=True), ForeignKey("registered_endpoints.id", ondelete="CASCADE"), primary_key=True)
    can_create = Column(Boolean, default=False, nullable=False)
    can_read = Column(Boolean, default=True, nullable=False)
    can_update = Column(Boolean, default=False, nullable=False)
    can_delete = Column(Boolean, default=False, nullable=False)
    can_execute = Column(Boolean, default=False, nullable=False)
    added_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    catalog = relationship("EndpointCatalog", back_populates="entries")
    endpoint = relationship("RegisteredEndpoint")

    __table_args__ = (Index("ix_endpoint_catalog_entries_catalog_id", "catalog_id"),)


class OrgRateLimit(Base):
    """Per-organization rate limit overrides."""
    __tablename__ = "org_rate_limits"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, unique=True)
    requests_per_minute: int = Column(Integer, default=100, nullable=False)
    login_attempts_per_minute: int = Column(Integer, default=5, nullable=False)
    register_attempts_per_minute: int = Column(Integer, default=10, nullable=False)
    updated_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    __table_args__ = (Index("ix_org_rate_limits_org_id", "org_id"),)


class OrgWebhook(Base):
    """
    Per-org outgoing webhook configuration.

    When a registered event fires, authYantra POSTs a signed JSON payload to
    the configured URL.  The signature is an HMAC-SHA256 of the request body
    using `secret`, delivered as the `X-AuthYantra-Signature-256` header.

    event_types: list of event names the webhook subscribes to, e.g.
      ["user.registered", "user.login.failed", "role.assigned", "org.created"]
    Set to ["*"] to receive all events.
    """
    __tablename__ = "org_webhooks"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    url = Column(String(500), nullable=False)
    secret_encrypted = Column(Text, nullable=False)   # Fernet-encrypted HMAC secret
    event_types = Column(JSON, default=list, nullable=False)  # ["*"] or specific events
    is_active = Column(Boolean, default=True)
    description = Column(String(255), nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    deliveries = relationship("WebhookDelivery", back_populates="webhook", cascade="all, delete-orphan", passive_deletes=True)

    __table_args__ = (
        Index("ix_org_webhooks_org_id", "org_id"),
    )


class WebhookDelivery(Base):
    """Delivery log for a single webhook dispatch attempt."""
    __tablename__ = "webhook_deliveries"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    webhook_id = Column(UUID(as_uuid=True), ForeignKey("org_webhooks.id", ondelete="CASCADE"), nullable=False)
    event_type = Column(String(100), nullable=False)
    payload = Column(JSON, nullable=False)
    attempt = Column(Integer, default=1, nullable=False)
    status_code = Column(Integer, nullable=True)
    response_body = Column(Text, nullable=True)
    error = Column(Text, nullable=True)
    delivered_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    webhook = relationship("OrgWebhook", back_populates="deliveries")

    __table_args__ = (
        Index("ix_webhook_deliveries_webhook_id", "webhook_id"),
        Index("ix_webhook_deliveries_created_at", "created_at"),
    )


class Announcement(Base):
    """A general message to every user of one app (for CountPanda: its bell), written by a platform super
    user in the console. Only drafts change; a published message is withdrawn and a new one written, so what
    people read is what was sent. Times are naive UTC like the rest of this schema."""

    __tablename__ = "announcements"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    app_id = Column(UUID(as_uuid=True), ForeignKey("registered_apps.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String(10), nullable=False)            # service | promo
    title = Column(String(80), nullable=False)
    body = Column(String(500), nullable=False)
    link_url = Column(String(500), nullable=True)
    link_label = Column(String(30), nullable=True)
    show_from = Column(DateTime, nullable=True)          # empty on a draft: set to the publish time
    show_until = Column(DateTime, nullable=True)
    status = Column(String(10), nullable=False, default="draft")              # draft | published | withdrawn
    delivery_status = Column(String(10), nullable=False, default="not_sent")  # not_sent | sending | delivered | failed
    last_delivery_error = Column(String(300), nullable=True)                  # a short label, never the message
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    published_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    withdrawn_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    published_at = Column(DateTime, nullable=True)
    withdrawn_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class AppApiKey(Base):
    """
    Per-app API keys with rotation support, scoping, expiry, and usage tracking.

    Rotation workflow:
      1. POST /orgs/{org_id}/apps/{app_id}/api-keys/rotate
         → creates a new active key, marks the old key as 'rotating' with a grace_expires_at
      2. Old key remains valid until grace_expires_at (default 24 h)
      3. After grace period, old key status becomes 'expired'

    status values: active | rotating | expired | revoked
    """
    __tablename__ = "app_api_keys"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    app_id = Column(UUID(as_uuid=True), ForeignKey("registered_apps.id", ondelete="CASCADE"), nullable=False)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    key_hash = Column(String(255), nullable=False, unique=True)  # SHA-256 hex of raw key
    key_prefix = Column(String(12), nullable=False)               # first 12 chars (for identification)
    name = Column(String(255), nullable=True)                     # human-friendly label
    # Scoping: list of allowed HTTP methods or endpoint codes
    allowed_scopes = Column(JSON, default=list, nullable=False)   # e.g. ["GET", "POST"] or endpoint UUIDs
    status = Column(String(20), nullable=False, default="active") # active | rotating | expired | revoked
    expires_at = Column(DateTime, nullable=True)                  # None = never expires
    grace_expires_at = Column(DateTime, nullable=True)            # set during rotation grace period
    last_used_at = Column(DateTime, nullable=True)
    request_count = Column(Integer, default=0, nullable=False)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    revoked_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    revoked_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    app = relationship("RegisteredApp", back_populates="api_keys")

    __table_args__ = (
        Index("ix_app_api_keys_app_id", "app_id"),
        Index("ix_app_api_keys_key_hash", "key_hash"),
        Index("ix_app_api_keys_status", "status"),
    )


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="SET NULL"), nullable=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    action = Column(String(100), nullable=False)
    resource_type = Column(String(50), nullable=True)
    resource_id = Column(String(255), nullable=True)
    ip_address = Column(String(50), nullable=True)
    user_agent = Column(String(500), nullable=True)
    status = Column(String(20), nullable=False, default="success")
    details = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    organization = relationship("Organization", back_populates="audit_logs")
    user = relationship("User", back_populates="audit_logs")

    __table_args__ = (
        Index("ix_audit_logs_org_id", "org_id"),
        Index("ix_audit_logs_user_id", "user_id"),
        Index("ix_audit_logs_action", "action"),
        Index("ix_audit_logs_created_at", "created_at"),
        # Composite index for the most common query pattern: org + time range
        Index("ix_audit_logs_org_created", "org_id", "created_at"),
    )
