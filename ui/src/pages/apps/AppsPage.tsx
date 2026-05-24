import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useForm } from 'react-hook-form'
import { z } from 'zod'
import { zodResolver } from '@hookform/resolvers/zod'
import { Plus, AppWindow, Loader2, AlertCircle, Copy, Check, Eye, EyeOff, Trash2, Pencil } from 'lucide-react'
import { organizationsApi } from '@/api/organizations'
import { useAuth } from '@/context/AuthContext'
import { PageHeader } from '@/components/ui/PageHeader'
import type { RegisteredApp } from '@/types'

const appSchema = z.object({
  app_name: z.string().min(2, 'App name must be at least 2 characters'),
  app_type: z.enum(['web', 'desktop', 'mobile', 'service']),
  redirect_uris: z.string().optional(),
  is_confidential: z.boolean(),
})
type AppForm = z.infer<typeof appSchema>

function ApiKeyDisplay({ apiKey }: { apiKey: string }) {
  const [visible, setVisible] = useState(false)
  const [copied, setCopied] = useState(false)

  const copy = () => {
    navigator.clipboard.writeText(apiKey)
    setCopied(true)
    setTimeout(() => setCopied(false), 2000)
  }

  return (
    <div className="flex items-center gap-1 mt-1">
      <code className="text-xs font-mono text-slate-600 bg-slate-100 px-2 py-1 rounded flex-1 truncate">
        {visible ? apiKey : '•'.repeat(32)}
      </code>
      <button onClick={() => setVisible(!visible)} className="p-1 rounded hover:bg-slate-100 text-slate-400">
        {visible ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
      </button>
      <button onClick={copy} className="p-1 rounded hover:bg-slate-100 text-slate-400">
        {copied ? <Check className="h-3.5 w-3.5 text-emerald-500" /> : <Copy className="h-3.5 w-3.5" />}
      </button>
    </div>
  )
}

function EditAppModal({ app, orgId, onClose }: { app: RegisteredApp; orgId: string; onClose: () => void }) {
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const [form, setForm] = useState({
    app_name: app.app_name,
    client_id: app.client_id ?? '',
    redirect_uris: app.redirect_uris.join('\n'),
    is_confidential: app.is_confidential,
  })

  const mutation = useMutation({
    mutationFn: () => organizationsApi.updateApp(orgId, app.id, {
      app_name: form.app_name.trim() || undefined,
      client_id: form.client_id.trim() || undefined,
      redirect_uris: form.redirect_uris.split('\n').map(s => s.trim()).filter(Boolean),
      is_confidential: form.is_confidential,
    }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['apps', orgId] })
      onClose()
    },
    onError: (err: unknown) => {
      const e = err as { response?: { data?: { detail?: string } } }
      setError(e?.response?.data?.detail ?? 'Failed to update app')
    },
  })

  const inp = 'w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500'

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/50">
      <div className="bg-white rounded-2xl shadow-2xl w-full max-w-md p-6">
        <h3 className="text-base font-semibold text-slate-900 mb-5">Edit Application</h3>

        {error && (
          <div className="flex items-start gap-2 p-3 mb-4 bg-rose-50 border border-rose-200 rounded-lg text-rose-700 text-sm">
            <AlertCircle className="h-4 w-4 mt-0.5 shrink-0" />{error}
          </div>
        )}

        <div className="space-y-4">
          <div>
            <label className="block text-sm font-medium text-slate-700 mb-1.5">App Name</label>
            <input className={inp} value={form.app_name}
              onChange={e => setForm(p => ({ ...p, app_name: e.target.value }))} />
          </div>

          <div>
            <label className="block text-sm font-medium text-slate-700 mb-1.5">Client ID</label>
            <input className={inp} value={form.client_id}
              placeholder="client_xxxxxxxxxxxx"
              onChange={e => setForm(p => ({ ...p, client_id: e.target.value }))} />
            <p className="text-xs text-slate-400 mt-1">
              Changing this will break existing integrations until they are updated.
            </p>
          </div>

          <div>
            <label className="block text-sm font-medium text-slate-700 mb-1.5">
              Callback / Redirect URIs <span className="text-slate-400 font-normal">(one per line)</span>
            </label>
            <textarea className={`${inp} resize-none`} rows={4}
              placeholder="http://localhost:3000/callback"
              value={form.redirect_uris}
              onChange={e => setForm(p => ({ ...p, redirect_uris: e.target.value }))} />
          </div>

          <label className="flex items-start gap-3 cursor-pointer select-none">
            <input type="checkbox" className="mt-0.5 h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
              checked={form.is_confidential}
              onChange={e => setForm(p => ({ ...p, is_confidential: e.target.checked }))} />
            <div>
              <p className="text-sm font-medium text-slate-700">Confidential client</p>
              <p className="text-xs text-slate-400 mt-0.5">
                Uncheck for browser SPAs and mobile apps using PKCE — they cannot keep a client_secret secure.
                Confidential clients must send a client_secret on every token request.
              </p>
            </div>
          </label>
        </div>

        <div className="flex gap-3 pt-5">
          <button type="button" onClick={onClose}
            className="flex-1 py-2 px-4 border border-slate-300 text-slate-700 rounded-lg text-sm font-medium hover:bg-slate-50">
            Cancel
          </button>
          <button onClick={() => mutation.mutate()} disabled={mutation.isPending}
            className="flex-1 flex items-center justify-center gap-2 py-2 px-4 bg-indigo-600 hover:bg-indigo-700 text-white rounded-lg text-sm font-medium disabled:opacity-60">
            {mutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
            Save Changes
          </button>
        </div>
      </div>
    </div>
  )
}

