import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

vi.mock('@/api/auth', () => ({ authApi: {} }))
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ login: vi.fn(), completeOrgSelection: vi.fn(), setPendingOrgs: vi.fn() }),
}))

import { LoginPage } from '@/pages/auth/LoginPage'

describe('sign-in page after a password change', () => {
  it('says why the person was signed out', () => {
    render(<MemoryRouter initialEntries={['/login?changed=1']}><LoginPage /></MemoryRouter>)
    expect(screen.getByText('Password changed. Sign in with your new password.')).toBeInTheDocument()
  })

  it('says nothing on an ordinary visit', () => {
    render(<MemoryRouter initialEntries={['/login']}><LoginPage /></MemoryRouter>)
    expect(screen.queryByText(/password changed/i)).toBeNull()
  })
})
