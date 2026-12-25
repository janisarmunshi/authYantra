import { useEffect, useRef, useState } from 'react'
import { Link, Navigate, useLocation, useSearchParams } from 'react-router-dom'
import { CheckCircle2, AlertCircle, Loader2 } from 'lucide-react'
import { authApi } from '@/api/auth'
import { useAuth } from '@/context/AuthContext'
import { loginFor } from '@/lib/nextPath'
import { RequestNewLink } from '@/components/RequestNewLink'

/** Where people go after joining: the app they were invited to use (set at build time). */
const APP_URL = import.meta.env.VITE_WORTHWISE_URL as string | undefined

type State = { kind: 'working' } | { kind: 'joined' } | { kind: 'expired' } | { kind: 'failed'; message: string; used: boolean; wrongAccount: boolean }

/** The page an invitation email links to: accepts the invitation for whoever is signed in. */
export function AcceptInvitePage() {
  const { isAuthenticated, isLoading, logout, completeOrgSelection } = useAuth()
  const [params] = useSearchParams()
  const location = useLocation()
  const token = params.get('token')
  const [state, setState] = useState<State>({ kind: 'working' })
  const asked = useRef(false)

  useEffect(() => {
    if (isLoading || !isAuthenticated || !token || asked.current) return
    asked.current = true // the page can mount twice in development; an invitation is used once
    authApi
      .acceptInvite(token)
      .then(async (res: { org_id?: string }) => {
        // the session still belongs to the organization they were in before; move it to the new one,
        // so signing in to an app from here starts them in the organization they were invited to
        if (res?.org_id) {
          try {
            const t = await authApi.switchOrg(res.org_id)
            completeOrgSelection(t.access_token, t.refresh_token)
          } catch {
            /* joined all the same: the app picks the organization when they sign in to it */
          }
        }
        setState({ kind: 'joined' })
      })
      .catch((err: unknown) => {
        const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
        if (detail === 'invite_expired') { setState({ kind: 'expired' }); return }
        const message = typeof detail === 'string' ? detail : 'The invitation could not be accepted.'
        setState({
          kind: 'failed', message,
          used: /already-used|already used|already a member/i.test(message),
          wrongAccount: /different email/i.test(message),
        })
      })
  }, [isLoading, isAuthenticated, token, completeOrgSelection])

  if (!token) return <Shell><Problem message="This invitation link is incomplete. Open the link from your email again." /></Shell>
  if (isLoading) return <Shell><Loader2 className="h-6 w-6 animate-spin text-indigo-500 mx-auto" /></Shell>
  // not signed in yet: sign in (or register, from that page), then come straight back here
  if (!isAuthenticated) return <Navigate to={loginFor(`${location.pathname}${location.search}`)} replace />

  return (
    <Shell>
      {state.kind === 'working' && (
        <div className="text-center space-y-2" role="status">
          <Loader2 className="h-6 w-6 animate-spin text-indigo-500 mx-auto" />
          <p className="text-sm text-slate-600">Accepting your invitation…</p>
        </div>
      )}
      {state.kind === 'joined' && (
        <div className="text-center space-y-3" role="status">
          <CheckCircle2 className="h-8 w-8 text-emerald-600 mx-auto" />
          <h2 className="text-lg font-semibold text-slate-900">You have joined the organization</h2>
          <p className="text-sm text-slate-600">Open the app and sign in. You will start in this organization.</p>
          <div className="flex flex-wrap justify-center gap-2 pt-1">
            {APP_URL && <a href={`${APP_URL.replace(/\/$/, '')}/?signin=1`} className="px-4 py-2 bg-indigo-600 hover:bg-indigo-700 text-white rounded-lg text-sm font-medium">Open CountPanda</a>}
            {!APP_URL && <Link to="/" className="px-4 py-2 border border-slate-300 rounded-lg text-sm text-slate-700 hover:bg-slate-50">Continue</Link>}
          </div>
        </div>
      )}
      {state.kind === 'expired' && (
        <div className="space-y-3">
          <Problem message="This invitation has expired." />
          <RequestNewLink token={token} />
        </div>
      )}
      {state.kind === 'failed' && (
        <div className="space-y-3">
          <Problem message={state.message} />
          {state.used && APP_URL && <p className="text-sm text-slate-600 text-center">If you have already joined, <a className="text-indigo-600 underline" href={`${APP_URL.replace(/\/$/, '')}/?signin=1`}>open CountPanda</a> and sign in.</p>}
          {state.wrongAccount && (
            <p className="text-sm text-slate-600 text-center">
              You are signed in as a different person.{' '}
              <button type="button" className="text-indigo-600 underline" onClick={() => logout()}>Sign out</button>, then sign in with the address the invitation was sent to.
            </p>
          )}
        </div>
      )}
    </Shell>
  )
}

function Problem({ message }: { message: string }) {
  return (
    <div className="flex items-start gap-2 text-rose-600 text-sm justify-center" role="alert">
      <AlertCircle className="h-4 w-4 mt-0.5 shrink-0" />
      <span>{message}</span>
    </div>
  )
}

function Shell({ children }: { children: React.ReactNode }) {
  return (
    <div className="min-h-screen bg-gradient-to-br from-slate-900 via-slate-800 to-indigo-950 flex items-center justify-center p-4">
      <div className="w-full max-w-md bg-white rounded-2xl shadow-xl p-8">{children}</div>
    </div>
  )
}
