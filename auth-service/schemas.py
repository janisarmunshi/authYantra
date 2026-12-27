from pydantic import BaseModel, EmailStr, Field, field_validator
from urllib.parse import urlparse
from typing import List, Optional, Dict, Any
from datetime import datetime
from uuid import UUID

# built-in roles and org-made ones (WorthWise orgs are further limited to their role catalog)
ROLE_PATTERN = "^[a-z][a-z0-9_-]{0,49}$"
SSO_PROVIDERS = {"google", "microsoft", "github", "facebook", "linkedin", "saml", "oidc"}
HTTP_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}


# ── CRUDX permissions schema ──────────────────────────────────────────────────

class CrudxFlags(BaseModel):
    """Boolean CRUDX permission flags for a single endpoint."""
    create: bool = False
    read: bool = False
    update: bool = False
    delete: bool = False
    execute: bool = False

    def any_granted(self) -> bool:
        return any([self.create, self.read, self.update, self.delete, self.execute])


# Role.permissions is validated as Dict[endpoint_id_str, CrudxFlags]
RolePermissionsType = Dict[str, CrudxFlags]


# ── Organization ──────────────────────────────────────────────────────────────

class OrganizationCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = None


class OrganizationUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    description: Optional[str] = None
    mfa_required: Optional[bool] = None
    allowed_email_domains: Optional[List[str]] = None
    session_timeout_minutes: Optional[int] = Field(None, ge=5, le=1440)
    invite_expire_hours: Optional[int] = Field(None, ge=1, le=720)


class UserProfileUpdate(BaseModel):
    display_name: Optional[str] = Field(None, max_length=255)
    username: Optional[str] = Field(None, min_length=3, max_length=255)
    avatar_url: Optional[str] = Field(None, max_length=500)


OrganizationEntraIDUpdate = OrganizationUpdate  # backwards compat alias


class OrganizationResponse(BaseModel):
    id: UUID
    name: str
    slug: Optional[str] = None
    description: Optional[str] = None
    entra_id_tenant_id: Optional[str] = None
    entra_id_client_id: Optional[str] = None
    is_active: bool
    mfa_required: bool = False
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class OrgSummary(BaseModel):
    id: str
    name: str
    role: str
    is_default: bool


# ── Membership & Invites ──────────────────────────────────────────────────────

class OrgMemberAdd(BaseModel):
    email: EmailStr
    role: str = Field("member", pattern=ROLE_PATTERN)


class OrgMemberResponse(BaseModel):
    user_id: str
    email: str
    username: Optional[str]
    display_name: Optional[str] = None
    role: str
    is_active: bool = True
    is_default: bool
    invited_by: Optional[str] = None
    invited_at: Optional[datetime] = None
    joined_at: datetime


class MembershipUpdateRequest(BaseModel):
    """Promote/demote or activate/deactivate a membership."""
    role: Optional[str] = Field(None, pattern=ROLE_PATTERN)
    is_active: Optional[bool] = None


class BlockUserRequest(BaseModel):
    reason: Optional[str] = Field(None, max_length=255)


class OrgInviteCreate(BaseModel):
    email: EmailStr
    role: str = Field("member", pattern=ROLE_PATTERN)


class OrgInviteAccept(BaseModel):
    token: str


class OrgInviteResponse(BaseModel):
    id: str
    invited_email: str
    role: str
    invite_type: str
    expires_at: datetime
    accepted_at: Optional[datetime]
    expired: bool = False


# ── User ──────────────────────────────────────────────────────────────────────

def _validate_password_strength(v: str) -> str:
    """Enforce minimum password complexity rules."""
    if len(v) < 8:
        raise ValueError("Password must be at least 8 characters")
    if len(v.encode("utf-8")) > 72:
        # bcrypt reads only the first 72 bytes; a longer password would be cut without telling anyone
        raise ValueError("Password must be at most 72 bytes (72 plain letters; fewer with accents or symbols)")
    if not any(c.isupper() for c in v):
        raise ValueError("Password must contain at least one uppercase letter")
    if not any(c.isdigit() for c in v):
        raise ValueError("Password must contain at least one digit")
    if not any(c in r'!@#$%^&*(),.?":{}|<>_\-+=' for c in v):
        raise ValueError("Password must contain at least one special character")
    return v


