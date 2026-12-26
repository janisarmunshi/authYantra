import { describe, expect, it, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

const clientInfo = vi.fn()
vi.mock('@/api/auth', () => ({ authApi: { clientInfo: (...a: unknown[]) => clientInfo(...a) } }))
vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ login: vi.fn() }) }))

import { OAuthConsentPage } from '@/pages/oauth/OAuthConsentPage'

const page = () => render(
  <MemoryRouter initialEntries={['/oauth/consent?client_id=client_aHGn42&redirect_uri=https://x.test/cb']}>
    <OAuthConsentPage />
  </MemoryRouter>,
)

describe('access page names the app', () => {
  beforeEach(() => { sessionStorage.clear(); localStorage.clear(); clientInfo.mockReset() })

  it('shows the app name, not its client id', async () => {
    clientInfo.mockResolvedValue({ app_name: 'CountPanda' })
    page()
    expect((await screen.findAllByText('CountPanda')).length).toBeGreaterThan(0)
    expect(screen.queryByText('client_aHGn42')).toBeNull()
    expect(clientInfo).toHaveBeenCalledWith('client_aHGn42', 'https://x.test/cb')
  })

  it('falls back to the client id when the name cannot be looked up', async () => {
    clientInfo.mockRejectedValue(new Error('404'))
    page()
    expect((await screen.findAllByText('client_aHGn42')).length).toBeGreaterThan(0)
  })
})
