import { apiClient } from './client'
import type { LoginRequest, LoginResponse, RegisterUserRequest, TokenResponse, OrgSummary, User } from '@/types'

export interface ResetTokenVerifyResponse {
  valid: boolean
  email?: string
  message?: string
}

export const authApi = {
  // the app's name for the access page; only answered for its registered return address
  clientInfo: (client_id: string, redirect_uri: string) =>
    apiClient.get<{ app_name: string }>('/oauth/client-info', { params: { client_id, redirect_uri } })
      .then((r) => r.data),

  login: (data: LoginRequest) =>
    apiClient.post<LoginResponse>('/auth/login', { email: data.email, password: data.password })
      .then((r) => r.data),

  // mfa_token and code are query parameters on the backend
  mfaChallenge: (mfa_token: string, code: string) =>
    apiClient.post<LoginResponse>('/auth/mfa-challenge', null, { params: { mfa_token, code } })
      .then((r) => r.data),

  register: (data: RegisterUserRequest) =>
    apiClient.post<{ message: string; user_id: string }>('/auth/register', data).then((r) => r.data),

  refreshToken: (refresh_token: string) =>
    apiClient.post<TokenResponse>('/auth/token/refresh', { refresh_token }).then((r) => r.data),

  revokeToken: (refresh_token: string) =>
    apiClient.post('/auth/token/revoke', { refresh_token }).then((r) => r.data),

  getMe: () => apiClient.get<User>('/auth/me').then((r) => r.data),

  myOrgs: () => apiClient.get<OrgSummary[]>('/auth/my-orgs').then((r) => r.data),
  requestNewInviteLink: (token: string) =>
    apiClient.post<{ sent: boolean }>('/auth/invites/request-new-link', { token }).then((r) => r.data),
  consoleAccess: () =>
    apiClient.get<{ allowed: boolean; super_user?: boolean; admin_orgs?: { id: string; name: string }[] }>('/auth/console-access').then((r) => r.data),

  switchOrg: (orgId: string) =>
    apiClient.post<TokenResponse>(`/auth/switch-org/${orgId}`).then((r) => r.data),

  setDefaultOrg: (orgId: string) =>
    apiClient.patch(`/auth/default-org/${orgId}`).then((r) => r.data),

  acceptInvite: (token: string) =>
    apiClient.post('/auth/accept-invite', { token }).then((r) => r.data),

  changePassword: (data: { old_password: string; new_password: string }) =>
    apiClient.post('/auth/change-password', data).then((r) => r.data),

  forgotPassword: (email: string) =>
    apiClient.post('/auth/forgot-password', { email }).then((r) => r.data),

  verifyResetToken: (token: string) =>
    apiClient.get<ResetTokenVerifyResponse>(`/auth/reset-password/verify/${token}`).then((r) => r.data),

  resetPassword: (token: string, new_password: string) =>
    apiClient.post('/auth/reset-password', { token, new_password }).then((r) => r.data),

  keepAccount: (token: string) =>
    apiClient.post<{ message: string; blocked?: boolean }>('/auth/deletion/cancel', { token }).then((r) => r.data),

  deactivateMe: () =>
    apiClient.patch('/auth/me/deactivate').then((r) => r.data),

  // ── Google OAuth 2.0 social login ──────────────────────────────────────────
  googleAuthorize: (redirect_uri: string, orgId?: string) =>
    apiClient
      .get<{ authorization_url: string; state: string }>('/auth/google/authorize', {
        params: { redirect_uri, ...(orgId ? { org_id: orgId } : {}) },
      })
      .then((r) => r.data),

  googleCallback: (code: string, state: string) =>
    apiClient
      .get<GoogleCallbackResponse>('/auth/google/callback', { params: { code, state } })
      .then((r) => r.data),
}

export interface GoogleCallbackResponse {
  access_token: string
  refresh_token: string
  token_type: string
  expires_in: number
  user_id: string
  email: string
  name?: string
  picture?: string
  organization_id?: string | null
}