function AppCard({ app, orgId }: { app: RegisteredApp; orgId: string }) {
  const queryClient = useQueryClient()
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [deleteError, setDeleteError] = useState<string | null>(null)
  const [showEdit, setShowEdit] = useState(false)

  const deleteMutation = useMutation({
    mutationFn: () => organizationsApi.deleteApp(orgId, app.id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['apps', orgId] }),
    onError: (err: unknown) => {
      const e = err as { response?: { data?: { detail?: string } } }
      setDeleteError(e?.response?.data?.detail ?? 'Failed to delete app')
    },
  })

  const typeColors: Record<string, string> = {
    web: 'bg-indigo-100 text-indigo-700',
    desktop: 'bg-amber-100 text-amber-700',
    mobile: 'bg-emerald-100 text-emerald-700',
    service: 'bg-slate-100 text-slate-700',
  }

  return (
    <div className="bg-white rounded-xl border border-slate-200 p-5">
      <div className="flex items-start justify-between mb-3">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-lg bg-indigo-100 flex items-center justify-center text-indigo-700">
            <AppWindow className="h-5 w-5" />
          </div>
          <div>
            <p className="font-semibold text-slate-800">{app.app_name}</p>
            <span className={`text-xs px-1.5 py-0.5 rounded font-medium ${typeColors[app.app_type] ?? ''}`}>
              {app.app_type}
            </span>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <span className={`text-xs px-2 py-0.5 rounded-full font-medium ${
            app.is_active ? 'bg-emerald-100 text-emerald-700' : 'bg-slate-100 text-slate-500'
          }`}>
            {app.is_active ? 'Active' : 'Inactive'}
          </span>
          <button onClick={() => setShowEdit(true)}
            className="p-1 rounded hover:bg-indigo-50 text-slate-400 hover:text-indigo-500 transition-colors"
            title="Edit app">
            <Pencil className="h-4 w-4" />
          </button>
          {!confirmDelete ? (
            <button onClick={() => setConfirmDelete(true)}
              className="p-1 rounded hover:bg-rose-50 text-slate-400 hover:text-rose-500 transition-colors">
              <Trash2 className="h-4 w-4" />
            </button>
          ) : (
            <div className="flex flex-col items-end gap-1">
              <div className="flex items-center gap-1">
                <button onClick={() => deleteMutation.mutate()} disabled={deleteMutation.isPending}
                  className="text-xs px-2 py-1 bg-rose-600 text-white rounded hover:bg-rose-700 disabled:opacity-60 flex items-center gap-1">
                  {deleteMutation.isPending && <Loader2 className="h-3 w-3 animate-spin" />}
                  Delete
                </button>
                <button onClick={() => { setConfirmDelete(false); setDeleteError(null) }}
                  className="text-xs px-2 py-1 border border-slate-300 rounded hover:bg-slate-50">
                  Cancel
                </button>
              </div>
              {deleteError && (
                <p className="text-rose-600 text-xs flex items-center gap-1">
                  <AlertCircle className="h-3 w-3 shrink-0" />
                  {deleteError}
                </p>
              )}
            </div>
          )}
        </div>
      </div>

      <div className="space-y-2">
        {app.client_id && (
          <div>
            <p className="text-xs text-slate-500 font-medium">Client ID</p>
            <code className="text-xs font-mono text-slate-600 bg-slate-100 px-2 py-1 rounded block truncate mt-0.5">
              {app.client_id}
            </code>
          </div>
        )}
        <div>
          <p className="text-xs text-slate-500 font-medium">API Key</p>
          <ApiKeyDisplay apiKey={app.api_key} />
        </div>
        {app.redirect_uris.length > 0 && (
          <div>
            <p className="text-xs text-slate-500 font-medium mb-1">Redirect URIs</p>
            <ul className="space-y-0.5">
              {app.redirect_uris.map((uri) => (
                <li key={uri}>
                  <code className="text-xs font-mono text-slate-600 bg-slate-50 px-2 py-0.5 rounded block truncate">
                    {uri}
                  </code>
                </li>
              ))}
            </ul>
          </div>
        )}
        <p className="text-xs text-slate-400">
          Registered {new Date(app.created_at).toLocaleDateString()}
        </p>
      </div>

      {showEdit && <EditAppModal app={app} orgId={orgId} onClose={() => setShowEdit(false)} />}
    </div>
  )
}

