import { beforeEach, describe, expect, it, vi } from 'vitest'

const googleAuthorize = vi.fn()
vi.mock('@/api/auth', () => ({ authApi: { googleAuthorize: (...a: unknown[]) => googleAuthorize(...a) } }))

import { GOOGLE_STATE_KEY, PENDING_CONSENT_KEY, startGoogleLogin } from '@/lib/googleLogin'

describe('startGoogleLogin', () => {
  beforeEach(() => {
    sessionStorage.clear()
    googleAuthorize.mockResolvedValue({ authorization_url: '#google', state: 's1' })
  })

  it('clears a stale pending consent when started from the login page', async () => {
    sessionStorage.setItem(PENDING_CONSENT_KEY, `${window.location.origin}/oauth/consent?client_id=old`)
    await startGoogleLogin()
    expect(sessionStorage.getItem(PENDING_CONSENT_KEY)).toBeNull()
    expect(sessionStorage.getItem(GOOGLE_STATE_KEY)).toBe('s1')
  })

  it('stores the consent URL to resume when started from the consent page', async () => {
    const url = `${window.location.origin}/oauth/consent?client_id=c1`
    await startGoogleLogin({ resumeConsentUrl: url })
    expect(sessionStorage.getItem(PENDING_CONSENT_KEY)).toBe(url)
  })
})
