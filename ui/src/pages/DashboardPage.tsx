import { useQuery, useMutation } from '@tanstack/react-query'
import {
  Building2, AppWindow, Shield, ChevronRight,
  Plus, Loader2, Mail, Clock,
} from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { authApi } from '@/api/auth'
import { organizationsApi } from '@/api/organizations'
import { useAuth } from '@/context/AuthContext'
import type { OrgSummary } from '@/types'

function StatCard({ label, value, icon: Icon, color }: {
  label: string; value: number | string; icon: React.ElementType; color: string
}) {
  return (
    <div className="bg-white rounded-xl border border-slate-200 p-5 flex items-center gap-4">
      <div className={`w-10 h-10 rounded-lg flex items-center justify-center shrink-0 ${color}`}>
        <Icon className="h-5 w-5" />
      </div>
      <div>
        <p className="text-2xl font-bold text-slate-800">{value}</p>
        <p className="text-xs text-slate-500">{label}</p>
      </div>
    </div>
  )
}

function OrgCard({ org, isCurrent }: { org: OrgSummary; isCurrent: boolean }) {
  const navigate = useNavigate()
  const { completeOrgSelection } = useAuth()

  const switchMutation = useMutation({
    mutationFn: () => authApi.switchOrg(org.id),
    onSuccess: (tokens) => {
      completeOrgSelection(tokens.access_token, tokens.refresh_token)
      navigate(`/organizations/${org.id}`)
    },
  })

  return (
    <div
      className={`flex items-center gap-3 p-3 rounded-lg border cursor-pointer hover:border-indigo-300 hover:bg-indigo-50 transition-colors ${
        isCurrent ? 'border-indigo-200 bg-indigo-50' : 'border-slate-200'
      }`}
      onClick={() => isCurrent ? navigate(`/organizations/${org.id}`) : switchMutation.mutate()}
    >
      <div className="w-9 h-9 rounded-lg bg-indigo-100 flex items-center justify-center text-indigo-700 font-bold text-sm uppercase shrink-0">
        {org.name[0]}
      </div>
      <div className="flex-1 min-w-0">
        <p className="text-sm font-medium text-slate-800 truncate">{org.name}</p>
        <p className="text-xs text-slate-400 capitalize">{org.role}</p>
      </div>
      {isCurrent && (
        <span className="text-xs px-1.5 py-0.5 bg-indigo-100 text-indigo-700 rounded font-medium shrink-0">
          Active
        </span>
      )}
      {switchMutation.isPending
        ? <Loader2 className="h-4 w-4 animate-spin text-indigo-500 shrink-0" />
        : <ChevronRight className="h-4 w-4 text-slate-300 shrink-0" />
      }
    </div>
  )
}