function CreateAppModal({ orgId, onClose }: { orgId: string; onClose: () => void }) {
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)

  const { register, handleSubmit, formState: { errors } } = useForm<AppForm>({
    resolver: zodResolver(appSchema),
    defaultValues: { app_type: 'web', is_confidential: false },
  })

  const mutation = useMutation({
    mutationFn: (data: AppForm) =>
      organizationsApi.createApp(orgId, {
        app_name: data.app_name,
        app_type: data.app_type,
        redirect_uris: data.redirect_uris
          ? data.redirect_uris.split('\n').map((s) => s.trim()).filter(Boolean)
          : [],
        is_confidential: data.is_confidential,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['apps', orgId] })
      onClose()
    },
    onError: (err: unknown) => {
      const e = err as { response?: { data?: { detail?: string } } }
      setError(e?.response?.data?.detail ?? 'Failed to register app')
    },
  })

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/50">
      <div className="bg-white rounded-2xl shadow-2xl w-full max-w-md p-6">
        <h3 className="text-base font-semibold text-slate-900 mb-5">Register Application</h3>

        {error && (
          <div className="flex items-start gap-2 p-3 mb-4 bg-rose-50 border border-rose-200 rounded-lg text-rose-700 text-sm">
            <AlertCircle className="h-4 w-4 mt-0.5 shrink-0" />{error}
          </div>
        )}

        <form onSubmit={handleSubmit((d) => mutation.mutate(d))} className="space-y-4">
          <div>
            <label className="block text-sm font-medium text-slate-700 mb-1.5">App Name</label>
            <input {...register('app_name')} placeholder="My Application"
              className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500" />
            {errors.app_name && <p className="text-rose-500 text-xs mt-1">{errors.app_name.message}</p>}
          </div>

          <div>
            <label className="block text-sm font-medium text-slate-700 mb-1.5">App Type</label>
            <select {...register('app_type')}
              className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500">
              <option value="web">Web Application</option>
              <option value="desktop">Desktop Application</option>
              <option value="mobile">Mobile Application</option>
              <option value="service">Service / Machine-to-Machine</option>
            </select>
          </div>

          <div>
            <label className="block text-sm font-medium text-slate-700 mb-1.5">
              Redirect URIs <span className="text-slate-400 font-normal">(one per line, optional for service apps)</span>
            </label>
            <textarea {...register('redirect_uris')} rows={3}
              placeholder="https://yourapp.com/auth/callback"
              className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500 resize-none" />
            {errors.redirect_uris && <p className="text-rose-500 text-xs mt-1">{errors.redirect_uris.message}</p>}
          </div>

          <label className="flex items-start gap-3 cursor-pointer select-none">
            <input type="checkbox" {...register('is_confidential')}
              className="mt-0.5 h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500" />
            <div>
              <p className="text-sm font-medium text-slate-700">Confidential client</p>
              <p className="text-xs text-slate-400 mt-0.5">
                Leave unchecked for browser SPAs and mobile apps using PKCE.
                Confidential clients must send a client_secret on every token request.
              </p>
            </div>
          </label>

          <div className="flex gap-3 pt-1">
            <button type="button" onClick={onClose}
              className="flex-1 py-2 px-4 border border-slate-300 text-slate-700 rounded-lg text-sm font-medium hover:bg-slate-50">
              Cancel
            </button>
            <button type="submit" disabled={mutation.isPending}
              className="flex-1 flex items-center justify-center gap-2 py-2 px-4 bg-indigo-600 hover:bg-indigo-700 text-white rounded-lg text-sm font-medium disabled:opacity-60">
              {mutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
              Register App
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}

