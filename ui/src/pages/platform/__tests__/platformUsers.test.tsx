import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

const users = vi.fn()
const user = vi.fn()
const block = vi.fn()
const unblock = vi.fn()
const deleteAccount = vi.fn()
const restore = vi.fn()
vi.mock('@/api/platform', () => ({ platformApi: {
  users: (p: unknown) => users(p), user: (id: string) => user(id),
  block: (...a: unknown[]) => block(...a), unblock: (id: string) => unblock(id),
  deleteAccount: (...a: unknown[]) => deleteAccount(...a), restore: (id: string) => restore(id),
} }))

import { PlatformAccessContext } from '@/components/ConsoleGate'
import { PlatformUsersPage } from '@/pages/platform/PlatformUsersPage'
import { PlatformUserDetailPage } from '@/pages/platform/PlatformUserDetailPage'

function at(path: string, superUser = true) {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <PlatformAccessContext.Provider value={superUser}>
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route path="/platform/users" element={<PlatformUsersPage />} />
            <Route path="/platform/users/:userId" element={<PlatformUserDetailPage />} />
          </Routes>
        </MemoryRouter>
      </PlatformAccessContext.Provider>
    </QueryClientProvider>,
  )
}

const ama = {
  id: 'u1', email: 'ama@example.com', username: null, display_name: 'Ama', is_active: true, is_locked: false,
  is_blocked: false, blocked_reason: null, blocked_at: null, blocked_by: null, mfa_enabled: false,
  last_login_at: null, created_at: '2026-12-01T00:00:00Z', deletion_requested_at: null, erase_on: null,
  is_super_user: false, org_count: 2, erased_with_account: ['Just me'],
  memberships: [
    { org_id: 'f', org_name: 'Family', role: 'editor', is_active: true, is_default: false },
    { org_id: 'j', org_name: 'Just me', role: 'owner', is_active: false, is_default: true },
  ],
}

describe('All users', () => {
  beforeEach(() => { users.mockReset(); users.mockResolvedValue([{ ...ama }]) })

  it('searches by email and filters by state', async () => {
    at('/platform/users')
    expect(await screen.findByText('ama@example.com')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Search by email'), { target: { value: 'ama' } })
    fireEvent.click(screen.getByLabelText('Blocked'))
    fireEvent.click(screen.getByLabelText('Locked'))
    fireEvent.click(screen.getByLabelText('Deletion pending'))
    fireEvent.click(screen.getByLabelText('Inactive'))
    await waitFor(() => expect(users).toHaveBeenLastCalledWith(
      { email: 'ama', is_blocked: true, is_locked: true, deletion_pending: true, is_active: false }))
    expect(screen.getByRole('link', { name: /ama@example.com/ }).getAttribute('href')).toBe('/platform/users/u1')
  })

  it('is not shown to anyone else', () => {
    at('/platform/users', false)
    expect(screen.getByText('This page is for the platform administrator.')).toBeInTheDocument()
    expect(users).not.toHaveBeenCalled()
  })
})

describe('User detail', () => {
  beforeEach(() => {
    for (const f of [user, block, unblock, deleteAccount, restore]) f.mockReset()
    user.mockResolvedValue({ ...ama })
    block.mockResolvedValue({}); restore.mockResolvedValue({})
  })

  it('lists every membership with its role and state', async () => {
    at('/platform/users/u1')
    expect(await screen.findByRole('link', { name: 'Family' })).toHaveAttribute('href', '/platform/organizations/f')
    expect(screen.getByText('Editor')).toBeInTheDocument()
    expect(screen.getByText('Owner')).toBeInTheDocument()
    expect(screen.getByText('Inactive')).toBeInTheDocument()
  })

  it('needs a reason before blocking', async () => {
    at('/platform/users/u1')
    fireEvent.click(await screen.findByRole('button', { name: 'Block account' }))
    const confirm = screen.getByRole('button', { name: 'Block' })
    expect(confirm).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Reason for blocking'), { target: { value: 'spam' } })
    fireEvent.click(confirm)
    await waitFor(() => expect(block).toHaveBeenCalledWith('u1', 'spam'))
  })

  it('tells the admin the reason is shown to the person and when sessions end', async () => {
    at('/platform/users/u1')
    fireEvent.click(await screen.findByRole('button', { name: 'Block account' }))
    expect(screen.getByLabelText('Reason for blocking').getAttribute('placeholder')).toMatch(/shown to them when they try to sign in/i)
    expect(screen.getByText(/within 15 minutes/)).toBeInTheDocument()
  })

  it('offers neither block nor delete on the account of someone who runs the platform', async () => {
    user.mockResolvedValue({ ...ama, is_super_user: true })
    at('/platform/users/u1')
    expect(await screen.findByText(/runs the platform/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Block account' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Delete account' })).toBeNull()
  })

  it('says when the account will be erased and what goes with it before deleting', async () => {
    deleteAccount.mockResolvedValue({ erase_on: '2027-01-02T00:00:00Z', grace_days: 7, erased_with_account: ['Just me'] })
    at('/platform/users/u1')
    fireEvent.click(await screen.findByRole('button', { name: 'Delete account' }))
    expect(screen.getByText(/in 7 days/)).toBeInTheDocument()
    expect(screen.getByText(/no other active member/)).toBeInTheDocument()
    expect(screen.getByText(/Just me/, { selector: 'li' })).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Reason for deleting'), { target: { value: 'asked by email' } })
    fireEvent.click(screen.getByRole('button', { name: 'Close account' }))
    await waitFor(() => expect(deleteAccount).toHaveBeenCalledWith('u1', 'asked by email'))
  })

  it('names the organizations to hand over when the server refuses', async () => {
    deleteAccount.mockRejectedValue({ response: { status: 409, data: { detail: { code: 'hand_over_first', organizations: ['Family'] } } } })
    at('/platform/users/u1')
    fireEvent.click(await screen.findByRole('button', { name: 'Delete account' }))
    fireEvent.change(screen.getByLabelText('Reason for deleting'), { target: { value: 'x' } })
    fireEvent.click(screen.getByRole('button', { name: 'Close account' }))
    expect(await screen.findByText(/hand over these organizations first/i)).toBeInTheDocument()
    expect(screen.getByText('Family', { selector: 'li' })).toBeInTheDocument()
  })

  it('shows the erase date of a closed account and restores it', async () => {
    user.mockResolvedValue({ ...ama, is_active: false, deletion_requested_at: '2026-12-26T00:00:00Z', erase_on: '2027-01-02T00:00:00Z' })
    at('/platform/users/u1')
    expect(await screen.findByText(/will be erased on/i)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Delete account' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Restore account' }))
    await waitFor(() => expect(restore).toHaveBeenCalledWith('u1'))
  })
})
