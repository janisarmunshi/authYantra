import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Plus, Globe, Loader2, AlertCircle } from 'lucide-react'
import { endpointsApi } from '@/api/endpoints'
import { useAuth } from '@/context/AuthContext'
import { PageHeader } from '@/components/ui/PageHeader'

const HTTP_METHODS = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE'] as const

const METHOD_COLORS: Record<string, string> = {
  GET: 'bg-emerald-100 text-emerald-700',
  POST: 'bg-blue-100 text-blue-700',
  PUT: 'bg-amber-100 text-amber-700',
  PATCH: 'bg-violet-100 text-violet-700',
  DELETE: 'bg-rose-100 text-rose-700',
}

function extractError(err: unknown): string {
  const e = err as { response?: { data?: { detail?: unknown } } }
  const d = e?.response?.data?.detail
  if (!d) return 'An error occurred'
  if (typeof d === 'string') return d
  if (Array.isArray(d)) return d.map((x: { msg?: string; loc?: string[] }) =>
    [x.loc?.slice(-1)[0], x.msg].filter(Boolean).join(': ')
  ).join(' | ')
  return String(d)
}

function RegisterModal({ orgId, onClose }: { orgId: string; onClose: () => void }) {
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const [form, setForm] = useState({
    endpoint: '',
    method: 'GET',
    name: '',
    code: '',
    description: '',
  })

  const set = (key: string, value: string) => setForm((f) => ({ ...f, [key]: value }))

  const mutation = useMutation({
    mutationFn: () =>
      endpointsApi.register(orgId, {
        endpoint: form.endpoint,
        method: form.method || undefined,
        name: form.name || undefined,
        code: form.code || undefined,
        description: form.description || undefined,
        actions: ['read'],   // legacy field, kept for compat
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['endpoints', orgId] })
      onClose()
    },
    onError: (err: unknown) => setError(extractError(err)),
  })

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/50">
      <div className="bg-white rounded-2xl shadow-2xl w-full max-w-md p-6">
        <h3 className="text-base font-semibold text-slate-900 mb-5">Register Endpoint</h3>

        {error && (
          <div className="flex items-start gap-2 p-3 mb-4 bg-rose-50 border border-rose-200 rounded-lg text-rose-700 text-sm">
            <AlertCircle className="h-4 w-4 mt-0.5 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        <div className="space-y-4">
          {/* Method + Path */}
          <div>
            <label className="block text-sm font-medium text-slate-700 mb-1.5">Method &amp; Path</label>
            <div className="flex gap-2">
              <select
                value={form.method}
                onChange={(e) => set('method', e.target.value)}
                className="w-28 px-2 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
              >
                {HTTP_METHODS.map((m) => <option key={m}>{m}</option>)}
              </select>
              <input
                value={form.endpoint}
                onChange={(e) => set('endpoint', e.target.value)}
                placeholder="/api/resource"
                className="flex-1 px-3 py-2 border border-slate-300 rounded-lg text-sm font-mono focus:outline-none focus:ring-2 focus:ring-indigo-500"
              />
            </div>
          </div>

          {/* Name */}
          <div>
            <label className="block text-sm font-medium text-slate-700 mb-1.5">
              Display Name <span className="text-slate-400 font-normal">(optional)</span>
            </label>
            <input
              value={form.name}
              onChange={(e) => set('name', e.target.value)}
              placeholder="e.g. Get Users"
              className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
            />
          </div>

          {/* Code */}
          <div>
            <label className="block text-sm font-medium text-slate-700 mb-1.5">
              Code <span className="text-slate-400 font-normal">(optional, machine identifier)</span>
            </label>
            <input
              value={form.code}
              onChange={(e) => set('code', e.target.value)}
              placeholder="e.g. GET_USERS"
              className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm font-mono focus:outline-none focus:ring-2 focus:ring-indigo-500"
            />
          </div>

          {/* Description */}
          <div>
            <label className="block text-sm font-medium text-slate-700 mb-1.5">
              Description <span className="text-slate-400 font-normal">(optional)</span>
            </label>
            <textarea
              value={form.description}
              onChange={(e) => set('description', e.target.value)}
              rows={2}
              placeholder="Describe what this endpoint does"
              className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500 resize-none"
            />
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
              disabled={mutation.isPending || !form.endpoint}
              className="flex-1 flex items-center justify-center gap-2 py-2 px-4 bg-indigo-600 hover:bg-indigo-700 text-white rounded-lg text-sm font-medium disabled:opacity-60"
            >
              {mutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
              Register
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}

export function EndpointsPage() {
  const { user } = useAuth()
  const orgId = user?.org_id ?? ''
  const [showRegister, setShowRegister] = useState(false)

  const { data: endpoints = [], isLoading } = useQuery({
    queryKey: ['endpoints', orgId],
    queryFn: () => endpointsApi.list(orgId),
    enabled: !!orgId,
  })

  if (!orgId) {
    return (
      <div className="p-6 max-w-4xl mx-auto text-center py-20">
        <Globe className="h-10 w-10 text-slate-300 mx-auto mb-3" />
        <p className="text-slate-500">Select an organization to manage endpoints.</p>
      </div>
    )
  }

  return (
    <div className="p-6 max-w-4xl mx-auto">
      <PageHeader
        title="Registered Endpoints"
        description="API endpoints that can be assigned CRUDX permissions in roles"
        action={
          <button
            onClick={() => setShowRegister(true)}
            className="flex items-center gap-2 px-4 py-2 bg-indigo-600 hover:bg-indigo-700 text-white rounded-lg text-sm font-medium transition-colors"
          >
            <Plus className="h-4 w-4" />Register Endpoint
          </button>
        }
      />

      {isLoading ? (
        <div className="flex items-center gap-2 text-slate-500">
          <Loader2 className="h-4 w-4 animate-spin" />Loading…
        </div>
      ) : (
        <div className="bg-white rounded-xl border border-slate-200 overflow-hidden">
          {endpoints.length > 0 ? (
            <div className="overflow-x-auto">
              <table className="w-full text-left">
                <thead>
                  <tr className="border-b border-slate-100 bg-slate-50">
                    <th className="px-4 py-3 text-xs font-semibold text-slate-500 uppercase tracking-wider">Method</th>
                    <th className="px-4 py-3 text-xs font-semibold text-slate-500 uppercase tracking-wider">Path</th>
                    <th className="px-4 py-3 text-xs font-semibold text-slate-500 uppercase tracking-wider hidden sm:table-cell">Name / Code</th>
                    <th className="px-4 py-3 text-xs font-semibold text-slate-500 uppercase tracking-wider hidden md:table-cell">Description</th>
                    <th className="px-4 py-3 text-xs font-semibold text-slate-500 uppercase tracking-wider hidden lg:table-cell">Registered</th>
                  </tr>
                </thead>
                <tbody>
                  {endpoints.map((ep) => (
                    <tr key={ep.id} className="border-b border-slate-100 last:border-0 hover:bg-slate-50">
                      <td className="px-4 py-3">
                        {ep.method ? (
                          <span className={`text-xs px-2 py-0.5 rounded font-mono font-semibold ${METHOD_COLORS[ep.method] ?? 'bg-slate-100 text-slate-600'}`}>
                            {ep.method}
                          </span>
                        ) : (
                          <span className="text-xs text-slate-300">—</span>
                        )}
                      </td>
                      <td className="px-4 py-3">
                        <code className="text-sm font-mono text-slate-800 bg-slate-100 px-2 py-0.5 rounded">
                          {ep.endpoint}
                        </code>
                      </td>
                      <td className="px-4 py-3 hidden sm:table-cell">
                        <div>
                          {ep.name && <p className="text-sm text-slate-700">{ep.name}</p>}
                          {ep.code && <p className="text-xs font-mono text-slate-400">{ep.code}</p>}
                          {!ep.name && !ep.code && <span className="text-xs text-slate-300">—</span>}
                        </div>
                      </td>
                      <td className="px-4 py-3 hidden md:table-cell">
                        <span className="text-sm text-slate-500">{ep.description ?? '—'}</span>
                      </td>
                      <td className="px-4 py-3 hidden lg:table-cell">
                        <span className="text-xs text-slate-400">
                          {new Date(ep.created_at).toLocaleDateString()}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="text-center py-12">
              <Globe className="h-10 w-10 text-slate-300 mx-auto mb-3" />
              <p className="text-slate-500 mb-1">No endpoints registered yet.</p>
              <p className="text-slate-400 text-sm">Register your API endpoints to assign CRUDX permissions in roles.</p>
            </div>
          )}
        </div>
      )}

      {showRegister && <RegisterModal orgId={orgId} onClose={() => setShowRegister(false)} />}
    </div>
  )
}
