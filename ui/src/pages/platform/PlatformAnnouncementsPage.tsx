import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Loader2, Tag, Wrench } from 'lucide-react'
import {
  platformApi,
  type Announcement,
  type AnnouncementApp,
  type AnnouncementInput,
  type AnnouncementKind,
  type DeliveryStatus,
} from '@/api/platform'
import { PageHeader } from '@/components/ui/PageHeader'
import { PlatformOnly } from './PlatformOnly'

const TITLE_MAX = 80
const BODY_MAX = 500
const LABEL_MAX = 30

const DELIVERY_WORDS: Record<DeliveryStatus, string> = {
  not_sent: 'Not sent',
  sending: 'Sending',
  delivered: 'Delivered',
  failed: 'Failed',
  unknown: 'Delivery unknown',
}
const STATUS_WORDS = { draft: 'Draft', published: 'Published', withdrawn: 'Withdrawn' }
const KIND_WORDS: Record<AnnouncementKind, string> = { service: 'Service notice', promo: 'Offer' }

/** The product name people know, for the confirmation text. */
function productName(app: AnnouncementApp) {
  return app.host === 'countpanda.com' ? 'CountPanda' : app.app_name
}

/** Same rule as the server: https, exactly the app's host, no port or user part. */
function linkAllowed(url: string, host: string) {
  try {
    const u = new URL(url)
    return u.protocol === 'https:' && u.hostname === host && u.host === host && !u.port && !u.username && !u.password
  } catch {
    return false
  }
}

/** The server sends UTC without an offset. */
function fromServer(value: string | null) {
  if (!value) return null
  return new Date(/[zZ]|[+-]\d\d:\d\d$/.test(value) ? value : `${value}Z`)
}
const shown = (value: string | null) => fromServer(value)?.toLocaleString() ?? ''

/** datetime-local works in the browser's zone; the server gets UTC. */
function toLocalInput(value: string | null) {
  const d = fromServer(value)
  if (!d) return ''
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}
const fromLocalInput = (value: string) => (value ? new Date(value).toISOString() : null)

function windowText(a: Announcement) {
  const from = a.show_from ? shown(a.show_from) : 'when published'
  return a.show_until ? `${from} to ${shown(a.show_until)}` : `From ${from}, no end`
}

interface Draft {
  kind: AnnouncementKind
  title: string
  body: string
  link_url: string
  link_label: string
  show_from: string
  show_until: string
}
const EMPTY: Draft = { kind: 'service', title: '', body: '', link_url: '', link_label: '', show_from: '', show_until: '' }

function toInput(d: Draft): AnnouncementInput {
  return {
    kind: d.kind,
    title: d.title,
    body: d.body,
    link_url: d.link_url.trim() || null,
    link_label: d.link_label.trim() || null,
    show_from: fromLocalInput(d.show_from),
    show_until: fromLocalInput(d.show_until),
  }
}

function problems(d: Draft, host: string): string[] {
  const out: string[] = []
  if (!d.title.trim()) out.push('Write a title.')
  if (d.title.length > TITLE_MAX) out.push(`The title is over ${TITLE_MAX} characters.`)
  if (!d.body.trim()) out.push('Write the message.')
  if (d.body.length > BODY_MAX) out.push(`The message is over ${BODY_MAX} characters.`)
  if (d.link_label.length > LABEL_MAX) out.push(`The link label is over ${LABEL_MAX} characters.`)
  const url = d.link_url.trim()
  if (url && !linkAllowed(url, host)) out.push(`The link must start with https://${host}/`)
  if (url && !d.link_label.trim()) out.push('Give the link a label.')
  if (!url && d.link_label.trim()) out.push('A link label needs a link.')
  if (d.show_from && d.show_until && new Date(d.show_until) <= new Date(d.show_from)) out.push('"Show until" must be after "Show from".')
  return out
}

function Counter({ value, max }: { value: string; max: number }) {
  const over = value.length > max
  return <span className={`text-xs ${over ? 'text-red-600 font-medium' : 'text-slate-400'}`}>{value.length}/{max}</span>
}

