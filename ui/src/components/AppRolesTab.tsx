import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertCircle, Loader2, Plus } from 'lucide-react'
import { organizationsApi } from '@/api/organizations'
import { roleLabel } from '@/constants/orgRoles'
import { copyRole, PERMISSION_LABELS, roleNameError, toRoleName, type AppCatalog, type CatalogRole } from '@/lib/roleCatalog'

/** The app roles an organization hands out: built-in ones (which it may change for itself) and its own. */
export function AppRolesTab({ orgId }: { orgId: string }) {
  const { data: catalogs = [], isLoading, isError } = useQuery({
    queryKey: ['role-catalogs', orgId],
    queryFn: () => organizationsApi.roleCatalogs(orgId),
  })
  if (isLoading) return <div className="flex items-center gap-2 text-slate-400 py-4"><Loader2 className="h-4 w-4 animate-spin" />Loading…</div>
  if (isError) return <p className="text-sm text-rose-600">The roles could not be loaded.</p>
  if (!catalogs.length) return <p className="text-sm text-slate-500">This organization does not use an app with roles yet.</p>
  return (
    <div className="space-y-8">
      {catalogs.map((c) => <AppRoles key={c.app_id} orgId={orgId} catalog={c} />)}
    </div>
  )
}

function AppRoles({ orgId, catalog }: { orgId: string; catalog: AppCatalog }) {
  const qc = useQueryClient()
  const [editing, setEditing] = useState<{ role: string; permissions: string[]; isNew: boolean } | null>(null)
  const [newName, setNewName] = useState('')
  const [copyFrom, setCopyFrom] = useState('')
  const [error, setError] = useState<string | null>(null)
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ['role-catalogs', orgId] })
    qc.invalidateQueries({ queryKey: ['members', orgId] })
  }
  const save = useMutation({
    mutationFn: (r: { role: string; permissions: string[] }) =>
      organizationsApi.putRolePermissions(orgId, catalog.app_id, r.role, r.permissions),
    onSuccess: () => { setEditing(null); setError(null); refresh() },
    onError: (err: unknown) => setError(detailOf(err) ?? 'The role could not be saved.'),
  })
  const remove = useMutation({
    mutationFn: (role: string) => organizationsApi.deleteRolePermissions(orgId, catalog.app_id, role),
    onSuccess: () => { setEditing(null); setError(null); refresh() },
    onError: (err: unknown) => setError(detailOf(err) ?? 'The role could not be deleted.'),
  })

  const startNew = () => {
    const name = toRoleName(newName)
    const problem = roleNameError(name, catalog.roles.map((r) => r.role))
    if (problem) { setError(problem); return }
    const source = catalog.roles.find((r) => r.role === copyFrom)
    setError(null)
    setEditing({ ...(source ? copyRole(source, name) : { role: name, permissions: [] }), isNew: true })
    setNewName('')
  }

  return (
    <div className="space-y-4">
      <div>
        <p className="text-sm font-medium text-slate-700">{catalog.app_name} roles</p>
        <p className="text-xs text-slate-500">Changes apply to this organization only. People pick them up the next time they sign in.</p>
      </div>
      {error && <p className="flex items-center gap-2 text-sm text-rose-600"><AlertCircle className="h-4 w-4" />{error}</p>}

      <div className="overflow-x-auto rounded-xl border border-slate-200">
        <table className="w-full text-left text-sm">
          <thead>
            <tr className="border-b border-slate-100 bg-slate-50">
              <th className="px-4 py-2 text-xs font-semibold text-slate-500 uppercase">Role</th>
              <th className="px-4 py-2 text-xs font-semibold text-slate-500 uppercase">Can</th>
              <th className="px-4 py-2" />
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {catalog.roles.map((r) => (
              <tr key={r.role}>
                <td className="px-4 py-2 align-top">
                  <p className="font-medium text-slate-800">{roleLabel(r.role)}</p>
                  <p className="text-xs text-slate-400">{r.builtin ? (r.customized ? 'built-in, changed here' : 'built-in') : 'your role'}</p>
                </td>
                <td className="px-4 py-2 text-xs text-slate-600">{summary(r)}</td>
                <td className="px-4 py-2 text-right whitespace-nowrap space-x-2">
                  {r.role !== 'owner' && (
                    <button className="text-xs text-indigo-600 hover:underline"
                      onClick={() => setEditing({ role: r.role, permissions: [...r.permissions], isNew: false })}>
                      Change
                    </button>
                  )}
                  {!r.builtin && <button className="text-xs text-rose-600 hover:underline" onClick={() => remove.mutate(r.role)}>Delete</button>}
                  {r.builtin && r.customized && <button className="text-xs text-slate-600 hover:underline" onClick={() => remove.mutate(r.role)}>Reset to default</button>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="flex flex-wrap items-end gap-2 bg-slate-50 border border-slate-200 rounded-xl p-3">
        <label className="text-xs text-slate-600">New role
          <input value={newName} onChange={(e) => setNewName(e.target.value)} placeholder="e.g. Accountant"
            className="block mt-1 px-3 py-1.5 border border-slate-300 rounded-lg text-sm" />
        </label>
        <label className="text-xs text-slate-600">Start from
          <select value={copyFrom} onChange={(e) => setCopyFrom(e.target.value)} className="block mt-1 px-3 py-1.5 border border-slate-300 rounded-lg text-sm">
            <option value="">Nothing (tick permissions)</option>
            {catalog.roles.map((r) => <option key={r.role} value={r.role}>Copy of {roleLabel(r.role)}</option>)}
          </select>
        </label>
        <button onClick={startNew} className="inline-flex items-center gap-1 px-3 py-1.5 bg-indigo-600 hover:bg-indigo-700 text-white rounded-lg text-sm">
          <Plus className="h-4 w-4" />Create
        </button>
      </div>

      {editing && (
        <div className="border border-indigo-200 rounded-xl p-4 space-y-3 bg-indigo-50/40">
          <p className="text-sm font-medium text-slate-800">{editing.isNew ? 'New role: ' : 'Change '}{roleLabel(editing.role)}</p>
          <div className="grid sm:grid-cols-2 gap-2">
            {PERMISSION_LABELS.map(([perm, label]) => (
              <label key={perm} className="flex items-start gap-2 text-sm text-slate-700">
                <input type="checkbox" className="mt-0.5" checked={editing.permissions.includes(perm)}
                  onChange={(e) => setEditing({
                    ...editing,
                    permissions: e.target.checked ? [...editing.permissions, perm] : editing.permissions.filter((p) => p !== perm),
                  })} />
                {label}
              </label>
            ))}
          </div>
          <div className="flex gap-2">
            <button disabled={save.isPending} onClick={() => save.mutate({ role: editing.role, permissions: editing.permissions })}
              className="px-4 py-1.5 bg-indigo-600 hover:bg-indigo-700 text-white rounded-lg text-sm disabled:opacity-60">Save</button>
            <button onClick={() => setEditing(null)} className="px-4 py-1.5 border border-slate-300 rounded-lg text-sm text-slate-700">Cancel</button>
          </div>
        </div>
      )}
    </div>
  )
}

const LABEL = new Map(PERMISSION_LABELS)
function summary(r: CatalogRole): string {
  if (!r.permissions.length) return 'Nothing yet'
  return r.permissions.map((p) => LABEL.get(p) ?? p).join(' · ')
}

function detailOf(err: unknown): string | null {
  const d = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  return typeof d === 'string' ? d : null
}
