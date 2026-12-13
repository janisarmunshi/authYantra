/**
 * OrganizationDetailPage — 6-tab layout
 * Tabs: Members | Applications | Roles | Endpoints | SSO Providers | Settings
 */
import { useState } from 'react'
import { useParams, useSearchParams, useNavigate } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import {
  Users, AppWindow, Shield, Globe, Key, Settings,
  Plus, Loader2, AlertCircle, Trash2,
  Mail, CheckCircle2, XCircle, Check,
} from 'lucide-react'
import { organizationsApi } from '@/api/organizations'
import { rolesApi } from '@/api/roles'
import { endpointsApi } from '@/api/endpoints'
import { authApi } from '@/api/auth'
import { useAuth } from '@/context/AuthContext'
import { isAllowedReturnTo } from '@/lib/returnTo'
import { ROLE_HINTS, roleLabel } from '@/constants/orgRoles'
import { roleGroupsFrom } from '@/lib/roleCatalog'
import { AppRolesTab } from '@/components/AppRolesTab'
import type {
  OrgMember, RegisteredApp, Role, RegisteredEndpoint,
  ApplicationSSOProvider, OrgInvite,
} from '@/types'

// ── Tab definitions ───────────────────────────────────────────────────────────

type TabId = 'members' | 'approles' | 'apps' | 'roles' | 'endpoints' | 'sso' | 'settings'

const TABS: { id: TabId; label: string; icon: React.ElementType }[] = [
  { id: 'members', label: 'Members', icon: Users },
  { id: 'approles', label: 'App roles', icon: Shield },
  { id: 'apps', label: 'Applications', icon: AppWindow },
  { id: 'roles', label: 'Roles', icon: Shield },
  { id: 'endpoints', label: 'Endpoints', icon: Globe },
  { id: 'sso', label: 'SSO Providers', icon: Key },
  { id: 'settings', label: 'Settings', icon: Settings },
]

const ROLE_COLORS: Record<string, string> = {
  owner: 'bg-violet-100 text-violet-700',
  admin: 'bg-indigo-100 text-indigo-700',
  editor: 'bg-emerald-100 text-emerald-700',
  viewer: 'bg-sky-100 text-sky-700',
  developer: 'bg-blue-100 text-blue-700',
  auditor: 'bg-teal-100 text-teal-700',
  billing: 'bg-amber-100 text-amber-700',
  member: 'bg-slate-100 text-slate-600',
}

const SSO_ICONS: Record<string, string> = {
  google: '🔵', microsoft: '🟦', github: '⬛',
  facebook: '🔷', linkedin: '🔹', saml: '🔐', oidc: '🔑',
}

const METHOD_COLORS: Record<string, string> = {
  GET: 'bg-emerald-100 text-emerald-700',
  POST: 'bg-blue-100 text-blue-700',
  PUT: 'bg-amber-100 text-amber-700',
  PATCH: 'bg-violet-100 text-violet-700',
  DELETE: 'bg-rose-100 text-rose-700',
}

function Tag({ children, color }: { children: React.ReactNode; color?: string }) {
  return (
    <span className={`text-xs px-1.5 py-0.5 rounded font-medium ${color ?? 'bg-slate-100 text-slate-600'}`}>
      {children}
    </span>
  )
}

// ── Members Tab ───────────────────────────────────────────────────────────────

