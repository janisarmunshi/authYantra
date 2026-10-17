import { describe, expect, it, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

vi.mock('@/api/organizations', () => ({
  organizationsApi: {
    getById: vi.fn().mockResolvedValue({
      id: 'org-1', name: 'Acme', description: null,
      return_to_origins: ['https://worthwise.marketmantra.tech'],
    }),
    listMembers: vi.fn().mockResolvedValue([]),
    listInvites: vi.fn().mockResolvedValue([]),
  },
}))
vi.mock('@/api/roles', () => ({ rolesApi: {} }))
vi.mock('@/api/endpoints', () => ({ endpointsApi: {} }))
vi.mock('@/api/auth', () => ({ authApi: {} }))
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: { user_id: 'u1', org_id: 'org-1', email: 'a@b.c', roles: [] } }),
}))

import { OrganizationDetailPage } from '@/pages/organizations/OrganizationDetailPage'

function renderAt(search: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[`/organizations/org-1${search}`]}>
        <Routes>
          <Route path="/organizations/:orgId" element={<OrganizationDetailPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('OrganizationDetailPage return_to', () => {
  beforeEach(() => vi.clearAllMocks())

  it('shows a back link for a registered origin', async () => {
    renderAt('?return_to=https://worthwise.marketmantra.tech/members')
    const link = await screen.findByRole('link', { name: /back to worthwise\.marketmantra\.tech/i })
    expect(link).toHaveAttribute('href', 'https://worthwise.marketmantra.tech/members')
  })

  it('shows no back link for an unregistered origin', async () => {
    renderAt('?return_to=https://evil.example/')
    await screen.findByText('Acme')
    expect(screen.queryByRole('link', { name: /back to/i })).toBeNull()
  })

  it('shows no back link for a javascript: URL', async () => {
    renderAt('?return_to=javascript:alert(1)')
    await screen.findByText('Acme')
    expect(screen.queryByRole('link', { name: /back to/i })).toBeNull()
  })
})
