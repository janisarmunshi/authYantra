/**
 * Roles a member can hold in an organization.
 *
 * WorthWise organizations accept only owner, admin, editor and viewer (the server answers 400
 * "role must be one of owner, admin, editor, viewer" to anything else); the other roles are for
 * organizations that are not WorthWise tenants. Both groups are offered, WorthWise's first, and the
 * server has the last word.
 */
export const WORTHWISE_ROLES = ['owner', 'admin', 'editor', 'viewer'] as const
export const OTHER_ROLES = ['developer', 'auditor', 'billing', 'member'] as const

export const ROLE_HINTS: Record<string, string> = {
  owner: 'everything, including the organization itself',
  admin: 'everything except deleting the organization',
  editor: 'enter transactions and see reports',
  viewer: 'see reports only',
}

export const roleLabel = (role: string): string => role.charAt(0).toUpperCase() + role.slice(1)

export interface RoleGroup {
  label: string
  roles: string[]
}

/** The role choices, in groups. An invite cannot make someone an owner. */
export function roleGroups(opts: { includeOwner: boolean }): RoleGroup[] {
  return [
    { label: 'WorthWise roles', roles: WORTHWISE_ROLES.filter((r) => opts.includeOwner || r !== 'owner') },
    { label: 'Other roles', roles: [...OTHER_ROLES] },
  ]
}
