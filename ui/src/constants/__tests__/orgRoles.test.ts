import { describe, expect, it } from 'vitest'
import { roleGroups, roleLabel, ROLE_HINTS, WORTHWISE_ROLES } from '../orgRoles'

describe('org roles', () => {
  it('offers editor and viewer, which CountPanda organizations need', () => {
    const flat = roleGroups({ includeOwner: true }).flatMap((g) => g.roles)
    expect(flat).toEqual(expect.arrayContaining(['owner', 'admin', 'editor', 'viewer']))
  })
  it('puts the CountPanda roles first, and holds back owner from an invite', () => {
    const invite = roleGroups({ includeOwner: false })
    expect(invite[0].label).toBe('CountPanda roles')
    expect(invite[0].roles).toEqual(['admin', 'editor', 'member', 'viewer', 'auditor'])
    expect(roleGroups({ includeOwner: true })[0].roles).toEqual(['owner', 'admin', 'editor', 'member', 'viewer', 'auditor'])
  })
  it('keeps the other roles for organizations that are not CountPanda tenants', () => {
    expect(roleGroups({ includeOwner: false })[1].roles).toEqual(['developer', 'billing'])
  })
  it('describes every CountPanda role and capitalises names', () => {
    for (const r of WORTHWISE_ROLES) expect(ROLE_HINTS[r]).toBeTruthy()
    expect(roleLabel('editor')).toBe('Editor')
  })
})
