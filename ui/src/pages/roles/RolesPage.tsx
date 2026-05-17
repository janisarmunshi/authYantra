import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import {
  Plus, Shield, Loader2, AlertCircle, Trash2, Edit2,
  X, ChevronDown, ChevronUp,
} from 'lucide-react'
import { rolesApi } from '@/api/roles'
import { endpointsApi } from '@/api/endpoints'
import { useAuth } from '@/context/AuthContext'
import { PageHeader } from '@/components/ui/PageHeader'
import type { Role, RegisteredEndpoint, CrudxFlags } from '@/types'

// ── CRUDX helpers ─────────────────────────────────────────────────────────────

const CRUDX_KEYS = ['create', 'read', 'update', 'delete', 'execute'] as const
type CrudxKey = typeof CRUDX_KEYS[number]

const CRUDX_LABELS: Record<CrudxKey, string> = {
  create: 'C', read: 'R', update: 'U', delete: 'D', execute: 'X',
}

const EMPTY_FLAGS: CrudxFlags = {
  create: false, read: false, update: false, delete: false, execute: false,
}

function flagsFromObj(obj?: Partial<CrudxFlags>): CrudxFlags {
  return { ...EMPTY_FLAGS, ...(obj ?? {}) }
}

/** Extract a human-readable error string from any API error. */
function extractError(err: unknown): string {
  const e = err as { response?: { data?: { detail?: unknown } } }
  const detail = e?.response?.data?.detail
  if (!detail) return 'An error occurred'
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    // Pydantic v2 validation errors: [{msg, loc, ...}]
    return detail.map((d: { msg?: string; loc?: string[] }) =>
      [d.loc?.join('.'), d.msg].filter(Boolean).join(': ')
    ).join(' | ')
  }
  return String(detail)
}

// ── CrudxToggle — checkbox group for one endpoint ─────────────────────────────

function CrudxToggle({
  flags,
  onChange,
}: {
  flags: CrudxFlags
  onChange: (flags: CrudxFlags) => void
}) {
  return (
    <div className="flex flex-wrap gap-1.5 mt-2">
      {CRUDX_KEYS.map((key) => {
        const active = flags[key]
        return (
          <button
            key={key}
            type="button"
            onClick={() => onChange({ ...flags, [key]: !active })}
            className={`px-2 py-0.5 rounded text-xs font-mono font-semibold border transition-colors ${
              active
                ? 'bg-indigo-600 text-white border-indigo-600'
                : 'bg-white text-slate-400 border-slate-300 hover:border-indigo-300'
            }`}
            title={key}
          >
            {CRUDX_LABELS[key]}
          </button>
        )
      })}
    </div>
  )
}

// ── Permission row in the expanded card ───────────────────────────────────────

function PermBadges({ flags }: { flags: Partial<CrudxFlags> }) {
  return (
    <div className="flex gap-1">
      {CRUDX_KEYS.map((k) =>
        flags[k] ? (
          <span key={k} className="text-xs px-1.5 py-0.5 bg-indigo-100 text-indigo-700 rounded font-mono font-semibold">
            {CRUDX_LABELS[k]}
          </span>
        ) : null
      )}
    </div>
  )
}

// ── Role create / edit modal ──────────────────────────────────────────────────

type PermEntry = { endpointId: string; flags: CrudxFlags }

