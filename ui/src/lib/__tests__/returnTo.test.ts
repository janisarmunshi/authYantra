import { describe, expect, it } from 'vitest'
import { isAllowedReturnTo } from '@/lib/returnTo'

const ORIGINS = ['https://countpanda.com']

describe('isAllowedReturnTo', () => {
  it('accepts a URL on a registered origin', () => {
    expect(isAllowedReturnTo('https://countpanda.com/members?x=1', ORIGINS)).toBe(true)
  })
  it('rejects an unregistered origin', () => {
    expect(isAllowedReturnTo('https://evil.example/', ORIGINS)).toBe(false)
  })
  it('rejects suffix attacks', () => {
    expect(isAllowedReturnTo('https://countpanda.com.evil.com/', ORIGINS)).toBe(false)
  })
  it('rejects userinfo tricks', () => {
    expect(isAllowedReturnTo('https://countpanda.com@evil.com/', ORIGINS)).toBe(false)
  })
  it('rejects a different scheme or port', () => {
    expect(isAllowedReturnTo('http://countpanda.com/', ORIGINS)).toBe(false)
    expect(isAllowedReturnTo('https://countpanda.com:8443/', ORIGINS)).toBe(false)
  })
  it('rejects javascript: and other non-http schemes, even if listed', () => {
    expect(isAllowedReturnTo('javascript:alert(1)', ORIGINS)).toBe(false)
    expect(isAllowedReturnTo('javascript:alert(1)', ['null', 'javascript:'])).toBe(false)
    expect(isAllowedReturnTo('data:text/html,hi', ['null'])).toBe(false)
  })
  it('rejects empty, missing, relative and malformed values', () => {
    expect(isAllowedReturnTo(null, ORIGINS)).toBe(false)
    expect(isAllowedReturnTo('', ORIGINS)).toBe(false)
    expect(isAllowedReturnTo('/members', ORIGINS)).toBe(false)
    expect(isAllowedReturnTo('not a url', ORIGINS)).toBe(false)
  })
  it('rejects when no origins are known', () => {
    expect(isAllowedReturnTo('https://countpanda.com/', undefined)).toBe(false)
    expect(isAllowedReturnTo('https://countpanda.com/', [])).toBe(false)
  })
})
