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
import { zodResolver } from '@hookform/resolvers/zod'
import { Loader2, KeyRound, AlertCircle, ShieldCheck } from 'lucide-react'
import { authApi } from '@/api/auth'
import { tokenStorage, isTokenExpired, parseJwtPayload } from '@/utils/token'
import { useAuth } from '@/context/AuthContext'
import {
  loginSchema, registerSchema, type LoginForm, type RegisterForm,
} from '@/lib/authSchemas'
import { registrationPayload } from '@/lib/registration'
import { startGoogleLogin, googleErrorMessage, PENDING_CONSENT_KEY } from '@/lib/googleLogin'

function apiErrorMessage(err: unknown, fallback: string): string {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) return (detail as Array<{ msg?: string }>)[0]?.msg ?? fallback
  return fallback
}

export function OAuthConsentPage() {
  const [params] = useSearchParams()
  const { login } = useAuth()

  const clientId = params.get('client_id') ?? ''
  const redirectUri = params.get('redirect_uri') ?? ''
  const responseType = params.get('response_type') ?? 'code'
  const scope = params.get('scope') ?? 'openid profile email'
  const state = params.get('state') ?? ''
  const codeChallenge = params.get('code_challenge') ?? ''
  const codeChallengeMethod = params.get('code_challenge_method') ?? 'S256'
  const nonce = params.get('nonce') ?? ''
  // the app wants the person to type their password again (e.g. before showing a secret)
  const freshLogin = params.get('prompt') === 'login'

  const [status, setStatus] = useState<'loading' | 'login' | 'authorizing' | 'error'>('loading')
  const [errorMsg, setErrorMsg] = useState('')
  // the app's own name ("CountPanda"); its client id until the name arrives or if it can't be found
  const [appName, setAppName] = useState(clientId)
  useEffect(() => {
    if (!clientId || !redirectUri) return
    let live = true
    Promise.resolve()
      .then(() => authApi.clientInfo(clientId, redirectUri))
      .then((info) => { if (live && info?.app_name) setAppName(info.app_name) })
      .catch(() => { /* keep showing the client id */ })
    return () => { live = false }
  }, [clientId, redirectUri])

  // an app's "Create account" button asks for the Register tab first
  const [tab, setTab] = useState<'login' | 'register'>(params.get('screen_hint') === 'signup' ? 'register' : 'login')
  const [mfaToken, setMfaToken] = useState<string | null>(null)
  const [mfaCode, setMfaCode] = useState('')
  const [mfaLoading, setMfaLoading] = useState(false)
  const [googleLoading, setGoogleLoading] = useState(false)

  const { register, handleSubmit, formState: { errors, isSubmitting } } = useForm<LoginForm>({
    resolver: zodResolver(loginSchema),
  })
  const registerForm = useForm<RegisterForm>({ resolver: zodResolver(registerSchema) })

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
    if (freshLogin) p.set('prompt', 'login')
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

    // Read the stored token directly: the AuthContext user is not populated yet on a
    // fresh page load (e.g. returning from Google), which would show the form again.
    const existing = tokenStorage.getAccessToken()
    // with prompt=login only a sign-in from the last two minutes counts (e.g. just back from Google)
    const iat = existing ? Number(parseJwtPayload(existing)?.iat ?? 0) : 0
    const fresh = !freshLogin || Date.now() / 1000 - iat < 110
    if (existing && !isTokenExpired(existing) && fresh) {
      // Already logged in — go straight to authorization
      completeAuthorization()
    } else {
      setStatus('login')
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  /** Store first-party tokens, then run the single shared continuation. */
  const finishSignIn = async (accessToken: string, refreshToken: string) => {
    login(accessToken, refreshToken)
    await completeAuthorization()
  }

  const onLogin = async (data: LoginForm) => {
    setErrorMsg('')
    try {
      const resp = await authApi.login(data)
      if (resp.mfa_required && resp.mfa_token) {
        setMfaToken(resp.mfa_token)
        return
      }
      await finishSignIn(resp.access_token, resp.refresh_token)
    } catch (err: unknown) {
      setErrorMsg(apiErrorMessage(err, 'Login failed'))
    }
  }

  const onMfaSubmit = async () => {
    if (!mfaToken) return
    setMfaLoading(true)
    setErrorMsg('')
    try {
      const resp = await authApi.mfaChallenge(mfaToken, mfaCode.trim())
      await finishSignIn(resp.access_token, resp.refresh_token)
    } catch (err: unknown) {
      setErrorMsg(apiErrorMessage(err, 'Invalid MFA code'))
    } finally {
      setMfaLoading(false)
    }
  }

  const onRegister = async (data: RegisterForm) => {
    setErrorMsg('')
    try {
      await authApi.register(registrationPayload(data))
    } catch (err: unknown) {
      setErrorMsg(apiErrorMessage(err, 'Registration failed.'))
      return
    }
    try {
      // Registration issues no tokens, so sign in with the same credentials.
      const resp = await authApi.login({ email: data.email, password: data.password })
      if (resp.mfa_required && resp.mfa_token) {
        setMfaToken(resp.mfa_token)
        return
      }
      await finishSignIn(resp.access_token, resp.refresh_token)
    } catch (err: unknown) {
      // Account exists but automatic sign-in failed: let the user sign in manually.
      setTab('login')
      setErrorMsg(apiErrorMessage(err, 'Account created. Please sign in.'))
    }
  }

  const onGoogle = async () => {
    setErrorMsg('')
    setGoogleLoading(true)
    try {
      // GoogleCallbackPage sends the user back here once tokens are stored.
      await startGoogleLogin({ resumeConsentUrl: window.location.href })
    } catch (err: unknown) {
      sessionStorage.removeItem(PENDING_CONSENT_KEY)
      setErrorMsg(googleErrorMessage(err))
      setGoogleLoading(false)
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

          {errorMsg && (
            <div className="flex items-start gap-2 p-3 mb-4 bg-rose-50 border border-rose-200 rounded-lg text-rose-700 text-sm">
              <AlertCircle className="h-4 w-4 mt-0.5 shrink-0" />
              <span>{errorMsg}</span>
            </div>
          )}

          {mfaToken ? (
            <>
              <h2 className="text-base font-semibold text-slate-800 mb-1">Two-Factor Authentication</h2>
              <p className="text-sm text-slate-500 mb-4">Enter the 6-digit code from your authenticator app.</p>
              <input
                value={mfaCode}
                onChange={(e) => setMfaCode(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter' && mfaCode.trim().length >= 6 && !mfaLoading) onMfaSubmit() }}
                placeholder="000000"
                maxLength={8}
                autoComplete="one-time-code"
                aria-label="Authentication code"
                className="w-full px-3 py-3 border border-slate-300 rounded-lg text-center text-2xl font-mono tracking-widest focus:outline-none focus:ring-2 focus:ring-indigo-500 mb-4"
              />
              <button
                type="button"
                onClick={onMfaSubmit}
                disabled={mfaLoading || mfaCode.trim().length < 6}
                className="w-full flex items-center justify-center gap-2 py-2.5 px-4 bg-indigo-600 hover:bg-indigo-700 disabled:opacity-60 text-white font-medium rounded-lg text-sm transition-colors"
              >
                {mfaLoading && <Loader2 className="h-4 w-4 animate-spin" />}
                Verify &amp; Authorize
              </button>
              <button
                type="button"
                onClick={() => { setMfaToken(null); setMfaCode(''); setErrorMsg('') }}
                className="w-full mt-2 text-sm text-slate-400 hover:text-slate-600"
              >
                ← Back
              </button>
            </>
          ) : (
            <>
              <div className="flex gap-1 p-1 bg-slate-100 rounded-lg mb-5">
                {(['login', 'register'] as const).map((t) => (
                  <button
                    key={t}
                    type="button"
                    onClick={() => { setTab(t); setErrorMsg('') }}
                    className={`flex-1 py-1.5 text-sm font-medium rounded-md transition-colors ${
                      tab === t ? 'bg-white text-slate-800 shadow-sm' : 'text-slate-500 hover:text-slate-700'
                    }`}
                  >
                    {t === 'login' ? 'Sign in' : 'Register'}
                  </button>
                ))}
              </div>

              <p className="text-sm text-slate-500 mb-5">
                {freshLogin
                  ? <>For your safety, confirm your password to continue in <strong>{appName}</strong>.</>
                  : <>{tab === 'login' ? 'Sign in' : 'Create an account'} to authorize <strong>{appName}</strong> to access your authYantra account.</>}
              </p>

              {tab === 'login' ? (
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
                  <button type="submit" disabled={isSubmitting} className="w-full flex items-center justify-center gap-2 py-2.5 px-4 bg-indigo-600 hover:bg-indigo-700 disabled:opacity-60 text-white font-medium rounded-lg text-sm transition-colors">
                    {isSubmitting && <Loader2 className="h-4 w-4 animate-spin" />}
                    Sign in &amp; Authorize
                  </button>
                </form>
              ) : (
                <form onSubmit={registerForm.handleSubmit(onRegister)} className="space-y-4">
                  {[
                    { name: 'email' as const, label: 'Email', type: 'email', placeholder: 'you@example.com', autoComplete: 'email' },
                    { name: 'username' as const, label: 'Username (optional)', type: 'text', placeholder: 'johndoe', autoComplete: 'username' },
                    { name: 'password' as const, label: 'Password', type: 'password', placeholder: '••••••••', autoComplete: 'new-password' },
                  ].map(({ name, label, type, placeholder, autoComplete }) => (
                    <div key={name}>
                      <label className="block text-sm font-medium text-slate-700 mb-1.5">{label}</label>
                      <input
                        {...registerForm.register(name)}
                        type={type}
                        autoComplete={autoComplete}
                        placeholder={placeholder}
                        className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
                      />
                      {registerForm.formState.errors[name] && (
                        <p className="text-rose-500 text-xs mt-1">{registerForm.formState.errors[name]?.message}</p>
                      )}
                    </div>
                  ))}
                  <button type="submit" disabled={registerForm.formState.isSubmitting} className="w-full flex items-center justify-center gap-2 py-2.5 px-4 bg-indigo-600 hover:bg-indigo-700 disabled:opacity-60 text-white font-medium rounded-lg text-sm transition-colors">
                    {registerForm.formState.isSubmitting && <Loader2 className="h-4 w-4 animate-spin" />}
                    Create account &amp; Authorize
                  </button>
                </form>
              )}

              <div className="relative my-5">
                <div className="absolute inset-0 flex items-center"><div className="w-full border-t border-slate-200" /></div>
                <div className="relative flex justify-center text-xs text-slate-400"><span className="bg-white px-2">or</span></div>
              </div>
              <button
                type="button"
                onClick={onGoogle}
                disabled={googleLoading}
                className="w-full flex items-center justify-center gap-2 py-2.5 px-4 border border-slate-300 hover:bg-slate-50 disabled:opacity-60 text-slate-700 font-medium rounded-lg text-sm transition-colors"
              >
                {googleLoading && <Loader2 className="h-4 w-4 animate-spin" />}
                Continue with Google
              </button>
            </>
          )}

          <p className="text-xs text-slate-400 text-center mt-4">
            Scopes requested: <span className="font-mono">{scope}</span>
          </p>
        </div>
      </div>
    </div>
  )
}
