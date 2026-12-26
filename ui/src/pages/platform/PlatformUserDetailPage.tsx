import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Loader2 } from 'lucide-react'
import { platformApi, type PlatformUser } from '@/api/platform'
import { PageHeader } from '@/components/ui/PageHeader'
import { roleLabel } from '@/constants/orgRoles'
import { PlatformOnly } from './PlatformOnly'

const GRACE_DAYS = 7
const day = (d: Date) => d.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })

type Failure = { message: string; handOver?: string[] }
function failure(e: unknown, fallback: string): Failure {
  const d = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  if (d && typeof d === 'object' && (d as { code?: string }).code === 'hand_over_first') {
    return { message: 'Hand over these organizations first (give another member the owner role):', handOver: (d as { organizations: string[] }).organizations }
  }
  return { message: typeof d === 'string' ? d : fallback }
}

function Field({ label, value }: { label: string; value: string }) {
  return <div><dt className="text-xs text-slate-500">{label}</dt><dd className="text-sm text-slate-900">{value}</dd></div>
}

function Actions({ u }: { u: PlatformUser }) {
  const qc = useQueryClient()
  const [open, setOpen] = useState<'block' | 'delete' | null>(null)
  const [reason, setReason] = useState('')
  const [error, setError] = useState<Failure | null>(null)
  const refresh = () => { setOpen(null); setReason(''); setError(null); void qc.invalidateQueries({ queryKey: ['platform-user', u.id] }) }
  const fail = (fallback: string) => (e: unknown) => setError(failure(e, fallback))
  const block = useMutation({ mutationFn: () => platformApi.block(u.id, reason.trim()), onSuccess: refresh, onError: fail('Blocking did not work.') })
  const unblock = useMutation({ mutationFn: () => platformApi.unblock(u.id), onSuccess: refresh, onError: fail('Unblocking did not work.') })
  const close = useMutation({ mutationFn: () => platformApi.deleteAccount(u.id, reason.trim()), onSuccess: refresh, onError: fail('Closing the account did not work.') })
  const restore = useMutation({ mutationFn: () => platformApi.restore(u.id), onSuccess: refresh, onError: fail('Restoring did not work.') })
  const start = (which: 'block' | 'delete') => { setOpen(which); setReason(''); setError(null) }
  const eraseOn = new Date(Date.now() + GRACE_DAYS * 86400000)

  return (
    <section className="bg-white rounded-xl border border-slate-200 p-4 space-y-3">
      {u.deletion_requested_at ? (
        <div className="space-y-2">
          <p className="text-sm text-red-800">Closed. This account will be erased on {u.erase_on ? day(new Date(u.erase_on)) : 'the scheduled date'}.</p>
          {u.is_blocked && <p className="text-xs text-slate-500">Restoring keeps the block; unblock separately if needed.</p>}
          <button type="button" onClick={() => restore.mutate()} disabled={restore.isPending}
            className="px-3 py-1.5 rounded-lg bg-indigo-600 text-white text-sm">Restore account</button>
        </div>
      ) : null}
      <div className="flex flex-wrap gap-3">
        {u.is_blocked ? (
          <button type="button" onClick={() => unblock.mutate()} disabled={unblock.isPending}
            className="px-3 py-1.5 rounded-lg border border-slate-300 text-sm">Unblock account</button>
        ) : !u.is_super_user && (
          <button type="button" onClick={() => start('block')} className="px-3 py-1.5 rounded-lg border border-slate-300 text-sm">Block account</button>
        )}
        {u.is_super_user
          ? <p className="text-xs text-slate-500 self-center">This person runs the platform; remove their super_user role before blocking or closing the account.</p>
          : !u.deletion_requested_at && <button type="button" onClick={() => start('delete')} className="px-3 py-1.5 rounded-lg border border-red-300 text-red-700 text-sm">Delete account</button>}
      </div>

      {open === 'block' && (
        <div className="space-y-2 border-t border-slate-100 pt-3">
          <p className="text-sm text-slate-700">Blocking stops every sign-in until you unblock and ends their sessions; a session already open stops working within 15 minutes.</p>
          <input aria-label="Reason for blocking" value={reason} maxLength={255} onChange={(e) => setReason(e.target.value)}
            placeholder="Reason (shown to them when they try to sign in, and kept in the audit log)" className="px-3 py-2 border border-slate-300 rounded-lg text-sm w-full max-w-md" />
          <div className="flex gap-2">
            <button type="button" disabled={!reason.trim() || block.isPending} onClick={() => block.mutate()}
              className="px-3 py-1.5 rounded-lg bg-slate-800 text-white text-sm disabled:opacity-50">Block</button>
            <button type="button" onClick={() => setOpen(null)} className="px-3 py-1.5 text-sm text-slate-600">Cancel</button>
          </div>
        </div>
      )}

      {open === 'delete' && (
        <div className="space-y-2 border-t border-slate-100 pt-3">
          <p className="text-sm text-slate-700">
            The account closes now and is erased in {GRACE_DAYS} days, on {day(eraseOn)}. They get an email with a link to keep it until then, and you can restore it here.
          </p>
          {u.erased_with_account.length > 0 && (
            <div className="text-sm text-slate-700">
              These organizations have no other active member and will be erased with it:
              <ul className="list-disc ml-5">{u.erased_with_account.map((n) => <li key={n}>{n}</li>)}</ul>
            </div>
          )}
          <input aria-label="Reason for deleting" value={reason} maxLength={255} onChange={(e) => setReason(e.target.value)}
            placeholder="Reason (kept in the audit log)" className="px-3 py-2 border border-slate-300 rounded-lg text-sm w-full max-w-md" />
          <div className="flex gap-2">
            <button type="button" disabled={!reason.trim() || close.isPending} onClick={() => close.mutate()}
              className="px-3 py-1.5 rounded-lg bg-red-700 text-white text-sm disabled:opacity-50">Close account</button>
            <button type="button" onClick={() => setOpen(null)} className="px-3 py-1.5 text-sm text-slate-600">Cancel</button>
          </div>
        </div>
      )}

      {error && (
        <div role="alert" className="text-sm text-red-700">
          {error.message}
          {error.handOver && <ul className="list-disc ml-5">{error.handOver.map((n) => <li key={n}>{n}</li>)}</ul>}
        </div>
      )}
    </section>
  )
}

