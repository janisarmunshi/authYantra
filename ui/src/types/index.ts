// ─── Organization ─────────────────────────────────────────────────────────────

export interface Organization {
  id: string
  name: string
  slug: string | null
  description: string | null
  entra_id_tenant_id: string | null
  entra_id_client_id: string | null
  is_active: boolean
  mfa_required: boolean
  /** Origins of redirect URIs of active apps linked to this org (GET /orgs/{id} only). */
  return_to_origins?: string[]
  created_at: string
  updated_at: string
}

export interface OrgSummary {
  id: string
  name: string
  role: string
  is_default: boolean
}

export interface OrgMember {
  user_id: string
  email: string
  username: string | null
  display_name: string | null
  role: string
  is_active: boolean
  is_default: boolean
  invited_by: string | null
  invited_at: string | null
  joined_at: string
}

export interface OrgInvite {
  id: string
  invited_email: string
  role: string
  invite_type: 'membership' | 'signup'
  expires_at: string
  accepted_at: string | null
  expired?: boolean
}

export interface CreateOrganizationRequest {
  name: string
  description?: string
}

export interface UpdateOrganizationRequest {
  name?: string
  description?: string
  mfa_required?: boolean
  allowed_email_domains?: string[]
}

export interface UpdateEntraIdRequest {
  tenant_id: string
  client_id: string
  client_secret: string
}

export type MembershipRole = 'owner' | 'admin' | 'editor' | 'viewer' | 'developer' | 'auditor' | 'billing' | 'member'

// ─── Identity Providers ───────────────────────────────────────────────────────

export type IdpType = 'google' | 'github' | 'microsoft' | 'facebook' | 'linkedin' | 'saml' | 'oidc' | 'magic_link'

export interface IdentityProvider {
  id: string
  name: string
  type: IdpType
  is_active: boolean
  auto_provision: boolean
  default_role: MembershipRole
  created_at: string
  updated_at: string
}

// ─── Application SSO Providers ────────────────────────────────────────────────

export type SSOProviderType = 'google' | 'microsoft' | 'github' | 'facebook' | 'linkedin' | 'saml' | 'oidc'

export interface ApplicationSSOProvider {
  id: string
  application_id: string
  provider: SSOProviderType
  display_name: string | null
  redirect_uri: string
  scopes: string[]
  is_active: boolean
  has_client_id: boolean
  has_client_secret: boolean
  has_tenant_id: boolean
  created_at: string
  updated_at: string
}

export interface CreateSSOProviderRequest {
  provider: SSOProviderType
  display_name?: string
  client_id: string
  client_secret: string
  tenant_id?: string
  redirect_uri: string
  scopes?: string[]
  extra_config?: Record<string, unknown>
}

export interface UpdateSSOProviderRequest {
  display_name?: string
  client_id?: string
  client_secret?: string
  tenant_id?: string
  redirect_uri?: string
  scopes?: string[]
  extra_config?: Record<string, unknown>
  is_active?: boolean
}

// ─── Users ────────────────────────────────────────────────────────────────────

export interface User {
  id: string
  organization_id: string | null
  email: string
  email_verified: boolean
  username: string | null
  display_name: string | null
  avatar_url: string | null
  is_active: boolean
  is_locked: boolean
  mfa_enabled: boolean
  entra_id: string | null
  last_login_at: string | null
  created_at: string
  updated_at: string
}

export interface RegisterUserRequest {
  email: string
  password: string
  username?: string
  invite_token?: string
}

export interface LoginRequest {
  email: string
  password: string
  mfa_code?: string
}

export interface ChangePasswordRequest {
  old_password: string
  new_password: string
}

// ─── Tokens ───────────────────────────────────────────────────────────────────

export interface TokenResponse {
  access_token: string
  refresh_token: string
  token_type: string
}

export interface LoginResponse extends TokenResponse {
  expires_in: number
  org_id: string | null
  needs_org_selection: boolean
  organizations: OrgSummary[]
  mfa_required: boolean
  mfa_token: string | null
}

export interface TokenPayload {
  sub: string
  org_id: string | null
  roles: string[]
  type: string
  exp: number
  iat: number
}

