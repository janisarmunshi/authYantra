import { apiClient } from './client'
import type {
  UserEndpointPermission, CreatePermissionRequest,
  UpdatePermissionRequest, EffectivePermission,
} from '@/types'

export const permissionsApi = {
  list: (orgId: string, userId: string) =>
    apiClient.get<UserEndpointPermission[]>(
      `/orgs/${orgId}/users/${userId}/permissions`
    ).then((r) => r.data),

  grant: (orgId: string, userId: string, data: CreatePermissionRequest) =>
    apiClient.post<UserEndpointPermission>(
      `/orgs/${orgId}/users/${userId}/permissions`, data
    ).then((r) => r.data),

  update: (orgId: string, userId: string, permId: string, data: UpdatePermissionRequest) =>
    apiClient.patch<UserEndpointPermission>(
      `/orgs/${orgId}/users/${userId}/permissions/${permId}`, data
    ).then((r) => r.data),

  revoke: (orgId: string, userId: string, permId: string) =>
    apiClient.delete(
      `/orgs/${orgId}/users/${userId}/permissions/${permId}`
    ).then((r) => r.data),

  getEffective: (orgId: string, userId: string, endpointId?: string) =>
    apiClient.get<EffectivePermission[]>(
      `/orgs/${orgId}/users/${userId}/effective-permissions`,
      { params: endpointId ? { endpoint_id: endpointId } : {} }
    ).then((r) => r.data),
}
