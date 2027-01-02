import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

const announcementApps = vi.fn()
const announcements = vi.fn()
const createAnnouncement = vi.fn()
const editAnnouncement = vi.fn()
const publishAnnouncement = vi.fn()
const withdrawAnnouncement = vi.fn()
const resendAnnouncement = vi.fn()
vi.mock('@/api/platform', () => ({ platformApi: {
  announcementApps: () => announcementApps(),
  announcements: (id: string) => announcements(id),
  createAnnouncement: (...a: unknown[]) => createAnnouncement(...a),
  editAnnouncement: (...a: unknown[]) => editAnnouncement(...a),
  publishAnnouncement: (...a: unknown[]) => publishAnnouncement(...a),
  withdrawAnnouncement: (...a: unknown[]) => withdrawAnnouncement(...a),
  resendAnnouncement: (...a: unknown[]) => resendAnnouncement(...a),
} }))
vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ logout: vi.fn(), user: null }) }))

import { PlatformAccessContext } from '@/components/ConsoleGate'
import { Sidebar } from '@/components/layout/Sidebar'
import { PlatformAnnouncementsPage } from '@/pages/platform/PlatformAnnouncementsPage'

const APP = { id: 'app1', app_name: 'CountPanda', host: 'countpanda.com' }

function row(over: Record<string, unknown>) {
  return {
    id: 'a1', app_id: 'app1', kind: 'service', title: 'Planned downtime', body: 'Down 22:00-23:00 IST.',
    link_url: null, link_label: null, show_from: null, show_until: null, status: 'draft',
    delivery_status: 'not_sent', last_delivery_error: null, created_at: '2027-01-02T10:00:00',
    published_at: null, withdrawn_at: null, published_by_email: null, ...over,
  }
}

function show(ui: React.ReactNode, superUser = true) {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <PlatformAccessContext.Provider value={superUser}>
        <MemoryRouter>{ui}</MemoryRouter>
      </PlatformAccessContext.Provider>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  announcementApps.mockResolvedValue([APP])
  announcements.mockResolvedValue([])
})

