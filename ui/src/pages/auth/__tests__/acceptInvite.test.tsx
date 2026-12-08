import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'

const accept = vi.fn()
const logout = vi.fn()
const switchOrg = vi.fn()
const completeOrgSelection = vi.fn()
let auth = { isAuthenticated: true, isLoading: false, logout, completeOrgSelection }
vi.mock('@/api/auth', () => ({ authApi: { acceptInvite: (t: string) => accept(t), switchOrg: (o: string) => switchOrg(o) } }))
vi.mock('@/context/AuthContext', () => ({ useAuth: () => auth }))

import { AcceptInvitePage } from '@/pages/auth/AcceptInvitePage'

function Where() {
  const l = useLocation()
  return <p data-testid="where">{l.pathname + l.search}</p>
}

const open = (url: string) =>
  render(
    <MemoryRouter initialEntries={[url]}>
      <Routes>
        <Route path="/accept-invite" element={<AcceptInvitePage />} />
        <Route path="*" element={<Where />} />
      </Routes>
    </MemoryRouter>,
  )

describe('AcceptInvitePage', () => {
  beforeEach(() => {
    accept.mockReset(); logout.mockReset(); switchOrg.mockReset(); completeOrgSelection.mockReset()
    auth = { isAuthenticated: true, isLoading: false, logout, completeOrgSelection }
  })

  it('accepts the invitation once for the signed-in person and says they joined', async () => {
    accept.mockResolvedValue({ message: 'You have joined the organization' })
    open('/accept-invite?token=tok123')
    expect(await screen.findByText(/you have joined the organization/i)).toBeInTheDocument()
    expect(accept).toHaveBeenCalledTimes(1)
    expect(accept).toHaveBeenCalledWith('tok123')
    expect(screen.getByRole('link', { name: /go to authyantra/i })).toBeInTheDocument()
  })

  it('moves the session into the organization they just joined', async () => {
    accept.mockResolvedValue({ message: 'ok', org_id: 'org-1' })
    switchOrg.mockResolvedValue({ access_token: 'a2', refresh_token: 'r2' })
    open('/accept-invite?token=tok123')
    expect(await screen.findByText(/you have joined the organization/i)).toBeInTheDocument()
    expect(switchOrg).toHaveBeenCalledWith('org-1')
    expect(completeOrgSelection).toHaveBeenCalledWith('a2', 'r2')
  })

  it('still welcomes them if the session cannot be moved', async () => {
    accept.mockResolvedValue({ message: 'ok', org_id: 'org-1' })
    switchOrg.mockRejectedValue(new Error('nope'))
    open('/accept-invite?token=tok123')
    expect(await screen.findByText(/you have joined the organization/i)).toBeInTheDocument()
    expect(completeOrgSelection).not.toHaveBeenCalled()
  })

  it('sends someone who is not signed in to sign in, and back here afterwards', async () => {
    auth = { isAuthenticated: false, isLoading: false, logout, completeOrgSelection }
    open('/accept-invite?token=tok123')
    const where = await screen.findByTestId('where')
    expect(where.textContent).toBe('/login?next=%2Faccept-invite%3Ftoken%3Dtok123')
    expect(accept).not.toHaveBeenCalled()
  })

  it('says so when the link has no token', async () => {
    open('/accept-invite')
    expect(await screen.findByRole('alert')).toHaveTextContent(/incomplete/i)
    expect(accept).not.toHaveBeenCalled()
  })

  it('explains a used or expired invitation', async () => {
    accept.mockRejectedValue({ response: { data: { detail: 'Invalid or already-used invite token' } } })
    open('/accept-invite?token=old')
    expect(await screen.findByRole('alert')).toHaveTextContent(/already-used/i)
  })

  it('lets someone signed in as the wrong person sign out', async () => {
    accept.mockRejectedValue({ response: { data: { detail: 'This invite was sent to a different email address' } } })
    open('/accept-invite?token=tok')
    const signOut = await screen.findByRole('button', { name: /sign out/i })
    signOut.click()
    expect(logout).toHaveBeenCalled()
  })
})
