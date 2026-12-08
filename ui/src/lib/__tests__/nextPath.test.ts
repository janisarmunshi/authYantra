import { describe, expect, it } from 'vitest'
import { loginFor, safeNextPath } from '../nextPath'

describe('safeNextPath', () => {
  it('keeps a path inside the console, query included', () => {
    expect(safeNextPath('/accept-invite?token=abc')).toBe('/accept-invite?token=abc')
    expect(safeNextPath('/organizations/1')).toBe('/organizations/1')
  })
  it('refuses anything that could lead to another site', () => {
    for (const bad of ['https://evil.example', '//evil.example', '/' + String.fromCharCode(92) + 'evil.example', 'javascript:alert(1)', 'accept-invite', '', null, undefined]) {
      expect(safeNextPath(bad as string | null | undefined)).toBeNull()
    }
  })
  it('builds a sign-in address that returns to the page', () => {
    expect(loginFor('/accept-invite?token=a b')).toBe('/login?next=%2Faccept-invite%3Ftoken%3Da%20b')
    expect(safeNextPath(new URLSearchParams(loginFor('/accept-invite?token=a b').split('?')[1]).get('next'))).toBe('/accept-invite?token=a b')
  })
})
