import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

vi.mock('@/api/auth', () => ({ authApi: {} }))
vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ login: vi.fn() }) }))

import { OAuthConsentPage } from '@/pages/oauth/OAuthConsentPage'

describe('OAuthConsentPage', () => {
  it('offers Sign in, Register and Google when signed out', async () => {
    sessionStorage.clear()
    localStorage.clear()
    render(
      <MemoryRouter initialEntries={['/oauth/consent?client_id=c1&redirect_uri=https://x.test/cb']}>
        <OAuthConsentPage />
      </MemoryRouter>,
    )
    expect(await screen.findByRole('button', { name: 'Sign in' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Register' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /continue with google/i })).toBeInTheDocument()
  })
})
