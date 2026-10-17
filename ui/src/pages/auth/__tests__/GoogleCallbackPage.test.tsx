import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

const googleCallback = vi.fn()
const login = vi.fn()
vi.mock('@/api/auth', () => ({ authApi: { googleCallback: (...a: unknown[]) => googleCallback(...a) } }))
vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ login }) }))

import { GoogleCallbackPage } from '@/pages/auth/GoogleCallbackPage'
import { GOOGLE_STATE_KEY } from '@/lib/googleLogin'

function renderAt(query: string) {
  return render(
    <MemoryRouter initialEntries={[`/oauth/google/callback?${query}`]}>
      <GoogleCallbackPage />
    </MemoryRouter>,
  )
}

describe('GoogleCallbackPage state check', () => {
  beforeEach(() => {
    sessionStorage.clear()
    googleCallback.mockReset()
    googleCallback.mockResolvedValue({ access_token: 'a', refresh_token: 'r' })
    login.mockReset()
  })

  it('refuses the callback when no state was stored (no exchange)', async () => {
    renderAt('code=c&state=attacker')
    expect(await screen.findByText(/state mismatch/i)).toBeInTheDocument()
    expect(googleCallback).not.toHaveBeenCalled()
    expect(login).not.toHaveBeenCalled()
  })

  it('refuses a mismatched state (no exchange)', async () => {
    sessionStorage.setItem(GOOGLE_STATE_KEY, 'mine')
    renderAt('code=c&state=attacker')
    expect(await screen.findByText(/state mismatch/i)).toBeInTheDocument()
    expect(googleCallback).not.toHaveBeenCalled()
  })

  it('exchanges the code when the stored state matches', async () => {
    sessionStorage.setItem(GOOGLE_STATE_KEY, 'mine')
    renderAt('code=c&state=mine')
    await vi.waitFor(() => expect(login).toHaveBeenCalledWith('a', 'r'))
    expect(googleCallback).toHaveBeenCalledWith('c', 'mine')
  })
})
