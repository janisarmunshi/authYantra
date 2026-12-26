import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

const orgs = vi.fn()
const orgDetail = vi.fn()
const listInvites = vi.fn()
const updateMembership = vi.fn()
const removeMember = vi.fn()
vi.mock('@/api/platform', () => ({ platformApi: { orgs: (p: unknown) => orgs(p), orgDetail: (id: string) => orgDetail(id) } }))
vi.mock('@/api/organizations', () => ({ organizationsApi: {
  listInvites: (id: string) => listInvites(id),
  updateMembership: (...a: unknown[]) => updateMembership(...a),
  removeMember: (...a: unknown[]) => removeMember(...a),
} }))
vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ logout: vi.fn(), user: null }) }))

import { PlatformAccessContext } from '@/components/ConsoleGate'
import { Sidebar } from '@/components/layout/Sidebar'
import { PlatformOrganizationsPage } from '@/pages/platform/PlatformOrganizationsPage'
import { PlatformOrganizationDetailPage } from '@/pages/platform/PlatformOrganizationDetailPage'

function at(path: string, ui: React.ReactNode, superUser = true) {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <PlatformAccessContext.Provider value={superUser}>
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route path="/platform/organizations" element={ui} />
            <Route path="/platform/organizations/:orgId" element={ui} />
            <Route path="*" element={ui} />
          </Routes>
        </MemoryRouter>
      </PlatformAccessContext.Provider>
    </QueryClientProvider>,
  )
}

describe('Platform menu', () => {
  it('is shown only to the platform super user', () => {
    const { unmount } = at('/', <Sidebar />, false)
    expect(screen.queryByText('All organizations')).toBeNull()
    unmount()
    at('/', <Sidebar />, true)
    expect(screen.getByText('All organizations')).toBeInTheDocument()
    expect(screen.getByText('All users')).toBeInTheDocument()
  })
})

describe('All organizations', () => {
  beforeEach(() => {
    orgs.mockResolvedValue([
      { id: 'p', name: 'Platform', slug: 'p', is_active: true, member_count: 1, is_platform: true },
      { id: 'f', name: 'Family', slug: 'f', is_active: true, member_count: 3, is_platform: false },
      { id: 'j', name: 'Just me', slug: 'j', is_active: true, member_count: 1, is_platform: false },
    ])
  })

  it('hides one-person organizations until asked, and labels the platform organization', async () => {
    at('/platform/organizations', <PlatformOrganizationsPage />)
    expect(await screen.findByText('Family')).toBeInTheDocument()
    expect(screen.getByText('Platform')).toBeInTheDocument()
    expect(screen.getByText('Platform organization')).toBeInTheDocument()
    expect(screen.queryByText('Just me')).toBeNull()
    fireEvent.click(screen.getByLabelText('Hide one-person organizations'))
    expect(screen.getByText('Just me')).toBeInTheDocument()
  })

  it('is not shown to anyone else', () => {
    at('/platform/organizations', <PlatformOrganizationsPage />, false)
    expect(screen.getByText('This page is for the platform administrator.')).toBeInTheDocument()
    expect(orgs).not.toHaveBeenCalled()
  })
})

describe('Organization detail', () => {
  beforeEach(() => {
    updateMembership.mockReset(); removeMember.mockReset()
    updateMembership.mockResolvedValue({}); removeMember.mockResolvedValue({})
    listInvites.mockResolvedValue([])
    orgDetail.mockResolvedValue({
      id: 'f', name: 'Family', slug: 'f', is_active: true, member_count: 2, active_member_count: 2,
      members: [{ user_id: 'u1', email: 'ama@example.com', display_name: 'Ama', role: 'editor', is_active: true }],
      apps: [], recent_activity: [],
    })
  })

  it('lists members with their role, links each to their user page, and changes or removes them', async () => {
    at('/platform/organizations/f', <PlatformOrganizationDetailPage />)
    const link = await screen.findByRole('link', { name: /ama@example.com/ })
    expect(link.getAttribute('href')).toBe('/platform/users/u1')
    fireEvent.change(screen.getByLabelText('Role for ama@example.com'), { target: { value: 'viewer' } })
    await waitFor(() => expect(updateMembership).toHaveBeenCalledWith('f', 'u1', { role: 'viewer' }))
    fireEvent.click(screen.getByRole('button', { name: 'Deactivate ama@example.com' }))
    await waitFor(() => expect(updateMembership).toHaveBeenCalledWith('f', 'u1', { is_active: false }))
    fireEvent.click(screen.getByRole('button', { name: 'Remove ama@example.com' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Yes, remove' }))
    await waitFor(() => expect(removeMember).toHaveBeenCalledWith('f', 'u1'))
  })
})