class UserRegister(BaseModel):
    email: EmailStr
    username: Optional[str] = Field(None, min_length=3, max_length=255)
    password: str = Field(..., min_length=8)
    # Optional invite token — if provided, user is auto-joined to the org
    invite_token: Optional[str] = None

    @field_validator("password")
    @classmethod
    def password_strength(cls, v: str) -> str:
        return _validate_password_strength(v)


class UserLogin(BaseModel):
    email: EmailStr
    password: str
    mfa_code: Optional[str] = None


class UserResponse(BaseModel):
    id: UUID
    email: str
    email_verified: bool
    username: Optional[str]
    display_name: Optional[str]
    avatar_url: Optional[str]
    is_active: bool
    is_locked: bool
    is_blocked: bool = False
    mfa_enabled: bool
    organization_id: Optional[UUID]
    last_login_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


# ── Token ─────────────────────────────────────────────────────────────────────

class TokenRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


class LoginResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    org_id: Optional[str] = None
    needs_org_selection: bool = False
    organizations: List[OrgSummary] = []
    mfa_required: bool = False
    mfa_token: Optional[str] = None


class TokenRefreshRequest(BaseModel):
    refresh_token: str


class TokenVerifyRequest(BaseModel):
    token: str


class TokenVerifyResponse(BaseModel):
    valid: bool
    user_id: Optional[UUID] = None
    organization_id: Optional[UUID] = None
    roles: Optional[List[str]] = None


class TokenRevokeRequest(BaseModel):
    refresh_token: str


# ── Role ──────────────────────────────────────────────────────────────────────

class RoleCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = Field(None, max_length=500)
    # {endpoint_id: {create, read, update, delete, execute}}
    permissions: Dict[str, Dict[str, bool]] = Field(default={})

    @field_validator("permissions")
    @classmethod
    def validate_permissions(cls, v: dict) -> dict:
        allowed = {"create", "read", "update", "delete", "execute"}
        for endpoint_id, flags in v.items():
            if not isinstance(flags, dict):
                raise ValueError(f"Permissions for {endpoint_id} must be a dict")
            invalid = set(flags.keys()) - allowed
            if invalid:
                raise ValueError(f"Invalid permission flags: {invalid}. Allowed: {allowed}")
        return v


class RoleUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    description: Optional[str] = None
    permissions: Optional[Dict[str, Dict[str, bool]]] = None
    is_active: Optional[bool] = None

    @field_validator("permissions")
    @classmethod
    def validate_permissions(cls, v: Optional[dict]) -> Optional[dict]:
        if v is None:
            return v
        allowed = {"create", "read", "update", "delete", "execute"}
        for endpoint_id, flags in v.items():
            if not isinstance(flags, dict):
                raise ValueError(f"Permissions for {endpoint_id} must be a dict")
            invalid = set(flags.keys()) - allowed
            if invalid:
                raise ValueError(f"Invalid permission flags: {invalid}")
        return v


class RoleResponse(BaseModel):
    id: UUID
    name: str
    description: Optional[str]
    permissions: Dict[str, Dict[str, bool]]
    is_active: bool
    is_system: bool

    class Config:
        from_attributes = True


# ── User-Role Assignment ──────────────────────────────────────────────────────

class UserRoleAssignRequest(BaseModel):
    role_id: UUID


# ── Endpoint ──────────────────────────────────────────────────────────────────

