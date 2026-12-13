import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'

const accept = vi.fn()
const logout = vi.fn()
const switchOrg = vi.fn()
const completeOrgSelection = vi.fn()
let auth = { isAuthenticated: true, isLoading: false, logout, completeOrgSelection }
const requestNew = vi.fn()
vi.mock('@/api/auth', () => ({ authApi: { acceptInvite: (t: string) => accept(t), switchOrg: (o: string) => switchOrg(o), requestNewInviteLink: (t: string) => requestNew(t) } }))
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
    expect(screen.queryByRole('link', { name: /go to authyantra/i })).not.toBeInTheDocument()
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

  it('offers a new link when the invitation expired, sent to the invited address', async () => {
    accept.mockRejectedValue({ response: { data: { detail: 'invite_expired' } } })
    requestNew.mockResolvedValue({ sent: true })
    open('/accept-invite?token=old1')
    expect(await screen.findByText(/this invitation has expired/i)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /send me a new link/i }))
    expect(await screen.findByText(/a new link is on its way/i)).toBeInTheDocument()
    expect(requestNew).toHaveBeenCalledWith('old1')
  })

  it('says to wait when too many links were asked for', async () => {
    accept.mockRejectedValue({ response: { data: { detail: 'invite_expired' } } })
    requestNew.mockRejectedValue({ response: { status: 429 } })
    open('/accept-invite?token=old2')
    fireEvent.click(await screen.findByRole('button', { name: /send me a new link/i }))
    expect(await screen.findByText(/try again in an hour/i)).toBeInTheDocument()
  })
})