function MembersTab({ orgId }: { orgId: string }) {
  const [confirmRemove, setConfirmRemove] = useState<string | null>(null)
  const qc = useQueryClient()
  const [inviteEmail, setInviteEmail] = useState('')
  const [inviteRole, setInviteRole] = useState('viewer')
  const [inviteError, setInviteError] = useState<string | null>(null)
  const [inviteSuccess, setInviteSuccess] = useState<string | null>(null)

  const { data: members = [], isLoading } = useQuery({
    queryKey: ['members', orgId],
    queryFn: () => organizationsApi.listMembers(orgId),
  })

  const { data: catalogs = [] } = useQuery({
    queryKey: ['role-catalogs', orgId],
    queryFn: () => organizationsApi.roleCatalogs(orgId),
  })

  const { data: invites = [] } = useQuery({
    queryKey: ['invites', orgId],
    queryFn: () => organizationsApi.listInvites(orgId),
  })

  const inviteMutation = useMutation({
    mutationFn: () => organizationsApi.invite(orgId, inviteEmail, inviteRole),
    onSuccess: (inv) => {
      qc.invalidateQueries({ queryKey: ['invites', orgId] })
      qc.invalidateQueries({ queryKey: ['members', orgId] })
      setInviteSuccess(
        inv.invite_type === 'signup'
          ? `Signup link sent to ${inv.invited_email}`
          : `Invitation sent to ${inv.invited_email}`
      )
      setInviteEmail('')
      setInviteError(null)
    },
    onError: (err: unknown) => {
      const e = err as { response?: { data?: { detail?: string } } }
      setInviteError(e?.response?.data?.detail ?? 'Failed to send invitation')
    },
  })

  const updateMutation = useMutation({
    mutationFn: ({ userId, data }: { userId: string; data: { role?: string; is_active?: boolean } }) =>
      organizationsApi.updateMembership(orgId, userId, data),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['members', orgId] }),
  })

  const [resentId, setResentId] = useState<string | null>(null)
  const [resendError, setResendError] = useState<string | null>(null)
  const resendMutation = useMutation({
    mutationFn: (inviteId: string) => organizationsApi.resendInvite(orgId, inviteId),
    onSuccess: (inv) => { setResendError(null); setResentId(inv.id); qc.invalidateQueries({ queryKey: ['invites', orgId] }) },
    onError: () => setResendError('The invitation could not be resent. Try again.'),
  })
  const removeMutation = useMutation({
    mutationFn: (userId: string) => organizationsApi.removeMember(orgId, userId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['members', orgId] }),
  })

  return (
    <div className="space-y-6">
      {/* Invite form */}
      <div className="bg-slate-50 border border-slate-200 rounded-xl p-4">
        <p className="text-sm font-medium text-slate-700 mb-3">Invite by email</p>
        {inviteError && (
          <div className="flex items-center gap-2 text-rose-600 text-sm mb-3">
            <AlertCircle className="h-4 w-4 shrink-0" />{inviteError}
          </div>
        )}
        {inviteSuccess && (
          <div className="flex items-center gap-2 text-emerald-600 text-sm mb-3">
            <CheckCircle2 className="h-4 w-4 shrink-0" />{inviteSuccess}
          </div>
        )}
        <div className="flex gap-2 flex-wrap">
          <input
            value={inviteEmail}
            onChange={(e) => { setInviteEmail(e.target.value); setInviteError(null); setInviteSuccess(null) }}
            placeholder="user@example.com"
            type="email"
            className="flex-1 min-w-48 px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
          />
          <select value={inviteRole} onChange={(e) => setInviteRole(e.target.value)}
            className="px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500">
            {roleGroupsFrom(catalogs, { includeOwner: false }).map((g) => (
              <optgroup key={g.label} label={g.label}>
                {g.roles.map((r) => (
                  <option key={r} value={r}>{roleLabel(r)}{ROLE_HINTS[r] ? ` (${ROLE_HINTS[r]})` : ''}</option>
                ))}
              </optgroup>
            ))}
          </select>
          <button
            onClick={() => inviteMutation.mutate()}
            disabled={inviteMutation.isPending || !inviteEmail}
            className="flex items-center gap-2 px-4 py-2 bg-indigo-600 hover:bg-indigo-700 text-white rounded-lg text-sm font-medium disabled:opacity-60"
          >
            {inviteMutation.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Mail className="h-4 w-4" />}
            Send Invite
          </button>
        </div>
      </div>

      {/* Members table */}
      <div>
        <p className="text-sm font-medium text-slate-700 mb-3">Members ({members.length})</p>
        {isLoading ? (
          <div className="flex items-center gap-2 text-slate-400 py-4"><Loader2 className="h-4 w-4 animate-spin" />Loading…</div>
        ) : (
          <div className="overflow-x-auto rounded-xl border border-slate-200">
            <table className="w-full text-left text-sm">
              <thead>
                <tr className="border-b border-slate-100 bg-slate-50">
                  <th className="px-4 py-3 text-xs font-semibold text-slate-500 uppercase">User</th>
                  <th className="px-4 py-3 text-xs font-semibold text-slate-500 uppercase">Role</th>
                  <th className="px-4 py-3 text-xs font-semibold text-slate-500 uppercase">Status</th>
                  <th className="px-4 py-3 text-xs font-semibold text-slate-500 uppercase hidden md:table-cell">Joined</th>
                  <th className="px-4 py-3 text-xs font-semibold text-slate-500 uppercase text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {members.map((m: OrgMember) => (
                  <tr key={m.user_id} className={`hover:bg-slate-50 ${!m.is_active ? 'opacity-50' : ''}`}>
                    <td className="px-4 py-3">
                      <p className="font-medium text-slate-800 text-sm">{m.email}</p>
                      {m.display_name && <p className="text-xs text-slate-400">{m.display_name}</p>}
                    </td>
                    <td className="px-4 py-3">
                      <select
                        value={m.role}
                        onChange={(e) => updateMutation.mutate({ userId: m.user_id, data: { role: e.target.value } })}
                        className={`text-xs px-2 py-0.5 rounded font-medium border-0 cursor-pointer ${ROLE_COLORS[m.role] ?? 'bg-slate-100 text-slate-600'}`}
                      >
                        {roleGroupsFrom(catalogs, { includeOwner: true }).map((g) => (
                          <optgroup key={g.label} label={g.label}>
                            {g.roles.map((r) => (
                              <option key={r} value={r}>{r}</option>
                            ))}
                          </optgroup>
                        ))}
                      </select>
                    </td>
                    <td className="px-4 py-3">
                      <span className={`text-xs flex items-center gap-1 ${m.is_active ? 'text-emerald-600' : 'text-rose-500'}`}>
                        {m.is_active ? <CheckCircle2 className="h-3.5 w-3.5" /> : <XCircle className="h-3.5 w-3.5" />}
                        {m.is_active ? 'Active' : 'Removed'}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-400 hidden md:table-cell">
                      {new Date(m.joined_at).toLocaleDateString()}
                    </td>
                    <td className="px-4 py-3 text-right">
                      {!m.is_active ? (
                        <button
                          onClick={() => updateMutation.mutate({ userId: m.user_id, data: { is_active: true } })}
                          className="text-xs px-2.5 py-1 rounded-lg border border-slate-300 text-slate-700 hover:bg-slate-100"
                        >
                          Restore
                        </button>
                      ) : confirmRemove === m.user_id ? (
                        <div className="flex items-center justify-end gap-2 text-xs">
                          <span className="text-slate-500">They can no longer sign in here; their entries stay.</span>
                          <button
                            onClick={() => { removeMutation.mutate(m.user_id); setConfirmRemove(null) }}
                            className="px-2.5 py-1 rounded-lg bg-rose-600 text-white hover:bg-rose-700"
                          >
                            Remove
                          </button>
                          <button onClick={() => setConfirmRemove(null)} className="px-2.5 py-1 rounded-lg border border-slate-300 text-slate-700">Cancel</button>
                        </div>
                      ) : (
                        <button
                          onClick={() => setConfirmRemove(m.user_id)}
                          className="text-slate-300 hover:text-rose-500 transition-colors"
                          title="Remove from organization"
                          aria-label={`Remove ${m.email}`}
                        >
                          <Trash2 className="h-4 w-4" />
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Pending invites */}
      {invites.length > 0 && (
        <div>
          <p className="text-sm font-medium text-slate-700 mb-3">Pending Invitations ({invites.length})</p>
          {resendError && <p className="text-xs text-rose-600 mb-2">{resendError}</p>}
          <div className="space-y-2">
            {invites.map((inv: OrgInvite) => (
              <div key={inv.id} className="flex items-center gap-3 p-3 border border-amber-200 rounded-lg bg-amber-50">
                <Mail className="h-4 w-4 text-amber-500 shrink-0" />
                <div className="flex-1 min-w-0">
                  <p className="text-sm font-medium text-slate-800">{inv.invited_email}</p>
                  <p className="text-xs text-slate-500">
                    {inv.invite_type === 'signup' ? 'Signup invite' : 'Membership invite'} · {inv.role}
                    {inv.expired ? ' · expired ' : ' · expires '}{new Date(inv.expires_at).toLocaleDateString()}
                  </p>
                </div>
                {inv.expired && <Tag color="bg-rose-100 text-rose-700">expired</Tag>}
                <button
                  onClick={() => resendMutation.mutate(inv.id)}
                  disabled={resendMutation.isPending}
                  className="text-xs px-2.5 py-1 rounded-lg border border-amber-300 text-amber-800 hover:bg-amber-100 disabled:opacity-60"
                >
                  {resentId === inv.id ? 'Sent' : 'Resend'}
                </button>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}

// ── Applications Tab ──────────────────────────────────────────────────────────

function AppsTab({ orgId }: { orgId: string }) {
  const qc = useQueryClient()
  const [showCreate, setShowCreate] = useState(false)
  const [appName, setAppName] = useState('')
  const [appType, setAppType] = useState('web')
  const [redirectUris, setRedirectUris] = useState('')
  const [createError, setCreateError] = useState<string | null>(null)
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null)

  const { data: apps = [], isLoading } = useQuery({
    queryKey: ['apps', orgId],
    queryFn: () => organizationsApi.listApps(orgId),
  })

  const createMutation = useMutation({
    mutationFn: () => organizationsApi.createApp(orgId, {
      app_name: appName,
      app_type: appType as 'web',
      redirect_uris: redirectUris.split('\n').map((s) => s.trim()).filter(Boolean),
    }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['apps', orgId] })
      setShowCreate(false); setAppName(''); setRedirectUris(''); setCreateError(null)
    },
    onError: (err: unknown) => {
      const e = err as { response?: { data?: { detail?: string } } }
      setCreateError(e?.response?.data?.detail ?? 'Failed to create app')
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (appId: string) => organizationsApi.deleteApp(orgId, appId),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['apps', orgId] }); setConfirmDelete(null) },
  })

  return (
    <div>
      <div className="flex items-center justify-between mb-4">
        <p className="text-sm font-medium text-slate-700">Applications ({apps.length})</p>
        <button onClick={() => setShowCreate(true)}
          className="flex items-center gap-1.5 text-sm text-indigo-600 hover:text-indigo-800 font-medium">
          <Plus className="h-4 w-4" />Register App
        </button>
      </div>

      {showCreate && (
        <div className="mb-4 p-4 border border-indigo-200 bg-indigo-50 rounded-xl space-y-3">
          {createError && <p className="text-rose-600 text-xs">{createError}</p>}
          <input value={appName} onChange={(e) => setAppName(e.target.value)} placeholder="App name"
            className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500" />
          <div className="flex gap-2">
            <select value={appType} onChange={(e) => setAppType(e.target.value)}
              className="px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500">
              {['web', 'mobile', 'desktop', 'service'].map((t) => <option key={t}>{t}</option>)}
            </select>
          </div>
          <textarea value={redirectUris} onChange={(e) => setRedirectUris(e.target.value)} rows={2}
            placeholder="Redirect URIs (one per line)"
            className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500 resize-none" />
          <div className="flex gap-2">
            <button onClick={() => createMutation.mutate()} disabled={createMutation.isPending || !appName}
              className="flex items-center gap-1.5 px-4 py-2 bg-indigo-600 hover:bg-indigo-700 text-white rounded-lg text-sm font-medium disabled:opacity-60">
              {createMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}Register
            </button>
            <button onClick={() => { setShowCreate(false); setCreateError(null) }}
              className="px-4 py-2 border border-slate-300 rounded-lg text-sm">Cancel</button>
          </div>
        </div>
      )}

      {isLoading ? (
        <div className="flex items-center gap-2 text-slate-400 py-4"><Loader2 className="h-4 w-4 animate-spin" />Loading…</div>
      ) : apps.length > 0 ? (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {apps.map((app: RegisteredApp) => (
            <div key={app.id} className="border border-slate-200 rounded-xl p-4">
              <div className="flex items-start justify-between mb-2">
                <div>
                  <p className="font-semibold text-slate-800">{app.app_name}</p>
                  <div className="flex gap-1.5 mt-1 flex-wrap">
                    <Tag>{app.app_type}</Tag>
                    <Tag color={app.is_active ? 'bg-emerald-100 text-emerald-700' : 'bg-rose-100 text-rose-700'}>
                      {app.is_active ? 'Active' : 'Inactive'}
                    </Tag>
                  </div>
                </div>
                {confirmDelete === app.id ? (
                  <div className="flex gap-1 shrink-0">
                    <button onClick={() => deleteMutation.mutate(app.id)}
                      className="text-xs px-2 py-1 bg-rose-600 text-white rounded">Delete</button>
                    <button onClick={() => setConfirmDelete(null)}
                      className="text-xs px-2 py-1 border border-slate-300 rounded">Cancel</button>
                  </div>
                ) : (
                  <button onClick={() => setConfirmDelete(app.id)} className="text-slate-300 hover:text-rose-500">
                    <Trash2 className="h-4 w-4" />
                  </button>
                )}
              </div>
              {app.client_id && <p className="text-xs text-slate-400 font-mono mt-2 truncate">client_id: {app.client_id}</p>}
              {app.description && <p className="text-xs text-slate-500 mt-1">{app.description}</p>}
            </div>
          ))}
        </div>
      ) : (
        <div className="text-center py-12 text-slate-400">
          <AppWindow className="h-10 w-10 mx-auto mb-3 text-slate-200" />
          <p className="text-sm">No applications registered yet</p>
        </div>
      )}
    </div>
  )
}

// ── Roles Tab ─────────────────────────────────────────────────────────────────

function RolesTab({ orgId }: { orgId: string }) {
  const qc = useQueryClient()
  const [showCreate, setShowCreate] = useState(false)
  const [roleName, setRoleName] = useState('')
  const [roleDesc, setRoleDesc] = useState('')
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null)

  const { data: roles = [], isLoading } = useQuery({
    queryKey: ['roles', orgId],
    queryFn: () => rolesApi.list(orgId),
  })

  const createMutation = useMutation({
    mutationFn: () => rolesApi.create(orgId, { name: roleName, description: roleDesc, permissions: {} }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['roles', orgId] })
      setShowCreate(false); setRoleName(''); setRoleDesc('')
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (roleId: string) => rolesApi.delete(orgId, roleId),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['roles', orgId] }); setConfirmDelete(null) },
  })

  return (
    <div>
      <div className="flex items-center justify-between mb-4">
        <p className="text-sm font-medium text-slate-700">Roles ({roles.length})</p>
        <button onClick={() => setShowCreate(true)}
          className="flex items-center gap-1.5 text-sm text-indigo-600 hover:text-indigo-800 font-medium">
          <Plus className="h-4 w-4" />Create Role
        </button>
      </div>

      {showCreate && (
        <div className="mb-4 p-4 border border-indigo-200 bg-indigo-50 rounded-xl space-y-3">
          <input value={roleName} onChange={(e) => setRoleName(e.target.value)} placeholder="Role name"
            className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500" />
          <input value={roleDesc} onChange={(e) => setRoleDesc(e.target.value)} placeholder="Description (optional)"
            className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500" />
          <div className="flex gap-2">
            <button onClick={() => createMutation.mutate()} disabled={createMutation.isPending || !roleName}
              className="flex items-center gap-1.5 px-4 py-2 bg-indigo-600 hover:bg-indigo-700 text-white rounded-lg text-sm font-medium disabled:opacity-60">
              {createMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}Create
            </button>
            <button onClick={() => setShowCreate(false)} className="px-4 py-2 border border-slate-300 rounded-lg text-sm">Cancel</button>
          </div>
        </div>
      )}

      {isLoading ? (
        <div className="flex items-center gap-2 text-slate-400 py-4"><Loader2 className="h-4 w-4 animate-spin" />Loading…</div>
      ) : (
        <div className="space-y-3">
          {roles.map((role: Role) => (
            <div key={role.id} className="flex items-center gap-4 p-4 border border-slate-200 rounded-xl">
              <div className="w-9 h-9 rounded-lg bg-emerald-100 flex items-center justify-center text-emerald-700 shrink-0">
                <Shield className="h-4 w-4" />
              </div>
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-2 flex-wrap">
                  <p className="font-semibold text-slate-800">{role.name}</p>
                  {role.is_system && <Tag color="bg-amber-100 text-amber-700">system</Tag>}
                  {!role.is_active && <Tag color="bg-slate-100 text-slate-500">inactive</Tag>}
                </div>
                {role.description && <p className="text-xs text-slate-500 mt-0.5">{role.description}</p>}
                <p className="text-xs text-slate-400 mt-0.5">
                  {Object.keys(role.permissions || {}).length} endpoint(s) configured
                </p>
              </div>
              {!role.is_system && (
                confirmDelete === role.id ? (
                  <div className="flex items-center gap-1 shrink-0">
                    <button onClick={() => deleteMutation.mutate(role.id)}
                      className="text-xs px-2 py-1 bg-rose-600 text-white rounded hover:bg-rose-700">Delete</button>
                    <button onClick={() => setConfirmDelete(null)}
                      className="text-xs px-2 py-1 border border-slate-300 rounded">Cancel</button>
                  </div>
                ) : (
                  <button onClick={() => setConfirmDelete(role.id)}
                    className="text-slate-300 hover:text-rose-500 shrink-0">
                    <Trash2 className="h-4 w-4" />
                  </button>
                )
              )}
            </div>
          ))}
          {roles.length === 0 && (
            <div className="text-center py-12 text-slate-400">
              <Shield className="h-10 w-10 mx-auto mb-3 text-slate-200" />
              <p className="text-sm">No custom roles yet</p>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

// ── Endpoints Tab ─────────────────────────────────────────────────────────────

function EndpointsTab({ orgId }: { orgId: string }) {
  const qc = useQueryClient()
  const [showCreate, setShowCreate] = useState(false)
  const [form, setForm] = useState({ endpoint: '', method: 'GET', code: '', name: '' })

  const { data: endpoints = [], isLoading } = useQuery({
    queryKey: ['endpoints', orgId],
    queryFn: () => endpointsApi.list(orgId),
  })

  const createMutation = useMutation({
    mutationFn: () => endpointsApi.register(orgId, form),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['endpoints', orgId] })
      setShowCreate(false)
      setForm({ endpoint: '', method: 'GET', code: '', name: '' })
    },
  })

  return (
    <div>
      <div className="flex items-center justify-between mb-4">
        <p className="text-sm font-medium text-slate-700">Endpoints ({endpoints.length})</p>
        <button onClick={() => setShowCreate(true)}
          className="flex items-center gap-1.5 text-sm text-indigo-600 hover:text-indigo-800 font-medium">
          <Plus className="h-4 w-4" />Register Endpoint
        </button>
      </div>

      {showCreate && (
        <div className="mb-4 p-4 border border-indigo-200 bg-indigo-50 rounded-xl space-y-3">
          <div className="flex gap-2">
            <select value={form.method} onChange={(e) => setForm({ ...form, method: e.target.value })}
              className="w-28 px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500">
              {['GET', 'POST', 'PUT', 'PATCH', 'DELETE'].map((m) => <option key={m}>{m}</option>)}
            </select>
            <input value={form.endpoint} onChange={(e) => setForm({ ...form, endpoint: e.target.value })}
              placeholder="/api/path"
              className="flex-1 px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500" />
          </div>
          <div className="flex gap-2">
            <input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })}
              placeholder="Display name" className="flex-1 px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500" />
            <input value={form.code} onChange={(e) => setForm({ ...form, code: e.target.value })}
              placeholder="Code e.g. GET_USERS" className="flex-1 px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500" />
          </div>
          <div className="flex gap-2">
            <button onClick={() => createMutation.mutate()} disabled={createMutation.isPending || !form.endpoint}
              className="flex items-center gap-1.5 px-4 py-2 bg-indigo-600 hover:bg-indigo-700 text-white rounded-lg text-sm font-medium disabled:opacity-60">
              {createMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}Register
            </button>
            <button onClick={() => setShowCreate(false)} className="px-4 py-2 border border-slate-300 rounded-lg text-sm">Cancel</button>
          </div>
        </div>
      )}

      {isLoading ? (
        <div className="flex items-center gap-2 text-slate-400 py-4"><Loader2 className="h-4 w-4 animate-spin" />Loading…</div>
      ) : endpoints.length > 0 ? (
        <div className="space-y-2">
          {endpoints.map((ep: RegisteredEndpoint) => (
            <div key={ep.id} className="flex items-center gap-3 p-3 border border-slate-200 rounded-lg">
              {ep.method && <Tag color={METHOD_COLORS[ep.method] ?? 'bg-slate-100 text-slate-600'}>{ep.method}</Tag>}
              <code className="text-sm text-slate-700 font-mono flex-1 truncate">{ep.endpoint}</code>
              {ep.name && <span className="text-xs text-slate-400 hidden sm:inline">{ep.name}</span>}
            </div>
          ))}
        </div>
      ) : (
        <div className="text-center py-12 text-slate-400">
          <Globe className="h-10 w-10 mx-auto mb-3 text-slate-200" />
          <p className="text-sm">No endpoints registered</p>
        </div>
      )}
    </div>
  )
}

