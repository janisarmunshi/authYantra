import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

const changePassword = vi.fn()
const logout = vi.fn()
vi.mock('@/api/auth', () => ({
  authApi: {
    getMe: () => Promise.resolve({ id: 'u1', email: 'a@example.com', mfa_enabled: false }),
    changePassword: (d: unknown) => changePassword(d),
  },
}))
vi.mock('@/api/mfa', () => ({ mfaApi: {} }))
vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ logout, user: { email: 'a@example.com' } }) }))

import { ProfilePage } from '@/pages/ProfilePage'

function Where() {
  const loc = useLocation()
  return <p>at {loc.pathname}{loc.search}</p>
}

describe('changing the password', () => {
  it('signs the console out, because every session ends with the old password', async () => {
    changePassword.mockResolvedValue({ message: 'ok' })
    const { container } = render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter initialEntries={['/profile']}>
          <Routes>
            <Route path="/profile" element={<ProfilePage />} />
            <Route path="/login" element={<Where />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const field = (name: string) => container.querySelector(`input[name="${name}"]`) as HTMLInputElement
    fireEvent.change(field('current_password'), { target: { value: 'old-pass-1' } })
    fireEvent.change(field('new_password'), { target: { value: 'Brand-New-Pass99' } })
    fireEvent.change(field('confirm_password'), { target: { value: 'Brand-New-Pass99' } })
    fireEvent.click(screen.getByRole('button', { name: /update password/i }))
    await screen.findByText('at /login?changed=1')
    await waitFor(() => expect(logout).toHaveBeenCalled())
  })
})
