import { useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { useForm } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { Loader2, KeyRound, AlertCircle, Building2, Check } from 'lucide-react'
import { authApi } from '@/api/auth'
import { useAuth } from '@/context/AuthContext'
import { loginSchema, registerSchema, type LoginForm, type RegisterForm } from '@/lib/authSchemas'
import { startGoogleLogin, googleErrorMessage } from '@/lib/googleLogin'
import { safeNextPath } from '@/lib/nextPath'
import { RequestNewLink } from '@/components/RequestNewLink'
import { errorMessage, registrationPayload } from '@/lib/registration'
import type { OrgSummary } from '@/types'

// ── Org selection overlay ─────────────────────────────────────────────────────

function OrgSelector({
  orgs,
  onSelect,
  loading,
}: {
  orgs: OrgSummary[]
  onSelect: (orgId: string) => void
  loading: boolean
}) {
  return (
    <div className="space-y-3">
      <p className="text-sm text-slate-500 mb-4">
        You belong to multiple organizations. Select one to continue.
      </p>
      {orgs.map((org) => (
        <button
          key={org.id}
          onClick={() => onSelect(org.id)}
          disabled={loading}
          className="w-full flex items-center gap-3 p-3 border border-slate-200 rounded-lg hover:border-indigo-300 hover:bg-indigo-50 transition-colors text-left disabled:opacity-60"
        >
          <div className="w-9 h-9 rounded-lg bg-indigo-100 flex items-center justify-center shrink-0">
            <Building2 className="h-4 w-4 text-indigo-600" />
          </div>
          <div className="flex-1 min-w-0">
            <p className="text-sm font-medium text-slate-800 truncate">{org.name}</p>
            <p className="text-xs text-slate-400 capitalize">{org.role}</p>
          </div>
          {loading && <Loader2 className="h-4 w-4 animate-spin text-indigo-500 shrink-0" />}
        </button>
      ))}
    </div>
  )
}

// ── Main page ─────────────────────────────────────────────────────────────────

const WORTHWISE_URL = import.meta.env.VITE_WORTHWISE_URL as string | undefined

export function LoginPage() {
  const { login, completeOrgSelection, setPendingOrgs } = useAuth()
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  // If opened from an invite signup link, pre-fill register tab and carry token
  const inviteToken = searchParams.get('invite') ?? undefined
  // after signing in, go back to the page that was asked for (an invitation link, for example)
  const next = safeNextPath(searchParams.get('next')) ?? '/'
  // a person who just joined from an invitation goes straight on to the app they were invited to
  const finish = () => (inviteToken && WORTHWISE_URL ? window.location.assign(`${WORTHWISE_URL.replace(/\/$/, '')}/?signin=1`) : navigate(next))
  const [tab, setTab] = useState<'login' | 'register'>(inviteToken ? 'register' : 'login')
  const [mfaState, setMfaState] = useState<{ token: string; orgId: string | null } | null>(null)
  const [mfaCode, setMfaCode] = useState('')
  const [mfaError, setMfaError] = useState<string | null>(null)
  const [mfaLoading, setMfaLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [success, setSuccess] = useState<string | null>(
    searchParams.get('changed') === '1' ? 'Password changed. Sign in with your new password.' : null,
  )
  const [inviteExpired, setInviteExpired] = useState(false)
  const [selectingOrg, setSelectingOrg] = useState(false)
  const [pendingOrgs, setPendingOrgsLocal] = useState<OrgSummary[] | null>(null)
  const [pendingTokens, setPendingTokens] = useState<{ access: string; refresh: string } | null>(null)

  const [googleLoading, setGoogleLoading] = useState(false)

  const loginForm = useForm<LoginForm>({ resolver: zodResolver(loginSchema) })
  const registerForm = useForm<RegisterForm>({ resolver: zodResolver(registerSchema) })

  const onGoogleLogin = async () => {
    setError(null)
    setGoogleLoading(true)
    try {
      await startGoogleLogin()
    } catch (err: unknown) {
      setError(googleErrorMessage(err))
      setGoogleLoading(false)
    }
  }

  const onLogin = async (data: LoginForm, afterRegister: boolean = false) => {
    setError(null)
    try {
      const resp = await authApi.login(data)

      // MFA required — show challenge input
      if (resp.mfa_required && resp.mfa_token) {
        setMfaState({ token: resp.mfa_token, orgId: resp.org_id })
        return
      }

      if (resp.needs_org_selection) {
        setPendingTokens({ access: resp.access_token, refresh: resp.refresh_token })
        setPendingOrgsLocal(resp.organizations)
        setPendingOrgs(resp.organizations)
        return
      }

      login(resp.access_token, resp.refresh_token)
      finish()
    } catch (err: unknown) {
      const e = err as { response?: { status?: number; data?: { detail?: unknown } } }
      if (afterRegister) {
        // the account exists; signing in can be done by hand
        setTab('login')
        loginForm.setValue('email', data.email)
        setSuccess('Your account is ready and you have joined the organization. Sign in to continue.')
        return
      }
      if (e?.response?.status === 429) {
        setError('Too many sign-in attempts from this network. Wait a minute and try again.')
        return
      }
      const detail = e?.response?.data?.detail
      setError(
        typeof detail === 'string' ? detail :
        Array.isArray(detail) ? ((detail as Array<{ msg?: string }>)[0]?.msg ?? 'Login failed.') :
        'Login failed. Please check your credentials.'
      )
    }
  }

  const onMfaSubmit = async () => {
    if (!mfaState) return
    setMfaLoading(true)
    setMfaError(null)
    try {
      const resp = await authApi.login({
        email: loginForm.getValues('email'),
        password: loginForm.getValues('password'),
        mfa_code: mfaCode,
      })
      if (resp.mfa_required) {
        setMfaError('Invalid MFA code. Please try again.')
        return
      }
      login(resp.access_token, resp.refresh_token)
      finish()
    } catch (err: unknown) {
      const e = err as { response?: { data?: { detail?: unknown } } }
      const d = e?.response?.data?.detail
      setMfaError(typeof d === 'string' ? d : 'Invalid MFA code')
    } finally {
      setMfaLoading(false)
    }
  }

  const onSelectOrg = async (orgId: string) => {
    if (!pendingTokens) return
    setSelectingOrg(true)
    setError(null)
    try {
      // Temporarily set the partial token so apiClient can attach it
      const { tokenStorage } = await import('@/utils/token')
      tokenStorage.setAccessToken(pendingTokens.access)
      tokenStorage.setRefreshToken(pendingTokens.refresh)

      const resp = await authApi.switchOrg(orgId)
      completeOrgSelection(resp.access_token, resp.refresh_token)
      finish()
    } catch {
      setError('Failed to select organization. Please try again.')
    } finally {
      setSelectingOrg(false)
    }
  }

  const onRegister = async (data: RegisterForm) => {
    setError(null)
    setSuccess(null)
    try {
      await authApi.register(registrationPayload(data, inviteToken))
      if (inviteToken && WORTHWISE_URL) {
        // sign them in with what they just typed, so they do not have to do it again
        await onLogin({ email: data.email.trim(), password: data.password }, true)
        return
      }
      setSuccess(inviteToken
        ? 'Account created and you have joined the organization! You can now sign in.'
        : 'Account created! You can now sign in.')
      setTab('login')
      loginForm.setValue('email', data.email)
    } catch (err: unknown) {
      const e = err as { response?: { data?: { detail?: unknown } } }
      const detail = e?.response?.data?.detail
      if (detail === 'invite_expired') { setInviteExpired(true); return }
      setError(errorMessage(detail, 'Registration failed.'))
    }
  }

  return (
    <div className="min-h-screen bg-gradient-to-br from-slate-900 via-slate-800 to-indigo-950 flex items-center justify-center p-4">
      <div className="w-full max-w-md">
        {/* Logo */}
        <div className="text-center mb-8">
          <div className="inline-flex items-center justify-center w-14 h-14 rounded-2xl bg-indigo-500 mb-4">
            <KeyRound className="h-7 w-7 text-white" />
          </div>
          <h1 className="text-2xl font-bold text-white">authYantra</h1>
          <p className="text-slate-400 text-sm mt-1">Identity & Access Management</p>
        </div>

        <div className="bg-white rounded-2xl shadow-2xl p-8">
          {mfaState ? (
            <>
              <h2 className="text-lg font-semibold text-slate-800 mb-2">Two-Factor Authentication</h2>
              <p className="text-sm text-slate-500 mb-5">Enter the 6-digit code from your authenticator app.</p>
              {mfaError && (
                <div className="flex items-start gap-2 p-3 mb-4 bg-rose-50 border border-rose-200 rounded-lg text-rose-700 text-sm">
                  <AlertCircle className="h-4 w-4 mt-0.5 shrink-0" />{mfaError}
                </div>
              )}
              <input
                value={mfaCode}
                onChange={(e) => setMfaCode(e.target.value)}
                placeholder="000000"
                maxLength={8}
                className="w-full px-3 py-3 border border-slate-300 rounded-lg text-center text-2xl font-mono tracking-widest focus:outline-none focus:ring-2 focus:ring-indigo-500 mb-4"
              />
              <button
                onClick={onMfaSubmit}
                disabled={mfaLoading || mfaCode.length < 6}
                className="w-full flex items-center justify-center gap-2 py-2.5 bg-indigo-600 hover:bg-indigo-700 disabled:opacity-60 text-white font-medium rounded-lg text-sm"
              >
                {mfaLoading && <Loader2 className="h-4 w-4 animate-spin" />}
                Verify
              </button>
              <button onClick={() => setMfaState(null)} className="w-full mt-2 text-sm text-slate-400 hover:text-slate-600">
                ← Back to login
              </button>
            </>
          ) : pendingOrgs ? (
            <>
              <h2 className="text-lg font-semibold text-slate-800 mb-2">Select Organization</h2>
              {error && (
                <div className="flex items-start gap-2 p-3 mb-4 bg-rose-50 border border-rose-200 rounded-lg text-rose-700 text-sm">
                  <AlertCircle className="h-4 w-4 mt-0.5 shrink-0" />{error}
                </div>
              )}
              <OrgSelector orgs={pendingOrgs} onSelect={onSelectOrg} loading={selectingOrg} />
            </>
          ) : (
            <>
              {/* Tabs */}
              <div className="flex gap-1 p-1 bg-slate-100 rounded-lg mb-6">
                {(['login', 'register'] as const).map((t) => (
                  <button
                    key={t}
                    onClick={() => { setTab(t); setError(null); setSuccess(null) }}
                    className={`flex-1 py-1.5 text-sm font-medium rounded-md transition-colors capitalize ${
                      tab === t ? 'bg-white text-slate-800 shadow-sm' : 'text-slate-500 hover:text-slate-700'
                    }`}
                  >
                    {t === 'login' ? 'Sign in' : 'Register'}
                  </button>
                ))}
              </div>

              {inviteExpired && inviteToken && (
                <div className="p-3 mb-5 bg-amber-50 border border-amber-200 rounded-lg space-y-3">
                  <p className="text-sm text-amber-800">This invitation has expired. Ask for a new link and use it to create your account.</p>
                  <RequestNewLink token={inviteToken} />
                </div>
              )}
              {error && (
                <div className="flex items-start gap-2 p-3 mb-5 bg-rose-50 border border-rose-200 rounded-lg text-rose-700 text-sm">
                  <AlertCircle className="h-4 w-4 mt-0.5 shrink-0" /><span>{error}</span>
                </div>
              )}

              {success && (
                <div className="flex items-start gap-2 p-3 mb-5 bg-emerald-50 border border-emerald-200 rounded-lg text-emerald-700 text-sm">
                  <Check className="h-4 w-4 mt-0.5 shrink-0" /><span>{success}</span>
                </div>
              )}

              {tab === 'login' ? (
                <form onSubmit={loginForm.handleSubmit((d) => onLogin(d))} className="space-y-4">
                  <div>
                    <label className="block text-sm font-medium text-slate-700 mb-1.5">Email address</label>
                    <input
                      {...loginForm.register('email')}
                      type="email"
                      autoComplete="email"
                      placeholder="you@example.com"
                      className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
                    />
                    {loginForm.formState.errors.email && (
                      <p className="text-rose-500 text-xs mt-1">{loginForm.formState.errors.email.message}</p>
                    )}
                  </div>

                  <div>
                    <div className="flex items-center justify-between mb-1.5">
                      <label className="text-sm font-medium text-slate-700">Password</label>
                      <Link to="/forgot-password" className="text-xs text-indigo-600 hover:text-indigo-800 font-medium">
                        Forgot password?
                      </Link>
                    </div>
                    <input
                      {...loginForm.register('password')}
                      type="password"
                      autoComplete="current-password"
                      placeholder="••••••••"
                      className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
                    />
                    {loginForm.formState.errors.password && (
                      <p className="text-rose-500 text-xs mt-1">{loginForm.formState.errors.password.message}</p>
                    )}
                  </div>

                  <button
                    type="submit"
                    disabled={loginForm.formState.isSubmitting}
                    className="w-full flex items-center justify-center gap-2 py-2.5 px-4 bg-indigo-600 hover:bg-indigo-700 disabled:opacity-60 text-white font-medium rounded-lg text-sm transition-colors"
                  >
                    {loginForm.formState.isSubmitting && <Loader2 className="h-4 w-4 animate-spin" />}
                    Sign in
                  </button>
                </form>
              ) : (
                <form onSubmit={registerForm.handleSubmit(onRegister)} className="space-y-4">
                  {[
                    { name: 'email' as const, label: 'Email address', type: 'email', placeholder: 'you@example.com' },
                    { name: 'username' as const, label: 'Username (optional)', type: 'text', placeholder: 'johndoe' },
                    { name: 'password' as const, label: 'Password', type: 'password', placeholder: '••••••••' },
                  ].map(({ name, label, type, placeholder }) => (
                    <div key={name}>
                      <label className="block text-sm font-medium text-slate-700 mb-1.5">{label}</label>
                      <input
                        {...registerForm.register(name)}
                        type={type}
                        placeholder={placeholder}
                        className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
                      />
                      {registerForm.formState.errors[name] && (
                        <p className="text-rose-500 text-xs mt-1">{registerForm.formState.errors[name]?.message}</p>
                      )}
                    </div>
                  ))}
                  <button
                    type="submit"
                    disabled={registerForm.formState.isSubmitting}
                    className="w-full flex items-center justify-center gap-2 py-2.5 px-4 bg-indigo-600 hover:bg-indigo-700 disabled:opacity-60 text-white font-medium rounded-lg text-sm transition-colors"
                  >
                    {registerForm.formState.isSubmitting && <Loader2 className="h-4 w-4 animate-spin" />}
                    Create account
                  </button>
                </form>
              )}

              {tab === 'login' && (
                <>
                  <div className="relative my-5">
                    <div className="absolute inset-0 flex items-center"><div className="w-full border-t border-slate-200" /></div>
                    <div className="relative flex justify-center text-xs text-slate-400 bg-white px-2">or continue with</div>
                  </div>
                  <div className="space-y-2.5">
                    <button
                      onClick={onGoogleLogin}
                      disabled={googleLoading}
                      className="w-full flex items-center justify-center gap-2 py-2.5 px-4 border border-slate-300 hover:bg-slate-50 disabled:opacity-60 text-slate-700 font-medium rounded-lg text-sm transition-colors"
                    >
                      {googleLoading ? (
                        <Loader2 className="h-4 w-4 animate-spin" />
                      ) : (
                        <svg className="h-4 w-4" viewBox="0 0 48 48" aria-hidden="true">
                          <path fill="#FFC107" d="M43.611 20.083H42V20H24v8h11.303c-1.649 4.657-6.08 8-11.303 8-6.627 0-12-5.373-12-12s5.373-12 12-12c3.059 0 5.842 1.154 7.961 3.039l5.657-5.657C34.046 6.053 29.268 4 24 4 12.955 4 4 12.955 4 24s8.955 20 20 20 20-8.955 20-20c0-1.341-.138-2.65-.389-3.917z" />
                          <path fill="#FF3D00" d="M6.306 14.691l6.571 4.819C14.655 15.108 18.961 12 24 12c3.059 0 5.842 1.154 7.961 3.039l5.657-5.657C34.046 6.053 29.268 4 24 4 16.318 4 9.656 8.337 6.306 14.691z" />
                          <path fill="#4CAF50" d="M24 44c5.166 0 9.86-1.977 13.409-5.192l-6.19-5.238C29.211 35.091 26.715 36 24 36c-5.202 0-9.619-3.317-11.283-7.946l-6.522 5.025C9.505 39.556 16.227 44 24 44z" />
                          <path fill="#1976D2" d="M43.611 20.083H42V20H24v8h11.303c-.792 2.237-2.231 4.166-4.087 5.571l.003-.002 6.19 5.238C36.971 39.205 44 34 44 24c0-1.341-.138-2.65-.389-3.917z" />
                        </svg>
                      )}
                      Google
                    </button>
                    <button
                      onClick={() => { window.location.href = '/auth/entra/authorize' }}
                      className="w-full flex items-center justify-center gap-2 py-2.5 px-4 border border-slate-300 hover:bg-slate-50 text-slate-700 font-medium rounded-lg text-sm transition-colors"
                    >
                      <svg className="h-4 w-4" viewBox="0 0 21 21" fill="none">
                        <rect x="1" y="1" width="9" height="9" fill="#F25022" />
                        <rect x="11" y="1" width="9" height="9" fill="#7FBA00" />
                        <rect x="1" y="11" width="9" height="9" fill="#00A4EF" />
                        <rect x="11" y="11" width="9" height="9" fill="#FFB900" />
                      </svg>
                      Microsoft Entra ID
                    </button>
                  </div>
                </>
              )}
            </>
          )}
        </div>

        <p className="text-center text-slate-500 text-xs mt-6">
          authYantra Identity & Access Management Service
        </p>
      </div>
    </div>
  )
}