function UserDetail({ userId }: { userId: string }) {
  const { data: u, isLoading } = useQuery({ queryKey: ['platform-user', userId], queryFn: () => platformApi.user(userId) })
  if (isLoading || !u) return <Loader2 className="h-6 w-6 animate-spin text-indigo-500" />
  const when = (s: string | null) => (s ? new Date(s).toLocaleString() : 'Never')
  return (
    <div className="space-y-6">
      <PageHeader title={u.email} description={u.display_name ?? undefined}
        action={<Link to="/platform/users" className="text-sm text-indigo-600 hover:underline">All users</Link>} />
      <dl className="bg-white rounded-xl border border-slate-200 p-4 grid gap-3 sm:grid-cols-3">
        <Field label="Status" value={u.deletion_requested_at ? 'Closed, erase pending' : u.is_active ? 'Active' : 'Inactive'} />
        <Field label="Blocked" value={u.is_blocked ? `Yes${u.blocked_reason ? ` — ${u.blocked_reason}` : ''}${u.blocked_by ? ` (by ${u.blocked_by})` : ''}` : 'No'} />
        <Field label="Locked" value={u.is_locked ? 'Yes' : 'No'} />
        <Field label="Two-step sign-in" value={u.mfa_enabled ? 'On' : 'Off'} />
        <Field label="Last sign-in" value={when(u.last_login_at)} />
        <Field label="Joined" value={when(u.created_at)} />
      </dl>
      <section className="bg-white rounded-xl border border-slate-200">
        <h3 className="px-4 pt-4 text-sm font-semibold text-slate-800">Organizations</h3>
        <ul className="divide-y divide-slate-100">
          {u.memberships.length === 0 && <li className="p-4 text-sm text-slate-500">None</li>}
          {u.memberships.map((m) => (
            <li key={m.org_id} className="flex items-center gap-3 p-4 text-sm">
              <Link to={`/platform/organizations/${m.org_id}`} className="flex-1 text-slate-900 hover:underline">{m.org_name}</Link>
              <span className="text-slate-700">{roleLabel(m.role)}</span>
              {!m.is_active && <span className="text-xs text-slate-500">Inactive</span>}
            </li>
          ))}
        </ul>
      </section>
      <Actions u={u} />
    </div>
  )
}

export function PlatformUserDetailPage() {
  const { userId = '' } = useParams()
  return <PlatformOnly><UserDetail userId={userId} /></PlatformOnly>
}
