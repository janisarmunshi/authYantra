import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Loader2 } from 'lucide-react'
import { platformApi } from '@/api/platform'
import { organizationsApi } from '@/api/organizations'
import { PageHeader } from '@/components/ui/PageHeader'
import { WORTHWISE_ROLES, roleLabel } from '@/constants/orgRoles'
import { PlatformOnly } from './PlatformOnly'

function serverMessage(e: unknown, fallback: string): string {
  const d = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  return typeof d === 'string' ? d : fallback
}

function OrganizationDetail({ orgId }: { orgId: string }) {
  const qc = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const [removing, setRemoving] = useState<string | null>(null)
  const { data: org, isLoading } = useQuery({ queryKey: ['platform-org', orgId], queryFn: () => platformApi.orgDetail(orgId) })
  const { data: invites = [] } = useQuery({ queryKey: ['platform-org-invites', orgId], queryFn: () => organizationsApi.listInvites(orgId) })
  const done = () => { setError(null); void qc.invalidateQueries({ queryKey: ['platform-org', orgId] }) }
  const update = useMutation({
    mutationFn: (v: { userId: string; data: { role?: string; is_active?: boolean } }) => organizationsApi.updateMembership(orgId, v.userId, v.data),
    onSuccess: done, onError: (e) => setError(serverMessage(e, 'That change did not work.')),
  })
  const remove = useMutation({
    mutationFn: (userId: string) => organizationsApi.removeMember(orgId, userId),
    onSuccess: () => { setRemoving(null); done() }, onError: (e) => setError(serverMessage(e, 'Removing did not work.')),
  })
  if (isLoading || !org) return <Loader2 className="h-6 w-6 animate-spin text-indigo-500" />
  const pending = invites.filter((i) => !i.accepted_at && !i.expired)
  return (
    <div className="space-y-6">
      <PageHeader title={org.name} description={`${org.active_member_count} active of ${org.member_count} members${org.is_active ? '' : ' · inactive organization'}`}
        action={<Link to="/platform/organizations" className="text-sm text-indigo-600 hover:underline">All organizations</Link>} />
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
      <section className="bg-white rounded-xl border border-slate-200">
        <h3 className="px-4 pt-4 text-sm font-semibold text-slate-800">Members</h3>
        <ul className="divide-y divide-slate-100">
          {org.members.map((m) => {
            const who = m.email ?? m.user_id
            return (
              <li key={m.user_id} className="flex flex-wrap items-center gap-3 p-4">
                <Link to={`/platform/users/${m.user_id}`} className="flex-1 min-w-48 text-sm text-slate-900 hover:underline">
                  {who}{m.display_name ? <span className="text-slate-500"> · {m.display_name}</span> : null}
                </Link>
                {!m.is_active && <span className="text-xs text-slate-500">Inactive</span>}
                <select aria-label={`Role for ${who}`} value={m.role} disabled={update.isPending}
                  onChange={(e) => update.mutate({ userId: m.user_id, data: { role: e.target.value } })}
                  className="px-2 py-1 border border-slate-300 rounded text-sm">
                  {[...new Set([m.role, ...WORTHWISE_ROLES])].map((r) => <option key={r} value={r}>{roleLabel(r)}</option>)}
                </select>
                <button type="button" aria-label={`${m.is_active ? 'Deactivate' : 'Reactivate'} ${who}`}
                  onClick={() => update.mutate({ userId: m.user_id, data: { is_active: !m.is_active } })}
                  className="text-sm text-slate-700 hover:underline">{m.is_active ? 'Deactivate' : 'Reactivate'}</button>
                {removing === m.user_id ? (
                  <span className="flex items-center gap-2 text-sm">
                    Remove from {org.name}?
                    <button type="button" onClick={() => remove.mutate(m.user_id)} className="text-red-700 hover:underline">Yes, remove</button>
                    <button type="button" onClick={() => setRemoving(null)} className="text-slate-600 hover:underline">Cancel</button>
                  </span>
                ) : (
                  <button type="button" aria-label={`Remove ${who}`} onClick={() => setRemoving(m.user_id)}
                    className="text-sm text-red-700 hover:underline">Remove</button>
                )}
              </li>
            )
          })}
        </ul>
      </section>
      <section className="grid gap-4 md:grid-cols-3">
        <div className="bg-white rounded-xl border border-slate-200 p-4">
          <h3 className="text-sm font-semibold text-slate-800 mb-2">Apps</h3>
          {org.apps.length === 0 ? <p className="text-sm text-slate-500">None</p> :
            <ul className="text-sm text-slate-700 space-y-1">{org.apps.map((a) => <li key={a.id}>{a.app_name}{a.is_active ? '' : ' (off)'}</li>)}</ul>}
        </div>
        <div className="bg-white rounded-xl border border-slate-200 p-4">
          <h3 className="text-sm font-semibold text-slate-800 mb-2">Open invites</h3>
          {pending.length === 0 ? <p className="text-sm text-slate-500">None</p> :
            <ul className="text-sm text-slate-700 space-y-1">{pending.map((i) => <li key={i.id}>{i.invited_email} · {roleLabel(i.role)}</li>)}</ul>}
        </div>
        <div className="bg-white rounded-xl border border-slate-200 p-4">
          <h3 className="text-sm font-semibold text-slate-800 mb-2">Recent activity</h3>
          {org.recent_activity.length === 0 ? <p className="text-sm text-slate-500">None</p> :
            <ul className="text-xs text-slate-600 space-y-1">{org.recent_activity.map((a, i) => <li key={i}>{new Date(a.created_at).toLocaleString()} · {a.action}</li>)}</ul>}
        </div>
      </section>
    </div>
  )
}

export function PlatformOrganizationDetailPage() {
  const { orgId = '' } = useParams()
  return <PlatformOnly><OrganizationDetail orgId={orgId} /></PlatformOnly>
}