/** Looks like an item in the app's bell. */
function Preview({ d }: { d: Draft }) {
  const Icon = d.kind === 'promo' ? Tag : Wrench
  return (
    <section aria-label="Preview" className="rounded-xl border border-slate-200 bg-white">
      <p className="border-b border-slate-100 px-4 py-2 text-xs text-slate-500">How it looks in the bell</p>
      <div className="flex gap-3 px-4 py-3 bg-emerald-50/40">
        <span className="mt-0.5 shrink-0 text-emerald-700"><Icon className="h-4 w-4" /></span>
        <div className="min-w-0 flex-1">
          <p className="text-sm font-semibold text-slate-900 break-words">{d.title || 'Title'}</p>
          <p className="mt-0.5 whitespace-pre-line break-words text-sm text-slate-600">{d.body || 'Your message'}</p>
          <div className="mt-1.5 flex flex-wrap items-center gap-x-3 text-xs">
            <span className="text-slate-400">just now</span>
            {d.link_url.trim() && d.link_label.trim() && <span className="font-medium text-emerald-700">{d.link_label}</span>}
            <span className="text-slate-500">Mark read</span>
            {d.kind === 'promo' && <span className="text-slate-500">Don't show offers</span>}
          </div>
        </div>
      </div>
    </section>
  )
}

function errorText(err: unknown, fallback: string) {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  return typeof detail === 'string' ? detail : fallback
}

function Editor({ app, editing, onDone }: { app: AnnouncementApp; editing: Announcement | null; onDone: () => void }) {
  const [d, setD] = useState<Draft>(EMPTY)
  const [error, setError] = useState('')
  useEffect(() => {
    setError('')
    setD(editing ? {
      kind: editing.kind, title: editing.title, body: editing.body,
      link_url: editing.link_url ?? '', link_label: editing.link_label ?? '',
      show_from: toLocalInput(editing.show_from), show_until: toLocalInput(editing.show_until),
    } : EMPTY)
  }, [editing])
  const save = useMutation({
    mutationFn: () => editing
      ? platformApi.editAnnouncement(app.id, editing.id, toInput(d))
      : platformApi.createAnnouncement(app.id, toInput(d)),
    onSuccess: () => { setD(EMPTY); onDone() },
    onError: (e) => setError(errorText(e, 'Saving did not work.')),
  })
  const set = (key: keyof Draft) => (e: { target: { value: string } }) => setD({ ...d, [key]: e.target.value })
  const issues = problems(d, app.host)
  const input = 'w-full px-3 py-2 border border-slate-300 rounded-lg text-sm'
  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <form className="space-y-3 bg-white rounded-xl border border-slate-200 p-4"
        onSubmit={(e) => { e.preventDefault(); if (!issues.length) save.mutate() }}>
        <h2 className="text-sm font-semibold text-slate-800">{editing ? 'Edit draft' : 'New announcement'}</h2>
        <label className="block text-sm text-slate-700">Type
          <select aria-label="Type" value={d.kind} onChange={set('kind')} className={`${input} mt-1`}>
            <option value="service">Service notice (always shown)</option>
            <option value="promo">Offer (people can switch these off)</option>
          </select>
        </label>
        <div>
          <div className="flex justify-between text-sm text-slate-700"><label htmlFor="ann-title">Title</label><Counter value={d.title} max={TITLE_MAX} /></div>
          <input id="ann-title" value={d.title} onChange={set('title')} className={`${input} mt-1`} />
        </div>
        <div>
          <div className="flex justify-between text-sm text-slate-700"><label htmlFor="ann-body">Body</label><Counter value={d.body} max={BODY_MAX} /></div>
          <textarea id="ann-body" rows={4} value={d.body} onChange={set('body')} className={`${input} mt-1`} />
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block text-sm text-slate-700">Link address
            <input value={d.link_url} onChange={set('link_url')} placeholder={`https://${app.host}/`} className={`${input} mt-1`} />
          </label>
          <div>
            <div className="flex justify-between text-sm text-slate-700"><label htmlFor="ann-label">Link label</label><Counter value={d.link_label} max={LABEL_MAX} /></div>
            <input id="ann-label" value={d.link_label} onChange={set('link_label')} className={`${input} mt-1`} />
          </div>
          <label className="block text-sm text-slate-700">Show from
            <input type="datetime-local" value={d.show_from} onChange={set('show_from')} className={`${input} mt-1`} />
            <span className="text-xs text-slate-400">Empty: when published</span>
          </label>
          <label className="block text-sm text-slate-700">Show until
            <input type="datetime-local" value={d.show_until} onChange={set('show_until')} className={`${input} mt-1`} />
            <span className="text-xs text-slate-400">Empty: until withdrawn</span>
          </label>
        </div>
        {issues.length > 0 && (d.title || d.body || d.link_url || d.link_label) && (
          <ul className="text-xs text-red-600 space-y-0.5">{issues.map((i) => <li key={i}>{i}</li>)}</ul>
        )}
        {error && <p role="alert" className="text-sm text-red-600">{error}</p>}
        <div className="flex gap-2">
          <button type="submit" disabled={issues.length > 0 || save.isPending}
            className="px-3 py-1.5 rounded-lg bg-indigo-600 text-white text-sm disabled:opacity-50">Save draft</button>
          {editing && <button type="button" onClick={onDone} className="px-3 py-1.5 rounded-lg border border-slate-300 text-sm">Cancel</button>}
        </div>
        <p className="text-xs text-slate-500">Saving keeps it as a draft. Nobody sees it until you publish.</p>
      </form>
      <Preview d={d} />
    </div>
  )
}

