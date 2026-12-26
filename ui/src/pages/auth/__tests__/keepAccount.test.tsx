import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

const keepAccount = vi.fn()
vi.mock('@/api/auth', () => ({ authApi: { keepAccount: (t: string) => keepAccount(t) } }))

import { KeepAccountPage } from '@/pages/auth/KeepAccountPage'

const open = () => render(<MemoryRouter initialEntries={['/account/keep?token=t1']}><KeepAccountPage /></MemoryRouter>)

describe('Keep account page', () => {
  it('says the person can sign in again', async () => {
    keepAccount.mockResolvedValue({ message: 'kept', blocked: false })
    open()
    fireEvent.click(screen.getByRole('button', { name: /keep/i }))
    await screen.findByRole('heading', { name: 'Your account is kept' })
    expect(screen.getByText(/you can sign in again/i)).toBeInTheDocument()
  })

  it('does not promise a sign-in when an administrator has blocked the account', async () => {
    keepAccount.mockResolvedValue({ message: 'kept', blocked: true })
    open()
    fireEvent.click(screen.getByRole('button', { name: /keep/i }))
    await screen.findByRole('heading', { name: 'Your account is kept' })
    expect(screen.getByText(/blocked/i)).toBeInTheDocument()
    expect(screen.queryByText(/you can sign in again/i)).toBeNull()
  })
})
