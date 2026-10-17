import { useEffect, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { Loader2, AlertCircle } from 'lucide-react'
import { authApi } from '@/api/auth'
import { useAuth } from '@/context/AuthContext'
import { GOOGLE_STATE_KEY as STATE_KEY, PENDING_CONSENT_KEY } from '@/lib/googleLogin'

/**
 * Handles the browser redirect back from Google.
 * Google redirects here with ?code&state; we verify the state against the value
 * stashed before the redirect, exchange the code for tokens via the backend,
 * store them, and land the user on the dashboard.
 */
export function GoogleCallbackPage() {
  const [searchParams] = useSearchParams()
  const navigate = useNavigate()
  const { login } = useAuth()
  const [error, setError] = useState<string | null>(null)
  const ran = useRef(false) // guard against React 18 double-invoke in StrictMode

  useEffect(() => {
    if (ran.current) return
    ran.current = true

    const code = searchParams.get('code')
    const state = searchParams.get('state')
    const googleError = searchParams.get('error')

    if (googleError) {
      setError(`Google sign-in was cancelled or failed (${googleError}).`)
      return
    }
    if (!code || !state) {
      setError('Missing authorization code or state from Google.')
      return
    }

    // The state stored before the redirect is mandatory: a callback this browser
    // did not start (login CSRF) is refused before any code exchange.
    const expectedState = sessionStorage.getItem(STATE_KEY)
    if (!expectedState || expectedState !== state) {
      sessionStorage.removeItem(STATE_KEY)
      sessionStorage.removeItem(PENDING_CONSENT_KEY)
      setError('Security check failed (state mismatch). Please try signing in again.')
      return
    }

    ;(async () => {
      try {
        const resp = await authApi.googleCallback(code, state)
        sessionStorage.removeItem(STATE_KEY)
        login(resp.access_token, resp.refresh_token)
        // Resume a pending OAuth consent (same-origin only), else go to the console
        const pending = sessionStorage.getItem(PENDING_CONSENT_KEY)
        if (pending) {
          sessionStorage.removeItem(PENDING_CONSENT_KEY)
          try {
            if (new URL(pending).origin === window.location.origin) {
              window.location.assign(pending)
              return
            }
          } catch {
            /* malformed value: fall through to the default landing page */
          }
        }
        navigate('/', { replace: true })
      } catch (err: unknown) {
        const e = err as { response?: { data?: { detail?: unknown } } }
        const detail = e?.response?.data?.detail
        setError(typeof detail === 'string' ? detail : 'Google sign-in failed. Please try again.')
      }
    })()
  }, [searchParams, login, navigate])

  return (
    <div className="min-h-screen bg-gradient-to-br from-slate-900 via-slate-800 to-indigo-950 flex items-center justify-center p-4">
      <div className="w-full max-w-md bg-white rounded-2xl shadow-2xl p-8 text-center">
        {error ? (
          <>
            <div className="inline-flex items-center justify-center w-12 h-12 rounded-full bg-rose-100 mb-4">
              <AlertCircle className="h-6 w-6 text-rose-600" />
            </div>
            <h2 className="text-lg font-semibold text-slate-800 mb-2">Sign-in failed</h2>
            <p className="text-sm text-slate-500 mb-6">{error}</p>
            <button
              onClick={() => navigate('/login', { replace: true })}
              className="w-full py-2.5 px-4 bg-indigo-600 hover:bg-indigo-700 text-white font-medium rounded-lg text-sm transition-colors"
            >
              Back to sign in
            </button>
          </>
        ) : (
          <>
            <Loader2 className="h-8 w-8 animate-spin text-indigo-500 mx-auto mb-4" />
            <p className="text-sm text-slate-500">Completing Google sign-in…</p>
          </>
        )}
      </div>
    </div>
  )
}
