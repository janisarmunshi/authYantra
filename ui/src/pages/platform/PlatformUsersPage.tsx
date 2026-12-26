import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { Loader2 } from 'lucide-react'
import { platformApi, type PlatformUserRow, type UserFilters } from '@/api/platform'
import { PageHeader } from '@/components/ui/PageHeader'
import { PlatformOnly } from './PlatformOnly'

const FILTERS = [
  { label: 'Blocked', key: 'is_blocked', value: true },
  { label: 'Locked', key: 'is_locked', value: true },
  { label: 'Deletion pending', key: 'deletion_pending', value: true },
  { label: 'Inactive', key: 'is_active', value: false },
] as const

function states(u: PlatformUserRow): string[] {
  const s: string[] = []
  if (u.deletion_requested_at) s.push('Deletion pending')
  else if (!u.is_active) s.push('Inactive')
  if (u.is_blocked) s.push('Blocked')
  if (u.is_locked) s.push('Locked')
  return s
}

function UsersList() {
  const [email, setEmail] = useState('')
  const [on, setOn] = useState<Record<string, boolean>>({})
  // checked filters combine (AND), as the server applies them
  const params: UserFilters = {}
  if (email.trim()) params.email = email.trim()
  for (const f of FILTERS) if (on[f.key]) Object.assign(params, { [f.key]: f.value })
  const { data: users = [], isLoading } = useQuery({ queryKey: ['platform-users', params], queryFn: () => platformApi.users(params), placeholderData: (prev) => prev })
  return (
    <div className="space-y-4">
      <PageHeader title="All users" description="Every account on the platform" />
      <div className="flex flex-wrap items-center gap-4">
        <input value={email} onChange={(e) => setEmail(e.target.value)} placeholder="Search by email" aria-label="Search by email"
          className="px-3 py-2 border border-slate-300 rounded-lg text-sm w-64" />
        {FILTERS.map((f) => (
          <label key={f.key} className="flex items-center gap-2 text-sm text-slate-700">
            <input type="checkbox" checked={!!on[f.key]} onChange={(e) => setOn({ ...on, [f.key]: e.target.checked })} />
            {f.label}
          </label>
        ))}
      </div>
      {isLoading ? <Loader2 className="h-6 w-6 animate-spin text-indigo-500" /> : (
        <div className="bg-white rounded-xl border border-slate-200 divide-y divide-slate-100">
          {users.length === 0 && <p className="p-4 text-sm text-slate-500">No accounts match.</p>}
          {users.map((u) => (
            <Link key={u.id} to={`/platform/users/${u.id}`} className="flex items-center justify-between gap-4 p-4 hover:bg-slate-50">
              <div>
                <p className="text-sm font-medium text-slate-900">{u.email}{u.display_name ? <span className="font-normal text-slate-500"> · {u.display_name}</span> : null}</p>
                <p className="text-xs text-slate-500">
                  {u.org_count} {u.org_count === 1 ? 'organization' : 'organizations'} · last sign-in {u.last_login_at ? new Date(u.last_login_at).toLocaleDateString() : 'never'}
                </p>
              </div>
              <div className="flex gap-1">
                {states(u).map((s) => <span key={s} className="text-xs px-2 py-0.5 rounded bg-amber-100 text-amber-800">{s}</span>)}
              </div>
            </Link>
          ))}
        </div>
      )}
    </div>
  )
}

export function PlatformUsersPage() {
  return <PlatformOnly><UsersList /></PlatformOnly>
}