class EndpointRegisterRequest(BaseModel):
    name: Optional[str] = Field(None, max_length=255)
    code: Optional[str] = Field(None, max_length=255, description="Machine identifier e.g. GET_USERS")
    endpoint: str = Field(..., min_length=1, description="Path e.g. /api/users")
    method: Optional[str] = Field(None, description="HTTP method: GET|POST|PUT|PATCH|DELETE")
    application_id: Optional[UUID] = Field(None, description="Required for new endpoints")
    actions: List[str] = Field(default=["read"])
    description: Optional[str] = Field(None, max_length=500)

    @field_validator("method")
    @classmethod
    def validate_method(cls, v: Optional[str]) -> Optional[str]:
        if v and v.upper() not in HTTP_METHODS:
            raise ValueError(f"method must be one of {HTTP_METHODS}")
        return v.upper() if v else v


class EndpointResponse(BaseModel):
    id: UUID
    organization_id: Optional[UUID] = None
    application_id: Optional[UUID] = None
    name: Optional[str]
    code: Optional[str]
    endpoint: str
    method: Optional[str]
    actions: List[str]
    description: Optional[str]
    is_active: bool
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


# ── Registered App ────────────────────────────────────────────────────────────

class RegisteredAppCreate(BaseModel):
    app_name: str = Field(..., min_length=1, max_length=255)
    app_type: str = Field("web", description="web | desktop | mobile | service")
    client_id: Optional[str] = Field(None, description="Custom client_id; auto-generated if omitted")
    slug: Optional[str] = Field(None, max_length=255)
    description: Optional[str] = None
    redirect_uris: List[str] = Field(default=[])
    allowed_scopes: List[str] = Field(default=["openid", "profile", "email"])
    allowed_grant_types: List[str] = Field(default=["authorization_code", "refresh_token"])
    is_confidential: bool = Field(
        False,
        description="False for public clients using PKCE. Confidential clients require a stored client_secret_hash.",
    )


class RegisteredAppUpdate(BaseModel):
    app_name: Optional[str] = None
    description: Optional[str] = None
    client_id: Optional[str] = Field(None, description="Update the OAuth client_id for this application")
    redirect_uris: Optional[List[str]] = None
    allowed_scopes: Optional[List[str]] = None
    allowed_grant_types: Optional[List[str]] = None
    is_active: Optional[bool] = None
    is_confidential: Optional[bool] = Field(None, description="False for public clients (SPAs using PKCE); True requires client_secret on token exchange")
    webhook_url: Optional[str] = Field(None, max_length=500, description="https URL for lifecycle events (http allowed only for localhost/127.0.0.1)")
    webhook_secret: Optional[str] = Field(None, min_length=1, description="Write-only HMAC signing secret for webhook_url")

    @field_validator("webhook_url")
    @classmethod
    def _validate_webhook_url(cls, v):
        if v is None or v == "":
            return v
        parsed = urlparse(v)
        if parsed.scheme == "https" and parsed.hostname:
            return v
        if parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1"):
            return v
        raise ValueError("webhook_url must be https (http allowed only for localhost/127.0.0.1)")


class RegisteredAppResponse(BaseModel):
    id: UUID
    organization_id: Optional[UUID] = None
    app_name: str
    app_type: str
    slug: Optional[str] = None
    description: Optional[str] = None
    client_id: Optional[str] = None
    api_key: str
    redirect_uris: List[str] = []
    allowed_scopes: List[str] = []
    allowed_grant_types: List[str] = []
    access_token_lifetime: int = 900
    refresh_token_lifetime: int = 604800
    is_active: bool
    is_confidential: bool = False

    class Config:
        from_attributes = True


# ── User Endpoint Permissions ─────────────────────────────────────────────────

class UserEndpointPermissionCreate(BaseModel):
    endpoint_id: UUID
    can_create: bool = False
    can_read: bool = False
    can_update: bool = False
    can_delete: bool = False
    can_execute: bool = False


class UserEndpointPermissionUpdate(BaseModel):
    can_create: Optional[bool] = None
    can_read: Optional[bool] = None
    can_update: Optional[bool] = None
    can_delete: Optional[bool] = None
    can_execute: Optional[bool] = None


