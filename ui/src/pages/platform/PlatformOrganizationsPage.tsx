import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { Loader2 } from 'lucide-react'
import { platformApi } from '@/api/platform'
import { PageHeader } from '@/components/ui/PageHeader'
import { PlatformOnly } from './PlatformOnly'

function OrganizationsList() {
  const [search, setSearch] = useState('')
  const [hideSolo, setHideSolo] = useState(true)
  const { data: orgs = [], isLoading } = useQuery({
    queryKey: ['platform-orgs', search],
    queryFn: () => platformApi.orgs(search ? { search } : {}),
    placeholderData: (prev) => prev,
  })
  // personal organizations (one member) are most of the list; the platform organization always shows
  const shown = orgs.filter((o) => !hideSolo || o.is_platform || o.member_count > 1)
  return (
    <div className="space-y-4">
      <PageHeader title="All organizations" description="Every organization on the platform" />
      <div className="flex flex-wrap items-center gap-4">
        <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search by name"
          aria-label="Search organizations" className="px-3 py-2 border border-slate-300 rounded-lg text-sm w-64" />
        <label className="flex items-center gap-2 text-sm text-slate-700">
          <input type="checkbox" checked={hideSolo} onChange={(e) => setHideSolo(e.target.checked)} />
          Hide one-person organizations
        </label>
      </div>
      {isLoading ? <Loader2 className="h-6 w-6 animate-spin text-indigo-500" /> : (
        <div className="bg-white rounded-xl border border-slate-200 divide-y divide-slate-100">
          {shown.length === 0 && <p className="p-4 text-sm text-slate-500">No organizations match.</p>}
          {shown.map((o) => (
            <Link key={o.id} to={`/platform/organizations/${o.id}`} className="flex items-center justify-between p-4 hover:bg-slate-50">
              <div>
                <p className="text-sm font-medium text-slate-900">{o.name}</p>
                <p className="text-xs text-slate-500">
                  {o.member_count} {o.member_count === 1 ? 'member' : 'members'}{o.is_active ? '' : ' · inactive'}
                </p>
              </div>
              {o.is_platform && <span className="text-xs px-2 py-0.5 rounded bg-indigo-100 text-indigo-700">Platform organization</span>}
            </Link>
          ))}
        </div>
      )}
    </div>
  )
}

export function PlatformOrganizationsPage() {
  return <PlatformOnly><OrganizationsList /></PlatformOnly>
}