// ─── Roles ────────────────────────────────────────────────────────────────────

export interface CrudxFlags {
  create: boolean
  read: boolean
  update: boolean
  delete: boolean
  execute: boolean
}

export interface Role {
  id: string
  organization_id: string
  name: string
  description: string | null
  permissions: Record<string, CrudxFlags>
  is_active: boolean
  is_system: boolean
  created_at: string
  updated_at: string
}

export interface CreateRoleRequest {
  name: string
  description?: string
  permissions: Record<string, Partial<CrudxFlags>>
}

export interface UpdateRoleRequest {
  name?: string
  description?: string
  permissions?: Record<string, Partial<CrudxFlags>>
  is_active?: boolean
}

// ─── Apps ─────────────────────────────────────────────────────────────────────

export interface RegisteredApp {
  id: string
  organization_id: string
  app_name: string
  app_type: 'web' | 'desktop' | 'mobile' | 'service'
  slug: string | null
  description: string | null
  client_id: string | null
  api_key: string
  redirect_uris: string[]
  allowed_scopes: string[]
  allowed_grant_types: string[]
  access_token_lifetime: number
  refresh_token_lifetime: number
  is_active: boolean
  is_confidential: boolean
  created_at: string
  updated_at: string
}

export interface CreateAppRequest {
  app_name: string
  app_type: 'web' | 'desktop' | 'mobile' | 'service'
  slug?: string
  description?: string
  client_id?: string
  redirect_uris: string[]
  allowed_scopes?: string[]
  allowed_grant_types?: string[]
  is_confidential?: boolean
}

export interface UpdateAppRequest {
  app_name?: string
  description?: string
  client_id?: string
  redirect_uris?: string[]
  allowed_scopes?: string[]
  allowed_grant_types?: string[]
  is_active?: boolean
  is_confidential?: boolean
}

// ─── Endpoints ────────────────────────────────────────────────────────────────

export interface RegisteredEndpoint {
  id: string
  organization_id: string
  application_id: string | null
  name: string | null
  code: string | null
  endpoint: string
  method: string | null
  actions: string[]
  description: string | null
  is_active: boolean
  created_at: string
  updated_at: string
}

export interface RegisterEndpointRequest {
  name?: string
  code?: string
  endpoint: string
  method?: string
  application_id?: string
  actions?: string[]
  description?: string
}

// ─── Permissions ──────────────────────────────────────────────────────────────

export interface UserEndpointPermission {
  id: string
  user_id: string
  endpoint_id: string
  org_id: string
  can_create: boolean
  can_read: boolean
  can_update: boolean
  can_delete: boolean
  can_execute: boolean
  granted_by: string | null
  created_at: string
  updated_at: string
}

export interface CreatePermissionRequest {
  endpoint_id: string
  can_create?: boolean
  can_read?: boolean
  can_update?: boolean
  can_delete?: boolean
  can_execute?: boolean
}

export interface UpdatePermissionRequest {
  can_create?: boolean
  can_read?: boolean
  can_update?: boolean
  can_delete?: boolean
  can_execute?: boolean
}

export interface EffectivePermission {
  endpoint_id: string
  endpoint_path: string
  endpoint_method: string | null
  source: 'admin_override' | 'direct' | 'role' | 'none'
  can_create: boolean
  can_read: boolean
  can_update: boolean
  can_delete: boolean
  can_execute: boolean
}

// ─── MFA ──────────────────────────────────────────────────────────────────────

export interface MfaSetupResponse {
  credential_id: string
  totp_uri: string
  secret: string
  backup_codes: string[]
}

export interface MfaStatus {
  enabled: boolean
  type: string | null
  last_used_at: string | null
}

// ─── Audit Log ────────────────────────────────────────────────────────────────

export interface AuditLog {
  id: string
  org_id: string | null
  user_id: string | null
  action: string
  resource_type: string | null
  resource_id: string | null
  ip_address: string | null
  status: 'success' | 'failure'
  details: Record<string, unknown> | null
  created_at: string
}

// ─── Auth Context ─────────────────────────────────────────────────────────────

export interface AuthUser {
  user_id: string
  org_id: string | null
  email: string
  roles: string[]
}