class UserEndpointPermissionResponse(BaseModel):
    id: UUID
    user_id: UUID
    endpoint_id: UUID
    org_id: UUID
    can_create: bool
    can_read: bool
    can_update: bool
    can_delete: bool
    can_execute: bool
    granted_by: Optional[UUID]
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class EffectivePermissionResponse(BaseModel):
    """Aggregated effective permissions for a user on an endpoint."""
    endpoint_id: str
    endpoint_path: str
    endpoint_method: Optional[str]
    source: str   # "admin_override" | "direct" | "role" | "none"
    can_create: bool
    can_read: bool
    can_update: bool
    can_delete: bool
    can_execute: bool


# ── Application SSO Providers ─────────────────────────────────────────────────

class ApplicationSSOProviderCreate(BaseModel):
    provider: str = Field(..., description="google|microsoft|github|facebook|linkedin|saml|oidc")
    display_name: Optional[str] = None
    client_id: str = Field(..., min_length=1)
    client_secret: str = Field(..., min_length=1)
    tenant_id: Optional[str] = None     # Microsoft-specific
    redirect_uri: str = Field(..., min_length=1)
    scopes: List[str] = Field(default=["openid", "profile", "email"])
    extra_config: Dict[str, Any] = Field(default={})

    @field_validator("provider")
    @classmethod
    def validate_provider(cls, v: str) -> str:
        if v not in SSO_PROVIDERS:
            raise ValueError(f"provider must be one of {SSO_PROVIDERS}")
        return v


class ApplicationSSOProviderUpdate(BaseModel):
    display_name: Optional[str] = None
    client_id: Optional[str] = None
    client_secret: Optional[str] = None
    tenant_id: Optional[str] = None
    redirect_uri: Optional[str] = None
    scopes: Optional[List[str]] = None
    extra_config: Optional[Dict[str, Any]] = None
    is_active: Optional[bool] = None


class ApplicationSSOProviderResponse(BaseModel):
    id: UUID
    application_id: UUID
    provider: str
    display_name: Optional[str]
    redirect_uri: str
    scopes: List[str]
    is_active: bool
    created_at: datetime
    updated_at: datetime
    # Secrets are never returned; only existence is indicated
    has_client_id: bool = True
    has_client_secret: bool = True
    has_tenant_id: bool = False


# ── Password ──────────────────────────────────────────────────────────────────

class ChangePasswordRequest(BaseModel):
    old_password: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=8)

    @field_validator("new_password")
    @classmethod
    def new_password_strength(cls, v: str) -> str:
        return _validate_password_strength(v)


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=8)

    @field_validator("new_password")
    @classmethod
    def new_password_strength(cls, v: str) -> str:
        return _validate_password_strength(v)


class ResetPasswordVerifyResponse(BaseModel):
    valid: bool
    email: Optional[str] = None
    message: Optional[str] = None


# ── MFA ───────────────────────────────────────────────────────────────────────

class MfaSetupResponse(BaseModel):
    credential_id: str
    totp_uri: str
    secret: str
    backup_codes: List[str]


class MfaVerifyRequest(BaseModel):
    credential_id: str
    code: str = Field(..., min_length=6, max_length=8)


class MfaChallengeRequest(BaseModel):
    mfa_token: str
    code: str = Field(..., min_length=6, max_length=8)


class MfaStatusResponse(BaseModel):
    enabled: bool
    type: Optional[str]
    last_used_at: Optional[datetime]


# ── Role Catalog ─────────────────────────────────────────────────────────────

class RoleCatalogCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = Field(None, max_length=500)
    role_ids: List[UUID] = Field(default=[], description="Role IDs to include in this catalog")


class RoleCatalogUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    description: Optional[str] = None
    is_active: Optional[bool] = None


class RoleCatalogEntryAdd(BaseModel):
    role_id: UUID


class RoleCatalogResponse(BaseModel):
    id: UUID
    organization_id: UUID
    name: str
    description: Optional[str]
    is_active: bool
    role_ids: List[UUID] = []
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


# ── Endpoint Catalog ──────────────────────────────────────────────────────────

class EndpointCatalogEntrySchema(BaseModel):
    endpoint_id: UUID
    can_create: bool = False
    can_read: bool = True
    can_update: bool = False
    can_delete: bool = False
    can_execute: bool = False


class EndpointCatalogCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = Field(None, max_length=500)
    entries: List[EndpointCatalogEntrySchema] = Field(default=[])


class EndpointCatalogUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    description: Optional[str] = None
    is_active: Optional[bool] = None


class EndpointCatalogResponse(BaseModel):
    id: UUID
    organization_id: UUID
    name: str
    description: Optional[str]
    is_active: bool
    entries: List[EndpointCatalogEntrySchema] = []
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


# ── Rate Limits ───────────────────────────────────────────────────────────────

class OrgRateLimitUpdate(BaseModel):
    requests_per_minute: Optional[int] = Field(None, ge=1, le=10000)
    login_attempts_per_minute: Optional[int] = Field(None, ge=1, le=100)
    register_attempts_per_minute: Optional[int] = Field(None, ge=1, le=100)


class OrgRateLimitResponse(BaseModel):
    org_id: UUID
    requests_per_minute: int
    login_attempts_per_minute: int
    register_attempts_per_minute: int
    updated_at: datetime

    class Config:
        from_attributes = True


# ── Identity Provider (legacy org-level) ──────────────────────────────────────

class IdentityProviderCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    type: str
    config: Dict[str, Any] = Field(default={})
    attribute_mapping: Dict[str, str] = Field(default={})
    auto_provision: bool = True
    default_role: str = Field("member", pattern=ROLE_PATTERN)


class IdentityProviderUpdate(BaseModel):
    name: Optional[str] = None
    config: Optional[Dict[str, Any]] = None
    attribute_mapping: Optional[Dict[str, str]] = None
    auto_provision: Optional[bool] = None
    default_role: Optional[str] = Field(None, pattern=ROLE_PATTERN)
    is_active: Optional[bool] = None


class IdentityProviderResponse(BaseModel):
    id: str
    name: str
    type: str
    is_active: bool
    auto_provision: bool
    default_role: str
    created_at: datetime
    updated_at: datetime


# ── Audit Log ─────────────────────────────────────────────────────────────────

class AuditLogResponse(BaseModel):
    id: str
    org_id: Optional[str]
    user_id: Optional[str]
    action: str
    resource_type: Optional[str]
    resource_id: Optional[str]
    ip_address: Optional[str]
    status: str
    details: Optional[Dict[str, Any]]
    created_at: datetime


# ── OAuth 2.0 ─────────────────────────────────────────────────────────────────

class OAuthTokenRequest(BaseModel):
    grant_type: str
    code: Optional[str] = None
    redirect_uri: Optional[str] = None
    client_id: Optional[str] = None
    client_secret: Optional[str] = None
    refresh_token: Optional[str] = None
    code_verifier: Optional[str] = None
    scope: Optional[str] = None


class OAuthTokenResponse(BaseModel):
    access_token: str
    token_type: str = "Bearer"
    expires_in: int
    refresh_token: Optional[str] = None
    scope: Optional[str] = None
    id_token: Optional[str] = None


# ── Entra ID ──────────────────────────────────────────────────────────────────

class EntraIDAuthorizationRequest(BaseModel):
    organization_id: UUID
    redirect_uri: str
    link_account: bool = False


class EntraIDAuthorizationResponse(BaseModel):
    authorization_url: str
    state: str


class EntraIDCallbackRequest(BaseModel):
    code: str
    state: str
    organization_id: UUID


class EntraIDUserInfo(BaseModel):
    id: str
    email: str
    name: Optional[str]


class LinkAccountRequest(BaseModel):
    entra_id: str


class UnlinkAccountRequest(BaseModel):
    pass


class EntraIDLoginResponse(BaseModel):
    message: str


# ── Health ────────────────────────────────────────────────────────────────────

class HealthResponse(BaseModel):
    status: str
    version: str
    environment: str


# ── Error ─────────────────────────────────────────────────────────────────────

class ErrorResponse(BaseModel):
    detail: str
    error_code: Optional[str] = None
