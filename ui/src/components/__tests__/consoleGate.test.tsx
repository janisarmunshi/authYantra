import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'

const consoleAccess = vi.fn()
const logout = vi.fn()
const switchOrg = vi.fn()
const completeOrgSelection = vi.fn()
vi.mock('@/api/auth', () => ({ authApi: { consoleAccess: () => consoleAccess(), switchOrg: (o: string) => switchOrg(o) } }))
vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ logout, completeOrgSelection }) }))

import { ConsoleGate, usePlatformAccess } from '@/components/ConsoleGate'

function PlatformFlag() { return <p>{usePlatformAccess() ? 'platform: yes' : 'platform: no'}</p> }

const show = () => render(<ConsoleGate><p>admin screens</p></ConsoleGate>)

describe('ConsoleGate', () => {
  beforeEach(() => { consoleAccess.mockReset(); logout.mockReset() })

  it('shows the console to an administrator', async () => {
    consoleAccess.mockResolvedValue({ allowed: true })
    show()
    expect(await screen.findByText('admin screens')).toBeInTheDocument()
  })

  it('tells the pages whether this is the platform super user', async () => {
    consoleAccess.mockResolvedValue({ allowed: true, super_user: true })
    const { unmount } = render(<ConsoleGate><PlatformFlag /></ConsoleGate>)
    expect(await screen.findByText('platform: yes')).toBeInTheDocument()
    unmount()
    consoleAccess.mockResolvedValue({ allowed: true })
    render(<ConsoleGate><PlatformFlag /></ConsoleGate>)
    expect(await screen.findByText('platform: no')).toBeInTheDocument()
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

  it('lets someone who manages another organization switch to it', async () => {
    consoleAccess.mockResolvedValue({ allowed: false, admin_orgs: [{ id: 'o2', name: 'Own books' }] })
    switchOrg.mockResolvedValue({ access_token: 'a', refresh_token: 'r' })
    show()
    fireEvent.click(await screen.findByRole('button', { name: /manage own books/i }))
    expect(await screen.findByText('admin screens')).toBeInTheDocument()
    expect(switchOrg).toHaveBeenCalledWith('o2')
    expect(completeOrgSelection).toHaveBeenCalledWith('a', 'r')
  })
})
