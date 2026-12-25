/**
 * Roles a member can hold in an organization, used when the org's own role catalog is not known.
 *
 * CountPanda organizations accept their catalog's roles: these built-in ones plus roles they create
 * (the server answers 400 to anything else and has the last word).
 */
export const WORTHWISE_ROLES = ['owner', 'admin', 'editor', 'member', 'viewer', 'auditor'] as const
export const OTHER_ROLES = ['developer', 'billing'] as const

export const ROLE_HINTS: Record<string, string> = {
  owner: 'everything, including the organization itself',
  admin: 'everything except deleting the organization',
  editor: 'enter transactions, create accounts, see reports',
  member: 'enter transactions with existing accounts',
  viewer: 'see reports only',
  auditor: 'journal entries without cash lines; full amounts only when switched on',
}

export const roleLabel = (role: string): string => role.charAt(0).toUpperCase() + role.slice(1)

export interface RoleGroup {
  label: string
  roles: string[]
}

/** The role choices, in groups. An invite cannot make someone an owner. */
export function roleGroups(opts: { includeOwner: boolean }): RoleGroup[] {
  return [
    { label: 'CountPanda roles', roles: WORTHWISE_ROLES.filter((r) => opts.includeOwner || r !== 'owner') },
    { label: 'Other roles', roles: [...OTHER_ROLES] },
  ]
}
