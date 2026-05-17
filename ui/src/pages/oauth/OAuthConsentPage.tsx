/**
 * OAuthConsentPage
 *
 * Handles the browser-redirect OAuth 2.0 Authorization Code flow:
 *   1. External app (myPurse, etc.) redirects user here with client_id, redirect_uri, etc.
 *   2. If user is already logged in → immediately call the backend authorize endpoint
 *      with the Bearer token and follow the redirect back to the external app.
 *   3. If not logged in → show a login form, then complete step 2 after authentication.
 */
import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useForm } from 'react-hook-form'
import { z } from 'zod'
import { zodResolver } from '@hookform/resolvers/zod'
import { Loader2, KeyRound, AlertCircle, ShieldCheck } from 'lucide-react'
import { authApi } from '@/api/auth'
import { tokenStorage } from '@/utils/token'
import { useAuth } from '@/context/AuthContext'

const loginSchema = z.object({
  email: z.string().email('Enter a valid email'),
  password: z.string().min(1, 'Password is required'),
})
type LoginForm = z.infer<typeof loginSchema>

export function OAuthConsentPage() {
  const [params] = useSearchParams()
  const { user, login } = useAuth()

  const clientId = params.get('client_id') ?? ''
  const redirectUri = params.get('redirect_uri') ?? ''
  const responseType = params.get('response_type') ?? 'code'
  const scope = params.get('scope') ?? 'openid profile email'
  const state = params.get('state') ?? ''
  const codeChallenge = params.get('code_challenge') ?? ''
  const codeChallengeMethod = params.get('code_challenge_method') ?? 'S256'
  const nonce = params.get('nonce') ?? ''

  const [status, setStatus] = useState<'loading' | 'login' | 'authorizing' | 'error'>('loading')
  const [errorMsg, setErrorMsg] = useState('')
  const appName = clientId

  const { register, handleSubmit, formState: { errors, isSubmitting } } = useForm<LoginForm>({
    resolver: zodResolver(loginSchema),
  })

  // Build the authorize URL with current query params
  const buildAuthorizeUrl = () => {
    const p = new URLSearchParams({
      client_id: clientId,
      redirect_uri: redirectUri,
      response_type: responseType,
      scope,
    })
    if (state) p.set('state', state)
    if (codeChallenge) p.set('code_challenge', codeChallenge)
    if (codeChallengeMethod) p.set('code_challenge_method', codeChallengeMethod)
    if (nonce) p.set('nonce', nonce)
    return `/oauth/authorize?${p.toString()}`
  }

  /**
   * Call the backend authorize endpoint with the user's Bearer token.
   * The backend returns a 302 redirect to redirect_uri?code=...
   * axios follows redirects by default, but we need to capture the final URL.
   */
  const completeAuthorization = async () => {
    setStatus('authorizing')
    try {
      // Use fetch (not axios) so we can control redirect following
      const url = buildAuthorizeUrl()
      const token = tokenStorage.getAccessToken()
      const resp = await fetch(url, {
        method: 'GET',
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        redirect: 'manual',  // Don't auto-follow redirects
      })

      if (resp.ok) {
        // Backend returns {redirect_url: "..."} when called with Bearer token
        const data = await resp.json().catch(() => ({}))
        if (data.redirect_url) {
          window.location.href = data.redirect_url
          return
        }
        setErrorMsg(data.detail ?? 'Unexpected response from authorization server')
        setStatus('error')
        return
      }

      // Legacy: handle 302 opaque redirect (non-proxied environments)
      if (resp.status === 302 || resp.type === 'opaqueredirect') {
        const location = resp.headers.get('Location')
        if (location) {
          window.location.href = location
          return
        }
      }

      const data = await resp.json().catch(() => ({}))
      setErrorMsg(data.detail ?? `Authorization failed (${resp.status})`)
      setStatus('error')
    } catch (err: unknown) {
      const e = err as { message?: string }
      setErrorMsg(e?.message ?? 'Authorization request failed')
      setStatus('error')
    }
  }

  useEffect(() => {
    if (!clientId || !redirectUri) {
      setErrorMsg('Missing required OAuth parameters (client_id, redirect_uri)')
      setStatus('error')
      return
    }

    if (user && tokenStorage.getAccessToken()) {
      // Already logged in — go straight to authorization
      completeAuthorization()
    } else {
      setStatus('login')
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const onLogin = async (data: LoginForm) => {
    try {
      const resp = await authApi.login(data)
      if (resp.mfa_required) {
        setErrorMsg('MFA required — please log in from the main page first.')
        setStatus('error')
        return
      }
      // Store tokens
      login(resp.access_token, resp.refresh_token)
      // Now complete the OAuth flow
      await completeAuthorization()
    } catch (err: unknown) {
      const e = err as { response?: { data?: { detail?: string } } }
      setErrorMsg(e?.response?.data?.detail ?? 'Login failed')
    }
  }

  // ── Render ────────────────────────────────────────────────────────────────

  if (status === 'loading' || status === 'authorizing') {
    return (
      <div className="min-h-screen bg-gradient-to-br from-slate-900 via-slate-800 to-indigo-950 flex items-center justify-center">
        <div className="text-center text-white">
          <Loader2 className="h-10 w-10 animate-spin mx-auto mb-4 text-indigo-400" />
          <p className="text-slate-300 text-sm">
            {status === 'authorizing' ? 'Completing authorization…' : 'Loading…'}
          </p>
        </div>
      </div>
    )
  }

  if (status === 'error') {
    return (
      <div className="min-h-screen bg-gradient-to-br from-slate-900 via-slate-800 to-indigo-950 flex items-center justify-center p-4">
        <div className="bg-white rounded-2xl shadow-2xl p-8 w-full max-w-md text-center">
          <AlertCircle className="h-10 w-10 text-rose-500 mx-auto mb-4" />
          <h2 className="text-lg font-semibold text-slate-800 mb-2">Authorization Error</h2>
          <p className="text-slate-500 text-sm">{errorMsg}</p>
        </div>
      </div>
    )
  }

  // status === 'login'
  return (
    <div className="min-h-screen bg-gradient-to-br from-slate-900 via-slate-800 to-indigo-950 flex items-center justify-center p-4">
      <div className="w-full max-w-md">
        {/* Header */}
        <div className="text-center mb-8">
          <div className="inline-flex items-center justify-center w-14 h-14 rounded-2xl bg-indigo-500 mb-4">
            <KeyRound className="h-7 w-7 text-white" />
          </div>
          <h1 className="text-2xl font-bold text-white">authYantra</h1>
          <p className="text-slate-400 text-sm mt-1">Identity & Access Management</p>
        </div>

        <div className="bg-white rounded-2xl shadow-2xl p-8">
          {/* App consent banner */}
          <div className="flex items-center gap-3 p-3 bg-indigo-50 border border-indigo-200 rounded-lg mb-6">
            <ShieldCheck className="h-5 w-5 text-indigo-500 shrink-0" />
            <div className="text-sm">
              <p className="font-medium text-slate-800">{appName}</p>
              <p className="text-slate-500 text-xs">is requesting access to your account</p>
            </div>
          </div>

          <h2 className="text-base font-semibold text-slate-800 mb-1">Sign in to continue</h2>
          <p className="text-sm text-slate-500 mb-5">
            Authorize <strong>{appName}</strong> to access your authYantra account.
          </p>

          {errorMsg && (
            <div className="flex items-start gap-2 p-3 mb-4 bg-rose-50 border border-rose-200 rounded-lg text-rose-700 text-sm">
              <AlertCircle className="h-4 w-4 mt-0.5 shrink-0" />
              <span>{errorMsg}</span>
            </div>
          )}

          <form onSubmit={handleSubmit(onLogin)} className="space-y-4">
            <div>
              <label className="block text-sm font-medium text-slate-700 mb-1.5">Email</label>
              <input
                {...register('email')}
                type="email"
                autoComplete="email"
                placeholder="you@example.com"
                className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
              />
              {errors.email && <p className="text-rose-500 text-xs mt-1">{errors.email.message}</p>}
            </div>

            <div>
              <label className="block text-sm font-medium text-slate-700 mb-1.5">Password</label>
              <input
                {...register('password')}
                type="password"
                autoComplete="current-password"
                placeholder="••••••••"
                className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
              />
              {errors.password && <p className="text-rose-500 text-xs mt-1">{errors.password.message}</p>}
            </div>

            <button
              type="submit"
              disabled={isSubmitting}
              className="w-full flex items-center justify-center gap-2 py-2.5 px-4 bg-indigo-600 hover:bg-indigo-700 disabled:opacity-60 text-white font-medium rounded-lg text-sm transition-colors"
            >
              {isSubmitting && <Loader2 className="h-4 w-4 animate-spin" />}
              Sign in & Authorize
            </button>
          </form>

          <p className="text-xs text-slate-400 text-center mt-4">
            Scopes requested: <span className="font-mono">{scope}</span>
          </p>
        </div>
      </div>
    </div>
  )
}