// ── SSO Tab ───────────────────────────────────────────────────────────────────

function SSOTab({ orgId }: { orgId: string }) {
  const qc = useQueryClient()
  const [selectedApp, setSelectedApp] = useState('')
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null)

  const { data: apps = [] } = useQuery({
    queryKey: ['apps', orgId],
    queryFn: () => organizationsApi.listApps(orgId),
  })

  const { data: providers = [] } = useQuery({
    queryKey: ['sso', orgId, selectedApp],
    queryFn: () => organizationsApi.listSSOProviders(orgId, selectedApp),
    enabled: !!selectedApp,
  })

  const deleteMutation = useMutation({
    mutationFn: (ssoId: string) => organizationsApi.deleteSSOProvider(orgId, selectedApp, ssoId),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['sso', orgId, selectedApp] }); setConfirmDelete(null) },
  })

  return (
    <div>
      <p className="text-sm font-medium text-slate-700 mb-4">Application SSO Providers</p>
      <p className="text-sm text-slate-500 mb-4">Configure per-application social login and enterprise SSO credentials.</p>

      {apps.length === 0 ? (
        <div className="text-center py-12 text-slate-400">
          <Key className="h-10 w-10 mx-auto mb-3 text-slate-200" />
          <p className="text-sm">Register an application first to configure SSO providers</p>
        </div>
      ) : (
        <div className="space-y-4">
          <select value={selectedApp} onChange={(e) => setSelectedApp(e.target.value)}
            className="w-full md:w-64 px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500">
            <option value="">Select application…</option>
            {apps.map((app) => <option key={app.id} value={app.id}>{app.app_name}</option>)}
          </select>

          {selectedApp && (
            providers.length > 0 ? (
              <div className="space-y-3">
                {providers.map((p: ApplicationSSOProvider) => (
                  <div key={p.id} className="flex items-center gap-3 p-4 border border-slate-200 rounded-xl">
                    <span className="text-2xl">{SSO_ICONS[p.provider] ?? '🔐'}</span>
                    <div className="flex-1">
                      <p className="font-medium text-slate-800 capitalize">{p.display_name || p.provider}</p>
                      <p className="text-xs text-slate-400">{p.redirect_uri}</p>
                      <div className="flex gap-1 mt-1 flex-wrap">
                        {p.scopes.map((s) => <Tag key={s}>{s}</Tag>)}
                      </div>
                    </div>
                    <Tag color={p.is_active ? 'bg-emerald-100 text-emerald-700' : 'bg-slate-100 text-slate-500'}>
                      {p.is_active ? 'Active' : 'Inactive'}
                    </Tag>
                    {confirmDelete === p.id ? (
                      <div className="flex gap-1 shrink-0">
                        <button onClick={() => deleteMutation.mutate(p.id)} className="text-xs px-2 py-1 bg-rose-600 text-white rounded">Delete</button>
                        <button onClick={() => setConfirmDelete(null)} className="text-xs px-2 py-1 border border-slate-300 rounded">Cancel</button>
                      </div>
                    ) : (
                      <button onClick={() => setConfirmDelete(p.id)} className="text-slate-300 hover:text-rose-500 shrink-0">
                        <Trash2 className="h-4 w-4" />
                      </button>
                    )}
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-sm text-slate-400 py-4 text-center">No SSO providers configured for this app</p>
            )
          )}
        </div>
      )}
    </div>
  )
}

// ── Settings Tab ──────────────────────────────────────────────────────────────

function SettingsTab({ orgId, orgName }: { orgId: string; orgName: string }) {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const [name, setName] = useState(orgName)
  const [description, setDescription] = useState('')
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [success, setSuccess] = useState(false)
  const { logout, completeOrgSelection } = useAuth()

  const updateMutation = useMutation({
    mutationFn: () => organizationsApi.update(orgId, { name, description: description || undefined }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['org', orgId] })
      setSuccess(true)
      setTimeout(() => setSuccess(false), 3000)
    },
    onError: (err: unknown) => {
      const e = err as { response?: { data?: { detail?: string } } }
      setError(e?.response?.data?.detail ?? 'Failed to update')
    },
  })

  const deleteMutation = useMutation({
    mutationFn: () => organizationsApi.deleteOrg(orgId),
    onSuccess: async () => {
      qc.invalidateQueries({ queryKey: ['my-orgs'] })
      const remaining = await authApi.myOrgs().catch(() => [])
      const next = remaining.find((o) => o.id !== orgId)
      if (next) {
        const tokens = await authApi.switchOrg(next.id)
        completeOrgSelection(tokens.access_token, tokens.refresh_token)
        navigate('/organizations')
      } else {
        logout()
        navigate('/login')
      }
    },
  })

  return (
    <div className="max-w-lg space-y-6">
      <div>
        <p className="text-sm font-semibold text-slate-800 mb-4">Organization Settings</p>
        {error && <p className="text-rose-600 text-sm mb-3">{error}</p>}
        {success && <p className="text-emerald-600 text-sm mb-3 flex items-center gap-1"><Check className="h-4 w-4" />Saved</p>}
        <div className="space-y-3">
          <div>
            <label className="block text-sm font-medium text-slate-700 mb-1.5">Name</label>
            <input value={name} onChange={(e) => setName(e.target.value)}
              className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500" />
          </div>
          <div>
            <label className="block text-sm font-medium text-slate-700 mb-1.5">Description</label>
            <textarea value={description} onChange={(e) => setDescription(e.target.value)} rows={3}
              className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500 resize-none" />
          </div>
          <button onClick={() => updateMutation.mutate()} disabled={updateMutation.isPending}
            className="flex items-center gap-2 px-4 py-2 bg-indigo-600 hover:bg-indigo-700 text-white rounded-lg text-sm font-medium disabled:opacity-60">
            {updateMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}Save Changes
          </button>
        </div>
      </div>

      <div className="border-t border-slate-200 pt-6">
        <p className="font-semibold text-rose-600 mb-2">Danger Zone</p>
        <p className="text-sm text-slate-500 mb-3">Deletes all members, apps, roles, and endpoints permanently.</p>
        {!confirmDelete ? (
          <button onClick={() => setConfirmDelete(true)}
            className="flex items-center gap-2 px-4 py-2 border border-rose-300 text-rose-600 hover:bg-rose-50 rounded-lg text-sm font-medium">
            <Trash2 className="h-4 w-4" />Delete Organization
          </button>
        ) : (
          <div className="p-4 bg-rose-50 border border-rose-200 rounded-lg">
            <p className="text-sm font-medium text-rose-800 mb-3">Are you sure? This cannot be undone.</p>
            <div className="flex gap-3">
              <button onClick={() => setConfirmDelete(false)} className="flex-1 py-2 border border-slate-300 rounded-lg text-sm">Cancel</button>
              <button onClick={() => deleteMutation.mutate()} disabled={deleteMutation.isPending}
                className="flex-1 flex items-center justify-center gap-2 py-2 bg-rose-600 hover:bg-rose-700 text-white rounded-lg text-sm disabled:opacity-60">
                {deleteMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}Delete
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}

// ── Main page ─────────────────────────────────────────────────────────────────

export function OrganizationDetailPage() {
  const { orgId } = useParams<{ orgId: string }>()
  const [searchParams, setSearchParams] = useSearchParams()
  const activeTab = (searchParams.get('tab') as TabId) || 'members'

  const { data: org } = useQuery({
    queryKey: ['org', orgId],
    queryFn: () => organizationsApi.getById(orgId!),
    enabled: !!orgId,
  })

  const returnTo = searchParams.get('return_to')
  const showBack = isAllowedReturnTo(returnTo, org?.return_to_origins)

  // Preserve return_to when switching tabs
  const setTab = (tab: TabId) => {
    const next: Record<string, string> = { tab }
    if (returnTo) next.return_to = returnTo
    setSearchParams(next)
  }

  if (!orgId) return null

  return (
    <div className="p-6 max-w-5xl mx-auto">
      {showBack && returnTo && (
        <a
          href={returnTo}
          className="inline-block mb-3 text-sm font-medium text-indigo-600 hover:text-indigo-800"
        >
          ← Back to {new URL(returnTo).hostname}
        </a>
      )}
      <div className="mb-6">
        <h1 className="text-xl font-bold text-slate-900">{org?.name ?? 'Organization'}</h1>
        {org?.description && <p className="text-sm text-slate-500 mt-0.5">{org.description}</p>}
      </div>

      {/* Tab bar */}
      <div className="flex gap-0 border-b border-slate-200 mb-6 overflow-x-auto">
        {TABS.map(({ id, label, icon: Icon }) => (
          <button
            key={id}
            onClick={() => setTab(id)}
            className={`flex items-center gap-1.5 px-4 py-2.5 text-sm font-medium whitespace-nowrap border-b-2 transition-colors ${
              activeTab === id
                ? 'border-indigo-600 text-indigo-600'
                : 'border-transparent text-slate-500 hover:text-slate-700'
            }`}
          >
            <Icon className="h-4 w-4" />
            {label}
          </button>
        ))}
      </div>

      {activeTab === 'members' && <MembersTab orgId={orgId} />}
      {activeTab === 'approles' && <AppRolesTab orgId={orgId} />}
      {activeTab === 'apps' && <AppsTab orgId={orgId} />}
      {activeTab === 'roles' && <RolesTab orgId={orgId} />}
      {activeTab === 'endpoints' && <EndpointsTab orgId={orgId} />}
      {activeTab === 'sso' && <SSOTab orgId={orgId} />}
      {activeTab === 'settings' && <SettingsTab orgId={orgId} orgName={org?.name ?? ''} />}
    </div>
  )
}