export function AppsPage() {
  const { user } = useAuth()
  const orgId = user?.org_id ?? ''
  const [showCreate, setShowCreate] = useState(false)

  const { data: apps = [], isLoading } = useQuery({
    queryKey: ['apps', orgId],
    queryFn: () => organizationsApi.listApps(orgId),
    enabled: !!orgId,
  })

  if (!orgId) {
    return (
      <div className="p-6 max-w-4xl mx-auto text-center py-20">
        <AppWindow className="h-10 w-10 text-slate-300 mx-auto mb-3" />
        <p className="text-slate-500">Select an organization to manage applications.</p>
      </div>
    )
  }

  return (
    <div className="p-6 max-w-4xl mx-auto">
      <PageHeader
        title="Applications"
        description="Registered client applications for your organization"
        action={
          <button onClick={() => setShowCreate(true)}
            className="flex items-center gap-2 px-4 py-2 bg-indigo-600 hover:bg-indigo-700 text-white rounded-lg text-sm font-medium transition-colors">
            <Plus className="h-4 w-4" />Register App
          </button>
        }
      />

      <div className="mb-4 p-4 bg-amber-50 border border-amber-200 rounded-xl text-sm text-amber-800">
        <p className="font-medium mb-0.5">API Keys are sensitive</p>
        <p className="text-amber-700">Keep your API keys secure. Use the eye icon to reveal a key.</p>
      </div>

      {isLoading ? (
        <div className="flex items-center gap-2 text-slate-500 text-sm py-8">
          <Loader2 className="h-4 w-4 animate-spin" />Loading…
        </div>
      ) : apps.length > 0 ? (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {apps.map((app) => <AppCard key={app.id} app={app} orgId={orgId} />)}
        </div>
      ) : (
        <div className="text-center py-16 bg-white rounded-xl border border-slate-200">
          <AppWindow className="h-10 w-10 text-slate-300 mx-auto mb-3" />
          <p className="text-slate-500 mb-1">No applications registered yet.</p>
          <p className="text-slate-400 text-sm">Register client apps to get API keys for rate limiting and OAuth.</p>
        </div>
      )}

      {showCreate && <CreateAppModal orgId={orgId} onClose={() => setShowCreate(false)} />}
    </div>
  )
}
