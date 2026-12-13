import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'

const consoleAccess = vi.fn()
const logout = vi.fn()
vi.mock('@/api/auth', () => ({ authApi: { consoleAccess: () => consoleAccess() } }))
vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ logout }) }))

import { ConsoleGate } from '@/components/ConsoleGate'

const show = () => render(<ConsoleGate><p>admin screens</p></ConsoleGate>)

describe('ConsoleGate', () => {
  beforeEach(() => { consoleAccess.mockReset(); logout.mockReset() })

  it('shows the console to an administrator', async () => {
    consoleAccess.mockResolvedValue({ allowed: true })
    show()
    expect(await screen.findByText('admin screens')).toBeInTheDocument()
  })

  it('tells anyone else the console is for administrators', async () => {
    consoleAccess.mockResolvedValue({ allowed: false })
    show()
    expect(await screen.findByText(/this console is for administrators/i)).toBeInTheDocument()
    expect(screen.queryByText('admin screens')).not.toBeInTheDocument()
  })

  it('keeps the console closed when the check fails', async () => {
    consoleAccess.mockRejectedValue(new Error('network'))
    show()
    expect(await screen.findByText(/this console is for administrators/i)).toBeInTheDocument()
  })
})
