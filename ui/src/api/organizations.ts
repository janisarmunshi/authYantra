import type { AppCatalog } from '@/lib/roleCatalog'
import { apiClient } from './client'
import type {
  Organization, CreateOrganizationRequest, UpdateOrganizationRequest,
  UpdateEntraIdRequest, RegisteredApp, CreateAppRequest, UpdateAppRequest,
  OrgMember, OrgInvite, ApplicationSSOProvider,
  CreateSSOProviderRequest, UpdateSSOProviderRequest,
  IdentityProvider,
} from '@/types'

export const organizationsApi = {
  // ── Organizations ──────────────────────────────────────────────────────────
  create: (data: CreateOrganizationRequest) =>
    apiClient.post<Organization & { access_token: string; refresh_token: string; expires_in: number }>(
      '/orgs', data
    ).then((r) => r.data),

  getById: (orgId: string) =>
    apiClient.get<Organization>(`/orgs/${orgId}`).then((r) => r.data),

  update: (orgId: string, data: UpdateOrganizationRequest) =>
    apiClient.patch<Organization>(`/orgs/${orgId}`, data).then((r) => r.data),

  updateEntraId: (orgId: string, data: UpdateEntraIdRequest) =>
    apiClient.patch<Organization>(`/orgs/${orgId}/entra`, data).then((r) => r.data),

  deleteOrg: (orgId: string) =>
    apiClient.delete(`/orgs/${orgId}`).then((r) => r.data),

  // ── Members ────────────────────────────────────────────────────────────────
  listMembers: (orgId: string) =>
    apiClient.get<OrgMember[]>(`/orgs/${orgId}/members`).then((r) => r.data),

  addMember: (orgId: string, email: string, role: string) =>
    apiClient.post(`/orgs/${orgId}/members`, { email, role }).then((r) => r.data),

  updateMembership: (orgId: string, userId: string, data: { role?: string; is_active?: boolean }) =>
    apiClient.patch(`/orgs/${orgId}/members/${userId}`, data).then((r) => r.data),

  removeMember: (orgId: string, userId: string) =>
    apiClient.delete(`/orgs/${orgId}/members/${userId}`).then((r) => r.data),

  // ── Invites ────────────────────────────────────────────────────────────────
  invite: (orgId: string, email: string, role: string) =>
    apiClient.post<OrgInvite>(`/orgs/${orgId}/invite`, { email, role }).then((r) => r.data),

  resendInvite: (orgId: string, inviteId: string) =>
    apiClient.post<OrgInvite>(`/orgs/${orgId}/invites/${inviteId}/resend`).then((r) => r.data),
  roleCatalogs: (orgId: string) =>
    apiClient.get<AppCatalog[]>(`/orgs/${orgId}/role-catalogs`).then((r) => r.data),
  putRolePermissions: (orgId: string, appId: string, role: string, permissions: string[]) =>
    apiClient.put(`/orgs/${orgId}/apps/${appId}/role-permissions/${encodeURIComponent(role)}`, { permissions }).then((r) => r.data),
  deleteRolePermissions: (orgId: string, appId: string, role: string) =>
    apiClient.delete(`/orgs/${orgId}/apps/${appId}/role-permissions/${encodeURIComponent(role)}`).then((r) => r.data),
  listInvites: (orgId: string) =>
    apiClient.get<OrgInvite[]>(`/orgs/${orgId}/invites`).then((r) => r.data),

  // ── Apps ───────────────────────────────────────────────────────────────────
  listApps: (orgId: string) =>
    apiClient.get<RegisteredApp[]>(`/orgs/${orgId}/apps`).then((r) => r.data),

  createApp: (orgId: string, data: CreateAppRequest) =>
    apiClient.post<RegisteredApp>(`/orgs/${orgId}/apps`, data).then((r) => r.data),

  updateApp: (orgId: string, appId: string, data: UpdateAppRequest) =>
    apiClient.patch<RegisteredApp>(`/orgs/${orgId}/apps/${appId}`, data).then((r) => r.data),

  deleteApp: (orgId: string, appId: string) =>
    apiClient.delete(`/orgs/${orgId}/apps/${appId}`).then((r) => r.data),

  getApp: (orgId: string, appId: string) =>
    apiClient.get<RegisteredApp>(`/orgs/${orgId}/apps/${appId}`).then((r) => r.data),

  // ── SSO Providers (per-app) ────────────────────────────────────────────────
  listSSOProviders: (orgId: string, appId: string) =>
    apiClient.get<ApplicationSSOProvider[]>(`/orgs/${orgId}/apps/${appId}/sso`).then((r) => r.data),

  createSSOProvider: (orgId: string, appId: string, data: CreateSSOProviderRequest) =>
    apiClient.post<ApplicationSSOProvider>(`/orgs/${orgId}/apps/${appId}/sso`, data).then((r) => r.data),

  updateSSOProvider: (orgId: string, appId: string, ssoId: string, data: UpdateSSOProviderRequest) =>
    apiClient.patch<ApplicationSSOProvider>(`/orgs/${orgId}/apps/${appId}/sso/${ssoId}`, data).then((r) => r.data),

  deleteSSOProvider: (orgId: string, appId: string, ssoId: string) =>
    apiClient.delete(`/orgs/${orgId}/apps/${appId}/sso/${ssoId}`).then((r) => r.data),

  // ── Identity Providers (legacy org-level) ──────────────────────────────────
  listIdps: (orgId: string) =>
    apiClient.get<IdentityProvider[]>(`/orgs/${orgId}/idps`).then((r) => r.data),
}