type Confirm = { id: string; action: 'publish' | 'withdraw' } | null

function AnnouncementList({ app, rows, onEdit }: { app: AnnouncementApp; rows: Announcement[]; onEdit: (a: Announcement) => void }) {
  const qc = useQueryClient()
  const [confirm, setConfirm] = useState<Confirm>(null)
  const [error, setError] = useState('')
  const refresh = () => { setConfirm(null); setError(''); void qc.invalidateQueries({ queryKey: ['platform-announcements', app.id] }) }
  const fail = (text: string) => (e: unknown) => setError(errorText(e, text))
  const publish = useMutation({ mutationFn: (id: string) => platformApi.publishAnnouncement(app.id, id), onSuccess: refresh, onError: fail('Publishing did not work.') })
  const withdraw = useMutation({ mutationFn: (id: string) => platformApi.withdrawAnnouncement(app.id, id), onSuccess: refresh, onError: fail('Withdrawing did not work.') })
  const resend = useMutation({ mutationFn: (id: string) => platformApi.resendAnnouncement(app.id, id), onSuccess: refresh, onError: fail('Resending did not work.') })
  const name = productName(app)
  if (rows.length === 0) return <p className="text-sm text-slate-500">No announcements yet. Write one above and save it as a draft.</p>
  const btn = 'px-2 py-1 rounded-md border border-slate-300 text-xs'
  return (
    <div className="space-y-2">
      {error && <p role="alert" className="text-sm text-red-600">{error}</p>}
      <div className="bg-white rounded-xl border border-slate-200 overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-left text-xs text-slate-500 border-b border-slate-200">
            <tr><th className="p-3">Type</th><th className="p-3">Title</th><th className="p-3">Status</th><th className="p-3">Delivery</th><th className="p-3">Shows</th><th className="p-3">Published by</th><th className="p-3"><span className="sr-only">Actions</span></th></tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {rows.map((a) => (
              <tr key={a.id} className="align-top">
                <td className="p-3 whitespace-nowrap">{KIND_WORDS[a.kind]}</td>
                <td className="p-3 break-words max-w-xs">{a.title}</td>
                <td className="p-3">{STATUS_WORDS[a.status]}</td>
                <td className="p-3">
                  <span className={a.delivery_status === 'failed' || a.delivery_status === 'unknown' ? 'text-red-600' : ''}>{DELIVERY_WORDS[a.delivery_status]}</span>
                  {a.last_delivery_error && <span className="block text-xs text-slate-500">{a.last_delivery_error}</span>}
                </td>
                <td className="p-3 text-xs text-slate-600">{a.status === 'draft' && !a.show_from && !a.show_until ? '' : windowText(a)}</td>
                <td className="p-3 text-xs text-slate-600">{a.published_by_email ?? ''}</td>
                <td className="p-3">
                  <div className="flex flex-wrap gap-1 justify-end">
                    {a.status === 'draft' && <button type="button" className={btn} onClick={() => onEdit(a)}>Edit</button>}
                    {a.status === 'draft' && <button type="button" className={btn} onClick={() => setConfirm({ id: a.id, action: 'publish' })}>Publish</button>}
                    {a.status === 'published' && <button type="button" className={btn} onClick={() => setConfirm({ id: a.id, action: 'withdraw' })}>Withdraw</button>}
                    {a.status !== 'draft' && (a.delivery_status === 'failed' || a.delivery_status === 'unknown') && (
                      <button type="button" className={btn} disabled={resend.isPending} onClick={() => resend.mutate(a.id)}>Resend</button>
                    )}
                  </div>
                  {confirm?.id === a.id && (
                    <div className="mt-2 space-y-2 rounded-lg border border-amber-300 bg-amber-50 p-3 text-xs text-slate-700 max-w-xs ml-auto">
                      {confirm.action === 'publish' ? (
                        <p>This goes to all {name} users. It shows in their bell {a.show_from ? `from ${shown(a.show_from)}` : 'straight away'}. Once published it can't be edited, only withdrawn.</p>
                      ) : (
                        <p>This takes it out of the bell for all {name} users.</p>
                      )}
                      <div className="flex gap-2">
                        {confirm.action === 'publish' ? (
                          <button type="button" disabled={publish.isPending} onClick={() => publish.mutate(a.id)}
                            className="px-2 py-1 rounded-md bg-slate-800 text-white disabled:opacity-50">Publish to everyone</button>
                        ) : (
                          <button type="button" disabled={withdraw.isPending} onClick={() => withdraw.mutate(a.id)}
                            className="px-2 py-1 rounded-md bg-slate-800 text-white disabled:opacity-50">Withdraw for everyone</button>
                        )}
                        <button type="button" onClick={() => setConfirm(null)} className="px-2 py-1 rounded-md border border-slate-300">Cancel</button>
                      </div>
                    </div>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function Announcements() {
  const qc = useQueryClient()
  const { data: apps = [], isLoading: appsLoading } = useQuery({ queryKey: ['platform-announcement-apps'], queryFn: platformApi.announcementApps })
  const [appId, setAppId] = useState('')
  const [editing, setEditing] = useState<Announcement | null>(null)
  useEffect(() => {
    if (!appId && apps.length === 1) setAppId(apps[0].id)
  }, [apps, appId])
  const app = apps.find((a) => a.id === appId) ?? null
  const { data: rows = [], isLoading } = useQuery({
    queryKey: ['platform-announcements', appId],
    queryFn: () => platformApi.announcements(appId),
    enabled: !!appId,
    refetchInterval: 30_000,
  })
  const done = () => { setEditing(null); void qc.invalidateQueries({ queryKey: ['platform-announcements', appId] }) }
  return (
    <div className="space-y-6">
      <PageHeader title="Announcements" description="Messages that show in an app's bell for every user, such as planned downtime or offers" />
      {appsLoading ? <Loader2 className="h-6 w-6 animate-spin text-indigo-500" /> : apps.length === 0 ? (
        <p className="text-sm text-slate-600">No app can take announcements yet. An app needs a webhook address first.</p>
      ) : (
        <label className="block text-sm text-slate-700 max-w-xs">App
          <select aria-label="App" value={appId} onChange={(e) => { setAppId(e.target.value); setEditing(null) }}
            className="mt-1 w-full px-3 py-2 border border-slate-300 rounded-lg text-sm">
            {apps.length > 1 && <option value="">Choose an app</option>}
            {apps.map((a) => <option key={a.id} value={a.id}>{a.app_name}</option>)}
          </select>
        </label>
      )}
      {app && (
        <>
          <Editor app={app} editing={editing} onDone={done} />
          {isLoading ? <Loader2 className="h-6 w-6 animate-spin text-indigo-500" /> : <AnnouncementList app={app} rows={rows} onEdit={setEditing} />}
        </>
      )}
    </div>
  )
}

export function PlatformAnnouncementsPage() {
  return <PlatformOnly><Announcements /></PlatformOnly>
}