describe('Announcements page', () => {
  it('hidden for non-superusers', () => {
    show(<PlatformAnnouncementsPage />, false)
    expect(screen.getByText('This page is for the platform administrator.')).toBeInTheDocument()
    expect(announcementApps).not.toHaveBeenCalled()
  })

  it('is in the Platform menu for the super user only', () => {
    const { unmount } = show(<Sidebar />, false)
    expect(screen.queryByText('Announcements')).toBeNull()
    unmount()
    show(<Sidebar />, true)
    expect(screen.getByText('Announcements')).toBeInTheDocument()
  })

  it('preselects the only app that takes announcements', async () => {
    show(<PlatformAnnouncementsPage />)
    await waitFor(() => expect(announcements).toHaveBeenCalledWith('app1'))
  })

  it('counter blocks 81-char title', async () => {
    show(<PlatformAnnouncementsPage />)
    const title = await screen.findByLabelText('Title')
    fireEvent.change(screen.getByLabelText('Body'), { target: { value: 'Body text' } })
    fireEvent.change(title, { target: { value: 'x'.repeat(80) } })
    expect(screen.getByText('80/80')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save draft' })).toBeEnabled()
    fireEvent.change(title, { target: { value: 'x'.repeat(81) } })
    expect(screen.getByText('81/80')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save draft' })).toBeDisabled()
  })

  it('blocks a link that is not on the app address', async () => {
    show(<PlatformAnnouncementsPage />)
    fireEvent.change(await screen.findByLabelText('Title'), { target: { value: 'Offer' } })
    fireEvent.change(screen.getByLabelText('Body'), { target: { value: 'Half price' } })
    fireEvent.change(screen.getByLabelText('Link address'), { target: { value: 'https://countpanda.com.evil.io/x' } })
    fireEvent.change(screen.getByLabelText('Link label'), { target: { value: 'Go' } })
    expect(screen.getByText(/must start with https:\/\/countpanda.com\//)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save draft' })).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Link address'), { target: { value: 'https://countpanda.com/pricing' } })
    expect(screen.getByRole('button', { name: 'Save draft' })).toBeEnabled()
  })

  it('preview updates as you type', async () => {
    show(<PlatformAnnouncementsPage />)
    fireEvent.change(await screen.findByLabelText('Title'), { target: { value: 'Downtime tonight' } })
    fireEvent.change(screen.getByLabelText('Body'), { target: { value: 'Back by 23:00.' } })
    fireEvent.change(screen.getByLabelText('Link address'), { target: { value: 'https://countpanda.com/status' } })
    fireEvent.change(screen.getByLabelText('Link label'), { target: { value: 'Status page' } })
    const preview = screen.getByRole('region', { name: 'Preview' })
    expect(within(preview).getByText('Downtime tonight')).toBeInTheDocument()
    expect(within(preview).getByText('Back by 23:00.')).toBeInTheDocument()
    expect(within(preview).getByText('Status page')).toBeInTheDocument()
  })

  it('saves a draft with the typed fields', async () => {
    createAnnouncement.mockResolvedValue(row({}))
    show(<PlatformAnnouncementsPage />)
    fireEvent.change(await screen.findByLabelText('Title'), { target: { value: 'Planned downtime' } })
    fireEvent.change(screen.getByLabelText('Body'), { target: { value: 'Down 22:00-23:00 IST.' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save draft' }))
    await waitFor(() => expect(createAnnouncement).toHaveBeenCalledWith('app1', {
      kind: 'service', title: 'Planned downtime', body: 'Down 22:00-23:00 IST.',
      link_url: null, link_label: null, show_from: null, show_until: null,
    }))
  })

  it('publish asks for confirmation with "goes to all CountPanda users"', async () => {
    announcements.mockResolvedValue([row({})])
    publishAnnouncement.mockResolvedValue(row({ status: 'published' }))
    show(<PlatformAnnouncementsPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Publish' }))
    expect(screen.getByText(/goes to all CountPanda users/)).toBeInTheDocument()
    expect(publishAnnouncement).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Publish to everyone' }))
    await waitFor(() => expect(publishAnnouncement).toHaveBeenCalledWith('app1', 'a1'))
  })

  it('withdraw asks for confirmation first', async () => {
    announcements.mockResolvedValue([row({ status: 'published', delivery_status: 'delivered' })])
    withdrawAnnouncement.mockResolvedValue(row({ status: 'withdrawn' }))
    show(<PlatformAnnouncementsPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Withdraw' }))
    expect(screen.getByText(/all CountPanda users/)).toBeInTheDocument()
    expect(withdrawAnnouncement).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Withdraw for everyone' }))
    await waitFor(() => expect(withdrawAnnouncement).toHaveBeenCalledWith('app1', 'a1'))
  })

  it('resend shown for failed and unknown only', async () => {
    announcements.mockResolvedValue([
      row({ id: 'd', status: 'draft', delivery_status: 'not_sent' }),
      row({ id: 'ok', status: 'published', delivery_status: 'delivered' }),
      row({ id: 'busy', status: 'published', delivery_status: 'sending' }),
      row({ id: 'f', status: 'published', delivery_status: 'failed' }),
      row({ id: 'u', status: 'withdrawn', delivery_status: 'unknown' }),
    ])
    resendAnnouncement.mockResolvedValue(row({}))
    show(<PlatformAnnouncementsPage />)
    await screen.findAllByText('Planned downtime')
    expect(screen.getByText('Delivery unknown')).toBeInTheDocument()
    const resend = screen.getAllByRole('button', { name: 'Resend' })
    expect(resend).toHaveLength(2)
    fireEvent.click(resend[0])
    await waitFor(() => expect(resendAnnouncement).toHaveBeenCalledWith('app1', 'f'))
  })
})