export function DashboardPage() {
  const { user } = useAuth()
  const navigate = useNavigate()
  const orgId = user?.org_id ?? ''

  const { data: myOrgs = [], isLoading: orgsLoading } = useQuery({
    queryKey: ['my-orgs'],
    queryFn: authApi.myOrgs,
    enabled: !!user,
  })

  const { data: apps = [] } = useQuery({
    queryKey: ['apps', orgId],
    queryFn: () => organizationsApi.listApps(orgId),
    enabled: !!orgId,
  })

  const { data: invites = [] } = useQuery({
    queryKey: ['invites', orgId],
    queryFn: () => organizationsApi.listInvites(orgId),
    enabled: !!orgId,
  })

  const adminOrgs = myOrgs.filter((o) => ['owner', 'admin'].includes(o.role))
  const memberOrgs = myOrgs.filter((o) => !['owner', 'admin'].includes(o.role))
  const activeOrg = myOrgs.find((o) => o.id === orgId)

  return (
    <div className="p-6 max-w-6xl mx-auto">
      <div className="mb-6">
        <h1 className="text-xl font-bold text-slate-900">
          Welcome back{user?.email ? `, ${user.email.split('@')[0]}` : ''}
        </h1>
        <p className="text-sm text-slate-500 mt-0.5">
          {activeOrg
            ? `Active organization: ${activeOrg.name}`
            : 'No active organization — create or join one to get started'}
        </p>
      </div>

      {/* Stats row */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4 mb-8">
        <StatCard label="Orgs I Administer" value={adminOrgs.length} icon={Shield} color="bg-indigo-100 text-indigo-600" />
        <StatCard label="Orgs I Belong To" value={memberOrgs.length} icon={Building2} color="bg-emerald-100 text-emerald-600" />
        <StatCard label="Applications" value={apps.length} icon={AppWindow} color="bg-violet-100 text-violet-600" />
        <StatCard label="Pending Invites" value={invites.length} icon={Mail} color="bg-amber-100 text-amber-600" />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">

        {/* Orgs I administer */}
        <div className="bg-white rounded-xl border border-slate-200 p-5">
          <div className="flex items-center justify-between mb-4">
            <h2 className="font-semibold text-slate-800 flex items-center gap-2">
              <Shield className="h-4 w-4 text-indigo-500" />Organizations I Administer
            </h2>
            <button onClick={() => navigate('/organizations')} className="text-xs text-indigo-600 hover:text-indigo-800 flex items-center gap-1">
              <Plus className="h-3.5 w-3.5" />New
            </button>
          </div>
          {orgsLoading ? (
            <div className="flex items-center gap-2 text-slate-400 text-sm py-4"><Loader2 className="h-4 w-4 animate-spin" />Loading…</div>
          ) : adminOrgs.length > 0 ? (
            <div className="space-y-2">
              {adminOrgs.map((org) => <OrgCard key={org.id} org={org} isCurrent={org.id === orgId} />)}
            </div>
          ) : (
            <div className="text-center py-8">
              <Building2 className="h-8 w-8 text-slate-200 mx-auto mb-2" />
              <p className="text-sm text-slate-400">No organizations yet</p>
              <button onClick={() => navigate('/organizations')} className="mt-3 text-xs text-indigo-600 hover:text-indigo-800 font-medium">
                Create your first organization →
              </button>
            </div>
          )}
        </div>

        {/* Orgs I belong to */}
        <div className="bg-white rounded-xl border border-slate-200 p-5">
          <h2 className="font-semibold text-slate-800 flex items-center gap-2 mb-4">
            <Building2 className="h-4 w-4 text-emerald-500" />Organizations I Belong To
          </h2>
          {memberOrgs.length > 0 ? (
            <div className="space-y-2">
              {memberOrgs.map((org) => <OrgCard key={org.id} org={org} isCurrent={org.id === orgId} />)}
            </div>
          ) : (
            <p className="text-sm text-slate-400 text-center py-8">Not a member of any other organizations</p>
          )}
        </div>

        {/* Applications */}
        <div className="bg-white rounded-xl border border-slate-200 p-5">
          <div className="flex items-center justify-between mb-4">
            <h2 className="font-semibold text-slate-800 flex items-center gap-2">
              <AppWindow className="h-4 w-4 text-violet-500" />Applications
            </h2>
            {orgId && (
              <button onClick={() => navigate(`/organizations/${orgId}`)} className="text-xs text-indigo-600 hover:text-indigo-800">
                Manage →
              </button>
            )}
          </div>
          {apps.length > 0 ? (
            <div className="space-y-2">
              {apps.slice(0, 5).map((app) => (
                <div key={app.id} className="flex items-center gap-3 p-2.5 rounded-lg border border-slate-100">
                  <div className="w-8 h-8 rounded-lg bg-violet-100 flex items-center justify-center text-violet-600 text-xs font-bold uppercase shrink-0">
                    {app.app_name[0]}
                  </div>
                  <div className="flex-1 min-w-0">
                    <p className="text-sm font-medium text-slate-800 truncate">{app.app_name}</p>
                    <p className="text-xs text-slate-400">{app.app_type}</p>
                  </div>
                  <span className={`text-xs px-1.5 py-0.5 rounded font-medium shrink-0 ${
                    app.is_active ? 'bg-emerald-100 text-emerald-700' : 'bg-slate-100 text-slate-500'
                  }`}>{app.is_active ? 'Active' : 'Inactive'}</span>
                </div>
              ))}
              {apps.length > 5 && <p className="text-xs text-slate-400 text-center pt-1">+{apps.length - 5} more</p>}
            </div>
          ) : (
            <div className="text-center py-8">
              <AppWindow className="h-8 w-8 text-slate-200 mx-auto mb-2" />
              <p className="text-sm text-slate-400">No applications registered</p>
            </div>
          )}
        </div>

        {/* Pending invitations */}
        <div className="bg-white rounded-xl border border-slate-200 p-5">
          <h2 className="font-semibold text-slate-800 flex items-center gap-2 mb-4">
            <Mail className="h-4 w-4 text-amber-500" />Pending Invitations
          </h2>
          {invites.length > 0 ? (
            <div className="space-y-2">
              {invites.map((invite) => (
                <div key={invite.id} className="flex items-center gap-3 p-2.5 rounded-lg border border-slate-100">
                  <div className="w-8 h-8 rounded-full bg-amber-100 flex items-center justify-center text-amber-600 shrink-0">
                    <Mail className="h-4 w-4" />
                  </div>
                  <div className="flex-1 min-w-0">
                    <p className="text-sm font-medium text-slate-800 truncate">{invite.invited_email}</p>
                    <p className="text-xs text-slate-400 capitalize">
                      {invite.invite_type === 'signup' ? 'Signup invite' : 'Membership invite'} · {invite.role}
                    </p>
                  </div>
                  <div className="flex items-center gap-1 text-xs text-slate-400 shrink-0">
                    <Clock className="h-3 w-3" />
                    {new Date(invite.expires_at).toLocaleDateString()}
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <div className="text-center py-8">
              <Mail className="h-8 w-8 text-slate-200 mx-auto mb-2" />
              <p className="text-sm text-slate-400">No pending invitations</p>
            </div>
          )}
        </div>

      </div>
    </div>
  )
}
