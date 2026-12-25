import { roleGroups, type RoleGroup } from '@/constants/orgRoles'

/** One role an organization can hand out in an app, as the server reports it. */
export interface CatalogRole {
  role: string
  permissions: string[]
  builtin: boolean
  /** A built-in role this organization changed for itself. */
  customized: boolean
  default_permissions: string[]
}

export interface AppCatalog {
  app_id: string
  app_name: string
  roles: CatalogRole[]
}

/** CountPanda permissions in the order they are offered, with plain labels. */
export const PERMISSION_LABELS: [string, string][] = [
  ['transaction.create', 'Enter transactions'],
  ['transaction.journal', 'Post journal entries without cash or bank lines'],
  ['account.manage', 'Create and change accounts'],
  ['instrument.manage', 'Manage investments and instruments'],
  ['report.view', 'See reports'],
  ['transaction.view_shadow', 'Full amounts, once switched on for the person in CountPanda'],
  ['budget.manage', 'Manage budgets'],
  ['project.manage', 'Manage projects'],
  ['vault.read', 'Open vaults'],
  ['vault.manage', 'Manage vaults'],
  ['member.manage', 'Manage members and their access'],
]

/** Role choices from the org's catalogs: built-in roles first, then the org's own. */
export function roleGroupsFrom(catalogs: AppCatalog[], opts: { includeOwner: boolean }): RoleGroup[] {
  if (!catalogs.length) return roleGroups(opts)
  const groups: RoleGroup[] = []
  const own: string[] = []
  for (const c of catalogs) {
    const builtin = c.roles.filter((r) => r.builtin && (opts.includeOwner || r.role !== 'owner')).map((r) => r.role)
    if (builtin.length) groups.push({ label: `${c.app_name} roles`, roles: builtin })
    for (const r of c.roles) if (!r.builtin && !own.includes(r.role)) own.push(r.role)
  }
  if (own.length) groups.push({ label: 'Your roles', roles: own })
  return groups
}

/** A new role that starts with another role's permissions. */
export const copyRole = (source: CatalogRole, name: string): { role: string; permissions: string[] } => ({
  role: name,
  permissions: [...source.permissions],
})

/** What someone types, as a role name: lowercase, spaces become dashes. */
export const toRoleName = (typed: string): string => typed.trim().toLowerCase().replace(/\s+/g, '-')

/** Why a role name can't be used, or null when it can. */
export function roleNameError(name: string, taken: string[]): string | null {
  if (!name) return 'Give the role a name.'
  if (taken.includes(name)) return 'A role with this name already exists.'
  if (!/^[a-z][a-z0-9_-]{0,49}$/.test(name)) return 'Start with a letter; use letters, digits, - or _ (up to 50).'
  return null
}