function RoleModal({
  orgId,
  role,
  endpoints,
  onClose,
}: {
  orgId: string
  role?: Role
  endpoints: RegisteredEndpoint[]
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const [name, setName] = useState(role?.name ?? '')
  const [description, setDescription] = useState(role?.description ?? '')

  // Build initial perm entries from role.permissions (endpoint_id → CrudxFlags)
  const [perms, setPerms] = useState<PermEntry[]>(() => {
    if (!role) return []
    return Object.entries(role.permissions ?? {}).map(([id, f]) => ({
      endpointId: id,
      flags: flagsFromObj(f as Partial<CrudxFlags>),
    }))
  })

  const isEdit = !!role

  const addRow = () => {
    // Pick first endpoint not already added
    const usedIds = new Set(perms.map((p) => p.endpointId))
    const available = endpoints.find((ep) => !usedIds.has(ep.id))
    if (available) {
      setPerms([...perms, { endpointId: available.id, flags: { ...EMPTY_FLAGS, read: true } }])
    }
  }

  const removeRow = (idx: number) => {
    setPerms(perms.filter((_, i) => i !== idx))
  }

  const updateEndpoint = (idx: number, endpointId: string) => {
    setPerms(perms.map((p, i) => i === idx ? { ...p, endpointId } : p))
  }

  const updateFlags = (idx: number, flags: CrudxFlags) => {
    setPerms(perms.map((p, i) => i === idx ? { ...p, flags } : p))
  }

  const buildPermissionsObj = (): Record<string, Record<string, boolean>> => {
    const obj: Record<string, Record<string, boolean>> = {}
    for (const { endpointId, flags } of perms) {
      if (endpointId) obj[endpointId] = { ...flags }
    }
    return obj
  }

  const mutation = useMutation({
    mutationFn: () => {
      const permissions = buildPermissionsObj()
      if (isEdit) {
        return rolesApi.update(orgId, role!.id, { name, description, permissions })
      }
      return rolesApi.create(orgId, { name, description, permissions })
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['roles', orgId] })
      onClose()
    },
    onError: (err: unknown) => setError(extractError(err)),
  })

  const usedEndpointIds = new Set(perms.map((p) => p.endpointId))

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/50">
      <div className="bg-white rounded-2xl shadow-2xl w-full max-w-2xl p-6 max-h-[90vh] overflow-y-auto">
        <div className="flex items-center justify-between mb-5">
          <h3 className="text-base font-semibold text-slate-900">
            {isEdit ? `Edit Role: ${role!.name}` : 'Create Role'}
          </h3>
          <button onClick={onClose} className="p-1 rounded-lg hover:bg-slate-100">
            <X className="h-5 w-5 text-slate-500" />
          </button>
        </div>

        {error && (
          <div className="flex items-start gap-2 p-3 mb-4 bg-rose-50 border border-rose-200 rounded-lg text-rose-700 text-sm">
            <AlertCircle className="h-4 w-4 mt-0.5 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        <div className="space-y-4">
          {/* Name */}
          <div>
            <label className="block text-sm font-medium text-slate-700 mb-1.5">Role Name</label>
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. editor, viewer, manager"
              className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
            />
          </div>

          {/* Description */}
          <div>
            <label className="block text-sm font-medium text-slate-700 mb-1.5">Description (optional)</label>
            <input
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="What can this role do?"
              className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
            />
          </div>

          {/* Endpoint permissions */}
          <div>
            <div className="flex items-center justify-between mb-2">
              <label className="text-sm font-medium text-slate-700">
                Endpoint Permissions
                <span className="text-xs font-normal text-slate-400 ml-2">
                  C=Create R=Read U=Update D=Delete X=Execute
                </span>
              </label>
              <button
                type="button"
                onClick={addRow}
                disabled={endpoints.length === 0 || usedEndpointIds.size >= endpoints.length}
                className="flex items-center gap-1 text-xs text-indigo-600 hover:text-indigo-800 font-medium disabled:opacity-40"
              >
                <Plus className="h-3.5 w-3.5" />Add endpoint
              </button>
            </div>

            {endpoints.length === 0 && (
              <p className="text-xs text-slate-400 py-2">
                No endpoints registered for this organization yet. Register endpoints first.
              </p>
            )}

            <div className="space-y-2">
              {perms.map((perm, idx) => (
                <div key={idx} className="flex gap-2 items-start p-3 bg-slate-50 rounded-lg border border-slate-200">
                  <div className="flex-1 min-w-0">
                    <select
                      value={perm.endpointId}
                      onChange={(e) => updateEndpoint(idx, e.target.value)}
                      className="w-full px-2 py-1.5 border border-slate-300 rounded-md text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
                    >
                      <option value="">Select endpoint…</option>
                      {endpoints.map((ep) => (
                        <option
                          key={ep.id}
                          value={ep.id}
                          disabled={usedEndpointIds.has(ep.id) && ep.id !== perm.endpointId}
                        >
                          {ep.method ? `[${ep.method}] ` : ''}{ep.endpoint}{ep.name ? ` — ${ep.name}` : ''}
                        </option>
                      ))}
                    </select>
                    <CrudxToggle flags={perm.flags} onChange={(f) => updateFlags(idx, f)} />
                  </div>
                  <button
                    type="button"
                    onClick={() => removeRow(idx)}
                    className="p-1.5 rounded-md hover:bg-rose-50 text-slate-400 hover:text-rose-500"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              ))}

              {perms.length === 0 && endpoints.length > 0 && (
                <p className="text-xs text-slate-400 py-2 text-center">
                  No endpoint permissions yet. Click "Add endpoint" to grant access.
                </p>
              )}
            </div>
          </div>

          <div className="flex gap-3 pt-1">
            <button
              type="button"
              onClick={onClose}
              className="flex-1 py-2 px-4 border border-slate-300 text-slate-700 rounded-lg text-sm font-medium hover:bg-slate-50"
            >
              Cancel
            </button>
            <button
              onClick={() => mutation.mutate()}
              disabled={mutation.isPending || !name.trim()}
              className="flex-1 flex items-center justify-center gap-2 py-2 px-4 bg-indigo-600 hover:bg-indigo-700 text-white rounded-lg text-sm font-medium disabled:opacity-60"
            >
              {mutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
              {isEdit ? 'Save Changes' : 'Create Role'}
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}

// ── Role card ─────────────────────────────────────────────────────────────────

function RoleCard({ role, orgId, endpoints }: {
  role: Role
  orgId: string
  endpoints: RegisteredEndpoint[]
}) {
  const queryClient = useQueryClient()
  const [expanded, setExpanded] = useState(false)
  const [editing, setEditing] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [deleteError, setDeleteError] = useState<string | null>(null)

  const deleteMutation = useMutation({
    mutationFn: () => rolesApi.delete(orgId, role.id),
    onSuccess: () => { queryClient.invalidateQueries({ queryKey: ['roles', orgId] }); setConfirmDelete(false) },
    onError: (err: unknown) => setDeleteError(extractError(err)),
  })

  const permCount = Object.keys(role.permissions ?? {}).length
  const isProtected = role.is_system || ['admin', 'user', 'super_user'].includes(role.name)

  // Build an endpoint lookup so we can show paths instead of raw IDs
  const epById = Object.fromEntries(endpoints.map((ep) => [ep.id, ep]))

  return (
    <>
      <div className="bg-white rounded-xl border border-slate-200 overflow-hidden">
        <div className="flex items-center gap-3 px-5 py-4">
          <div className="w-9 h-9 rounded-lg bg-emerald-100 flex items-center justify-center text-emerald-700">
            <Shield className="h-4 w-4" />
          </div>
          <div className="flex-1 min-w-0">
            <div className="flex items-center gap-2">
              <p className="font-semibold text-slate-800">{role.name}</p>
              {isProtected && (
                <span className="text-xs px-1.5 py-0.5 bg-amber-100 text-amber-700 rounded font-medium">system</span>
              )}
              {!role.is_active && (
                <span className="text-xs px-1.5 py-0.5 bg-slate-100 text-slate-500 rounded font-medium">inactive</span>
              )}
            </div>
            {role.description && <p className="text-xs text-slate-400 truncate">{role.description}</p>}
            <p className="text-xs text-slate-400">
              {permCount} endpoint{permCount !== 1 ? 's' : ''} configured
            </p>
          </div>
          <div className="flex items-center gap-2">
            {!isProtected && (
              <>
                <button
                  onClick={() => setEditing(true)}
                  className="p-1.5 rounded-lg hover:bg-slate-100 text-slate-400 hover:text-slate-600"
                >
                  <Edit2 className="h-3.5 w-3.5" />
                </button>
                {!confirmDelete ? (
                  <button
                    onClick={() => setConfirmDelete(true)}
                    className="p-1.5 rounded-lg hover:bg-rose-50 text-slate-400 hover:text-rose-500"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                ) : (
                  <div className="flex flex-col items-end gap-1">
                    <div className="flex items-center gap-1">
                      <button
                        onClick={() => deleteMutation.mutate()}
                        disabled={deleteMutation.isPending}
                        className="text-xs px-2 py-1 bg-rose-600 text-white rounded hover:bg-rose-700 disabled:opacity-60 flex items-center gap-1"
                      >
                        {deleteMutation.isPending && <Loader2 className="h-3 w-3 animate-spin" />}
                        Delete
                      </button>
                      <button
                        onClick={() => { setConfirmDelete(false); setDeleteError(null) }}
                        className="text-xs px-2 py-1 border border-slate-300 rounded hover:bg-slate-50"
                      >
                        Cancel
                      </button>
                    </div>
                    {deleteError && (
                      <p className="text-rose-600 text-xs flex items-center gap-1">
                        <AlertCircle className="h-3 w-3 shrink-0" />{deleteError}
                      </p>
                    )}
                  </div>
                )}
              </>
            )}
            <button
              onClick={() => setExpanded(!expanded)}
              className="p-1.5 rounded-lg hover:bg-slate-100 text-slate-400"
            >
              {expanded ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
            </button>
          </div>
        </div>

        {expanded && (
          <div className="border-t border-slate-100 px-5 py-3">
            {permCount > 0 ? (
              <div className="space-y-2">
                {Object.entries(role.permissions ?? {}).map(([endpointId, flags]) => {
                  const ep = epById[endpointId]
                  const label = ep
                    ? `${ep.method ? `[${ep.method}] ` : ''}${ep.endpoint}${ep.name ? ` — ${ep.name}` : ''}`
                    : endpointId.slice(0, 16) + '…'
                  return (
                    <div key={endpointId} className="flex items-center gap-2 text-sm flex-wrap">
                      <code className="text-xs font-mono text-slate-600 bg-slate-100 px-1.5 py-0.5 rounded flex-1 min-w-0 truncate">
                        {label}
                      </code>
                      <PermBadges flags={flags as CrudxFlags} />
                    </div>
                  )
                })}
              </div>
            ) : (
              <p className="text-xs text-slate-400">No permissions defined.</p>
            )}
          </div>
        )}
      </div>

      {editing && (
        <RoleModal
          orgId={orgId}
          role={role}
          endpoints={endpoints}
          onClose={() => setEditing(false)}
        />
      )}
    </>
  )
}

// ── Page ──────────────────────────────────────────────────────────────────────

export function RolesPage() {
  const { user } = useAuth()
  const orgId = user?.org_id ?? ''
  const [showCreate, setShowCreate] = useState(false)

  const { data: roles = [], isLoading } = useQuery({
    queryKey: ['roles', orgId],
    queryFn: () => rolesApi.list(orgId),
    enabled: !!orgId,
  })

  const { data: endpoints = [] } = useQuery({
    queryKey: ['endpoints', orgId],
    queryFn: () => endpointsApi.list(orgId),
    enabled: !!orgId,
  })

  return (
    <div className="p-6 max-w-4xl mx-auto">
      <PageHeader
        title="Roles & Permissions"
        description="Define roles and assign CRUDX permissions per endpoint"
        action={
          <button
            onClick={() => setShowCreate(true)}
            className="flex items-center gap-2 px-4 py-2 bg-indigo-600 hover:bg-indigo-700 text-white rounded-lg text-sm font-medium transition-colors"
          >
            <Plus className="h-4 w-4" />New Role
          </button>
        }
      />

      {isLoading ? (
        <div className="flex items-center gap-2 text-slate-500">
          <Loader2 className="h-4 w-4 animate-spin" />Loading roles…
        </div>
      ) : (
        <div className="space-y-3">
          {roles.map((role) => (
            <RoleCard key={role.id} role={role} orgId={orgId} endpoints={endpoints} />
          ))}
          {roles.length === 0 && (
            <div className="text-center py-12 bg-white rounded-xl border border-slate-200">
              <Shield className="h-10 w-10 text-slate-300 mx-auto mb-3" />
              <p className="text-slate-500">No roles defined yet.</p>
            </div>
          )}
        </div>
      )}

      {showCreate && (
        <RoleModal
          orgId={orgId}
          endpoints={endpoints}
          onClose={() => setShowCreate(false)}
        />
      )}
    </div>
  )
}
