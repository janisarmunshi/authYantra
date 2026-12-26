import { apiClient } from './client'

/** The platform super user's view of every organization and account. The server refuses anyone else. */
export interface PlatformOrg {
  id: string
  name: string
  slug: string
  description?: string | null
  is_active: boolean
  member_count: number
  is_platform: boolean
  created_at?: string
}

export interface PlatformOrgDetail {
  id: string
  name: string
  slug: string
  is_active: boolean
  member_count: number
  active_member_count: number
  members: { user_id: string; email: string | null; display_name: string | null; role: string; is_active: boolean }[]
  apps: { id: string; app_name: string; is_active: boolean }[]
  recent_activity: { action: string; status: string; created_at: string }[]
}

export interface PlatformUserRow {
  id: string
  email: string
  display_name: string | null
  is_active: boolean
  is_locked: boolean
  is_blocked: boolean
  mfa_enabled: boolean
  last_login_at: string | null
  created_at: string
  deletion_requested_at: string | null
  org_count: number
}

export interface PlatformUser extends PlatformUserRow {
  username: string | null
  blocked_reason: string | null
  blocked_at: string | null
  blocked_by: string | null
  erase_on: string | null
  is_super_user: boolean
  erased_with_account: string[]
  memberships: { org_id: string; org_name: string; role: string; is_active: boolean; is_default: boolean }[]
}

export interface UserFilters {
  email?: string
  is_blocked?: boolean
  is_locked?: boolean
  deletion_pending?: boolean
  is_active?: boolean
}

export const platformApi = {
  orgs: (params: { search?: string } = {}) =>
    apiClient.get<PlatformOrg[]>('/admin/orgs', { params: { limit: 500, ...params } }).then((r) => r.data),
  orgDetail: (orgId: string) =>
    apiClient.get<PlatformOrgDetail>(`/admin/orgs/${orgId}/detail`).then((r) => r.data),
  users: (params: UserFilters = {}) =>
    apiClient.get<PlatformUserRow[]>('/admin/users', { params: { limit: 200, ...params } }).then((r) => r.data),
  user: (userId: string) =>
    apiClient.get<PlatformUser>(`/admin/users/${userId}`).then((r) => r.data),
  block: (userId: string, reason: string) =>
    apiClient.post(`/admin/users/${userId}/block`, { reason }).then((r) => r.data),
  unblock: (userId: string) =>
    apiClient.post(`/admin/users/${userId}/unblock`).then((r) => r.data),
  deleteAccount: (userId: string, reason: string) =>
    apiClient.post<{ erase_on: string; grace_days: number; erased_with_account: string[] }>(
      `/admin/users/${userId}/deletion`, { reason }).then((r) => r.data),
  restore: (userId: string) =>
    apiClient.post(`/admin/users/${userId}/restore`).then((r) => r.data),
}
