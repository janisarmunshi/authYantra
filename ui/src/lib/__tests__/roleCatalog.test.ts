import { describe, expect, it } from 'vitest'
import { copyRole, roleGroupsFrom, roleNameError, toRoleName, PERMISSION_LABELS, type AppCatalog } from '@/lib/roleCatalog'

const catalog: AppCatalog = {
  app_id: 'a1', app_name: 'CountPanda',
  roles: [
    { role: 'owner', permissions: ['x'], builtin: true, customized: false, default_permissions: ['x'] },
    { role: 'editor', permissions: ['transaction.create'], builtin: true, customized: false, default_permissions: ['transaction.create'] },
    { role: 'accountant', permissions: ['transaction.journal'], builtin: false, customized: false, default_permissions: [] },
  ],
}

describe('roleGroupsFrom', () => {
  it("lists built-in roles then the org's own, owner only where allowed", () => {
    expect(roleGroupsFrom([catalog], { includeOwner: false })).toEqual([
      { label: 'CountPanda roles', roles: ['editor'] },
      { label: 'Your roles', roles: ['accountant'] },
    ])
    expect(roleGroupsFrom([catalog], { includeOwner: true })[0].roles).toEqual(['owner', 'editor'])
  })
  it('falls back to the generic roles when the org uses no app catalog', () => {
    expect(roleGroupsFrom([], { includeOwner: false }).map((g) => g.label)).toContain('Other roles')
  })
})

describe('copyRole', () => {
  it('starts a new role with the same permissions', () => {
    const c = copyRole(catalog.roles[1], 'senior-editor')
    expect(c).toEqual({ role: 'senior-editor', permissions: ['transaction.create'] })
    c.permissions.push('report.view')
    expect(catalog.roles[1].permissions).toEqual(['transaction.create'])
  })
})

describe('role names', () => {
  it('turns typed names into role names', () => {
    expect(toRoleName('  Senior Accountant ')).toBe('senior-accountant')
  })
  it('explains what is wrong with a name', () => {
    expect(roleNameError('', ['editor'])).toMatch(/name/i)
    expect(roleNameError('editor', ['editor'])).toMatch(/already/i)
    expect(roleNameError('9lives', [])).toMatch(/letter/i)
    expect(roleNameError('accountant', ['editor'])).toBeNull()
  })
})

describe('PERMISSION_LABELS', () => {
  it('covers the CountPanda permissions, each with a plain label', () => {
    const keys = PERMISSION_LABELS.map(([k]) => k)
    for (const p of ['transaction.create', 'transaction.journal', 'account.manage', 'report.view', 'transaction.view_shadow', 'member.manage']) {
      expect(keys).toContain(p)
    }
  })
})
