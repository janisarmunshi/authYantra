import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { KeyRound, Loader2, CheckCircle2, XCircle, ShieldCheck } from 'lucide-react'
import { authApi } from '@/api/auth'

type State = 'ask' | 'working' | 'kept' | 'invalid'

/** Opened from the "your account is closed" email. Acts only on a click, since mail scanners open links. */
export function KeepAccountPage() {
  const [searchParams] = useSearchParams()
  const token = searchParams.get('token') ?? ''
  const [state, setState] = useState<State>(token ? 'ask' : 'invalid')
  const [blocked, setBlocked] = useState(false)

  const keep = async () => {
    setState('working')
    try {
      const r = await authApi.keepAccount(token)
      setBlocked(r?.blocked === true)
      setState('kept')
    } catch {
      setState('invalid')
    }
  }

  return (
    <div className="min-h-screen bg-gradient-to-br from-slate-900 via-slate-800 to-indigo-950 flex items-center justify-center p-4">
      <div className="w-full max-w-md">
        <div className="text-center mb-8">
          <div className="inline-flex items-center justify-center w-14 h-14 rounded-2xl bg-indigo-500 mb-4">
            <KeyRound className="h-7 w-7 text-white" />
          </div>
          <h1 className="text-2xl font-bold text-white">authYantra</h1>
          <p className="text-slate-400 text-sm mt-1">Identity & Access Management</p>
        </div>

        <div className="bg-white rounded-2xl shadow-2xl p-8 text-center">
          {(state === 'ask' || state === 'working') && (
            <>
              <div className="inline-flex items-center justify-center w-12 h-12 rounded-full bg-indigo-100 mb-4">
                <ShieldCheck className="h-6 w-6 text-indigo-600" />
              </div>
              <h2 className="text-lg font-semibold text-slate-800 mb-2">Keep your account?</h2>
              <p className="text-sm text-slate-500 mb-6">
                Your account is closed and waiting to be erased. Keep it and everything stays as it was.
              </p>
              <button
                type="button"
                onClick={keep}
                disabled={state === 'working'}
                className="inline-flex items-center gap-2 px-5 py-2.5 bg-indigo-600 hover:bg-indigo-700 disabled:opacity-60 text-white text-sm font-medium rounded-lg transition-colors"
              >
                {state === 'working' && <Loader2 className="h-4 w-4 animate-spin" />}
                Keep my account
              </button>
            </>
          )}

          {state === 'kept' && (
            <>
              <div className="inline-flex items-center justify-center w-12 h-12 rounded-full bg-emerald-100 mb-4">
                <CheckCircle2 className="h-6 w-6 text-emerald-600" />
              </div>
              <h2 className="text-lg font-semibold text-slate-800 mb-2">Your account is kept</h2>
              {blocked ? (
                <p className="text-sm text-slate-500">
                  An administrator has blocked this account, so you cannot sign in yet. Contact them to have the
                  block lifted.
                </p>
              ) : (
                <p className="text-sm text-slate-500">
                  You can sign in again in the app you use. If you did not ask for the deletion, change your
                  password after signing in.
                </p>
              )}
            </>
          )}

          {state === 'invalid' && (
            <>
              <div className="inline-flex items-center justify-center w-12 h-12 rounded-full bg-rose-100 mb-4">
                <XCircle className="h-6 w-6 text-rose-600" />
              </div>
              <h2 className="text-lg font-semibold text-slate-800 mb-2">This link no longer works</h2>
              <p className="text-sm text-slate-500">
                It has been used already, or the waiting period is over and the account has been erased.
              </p>
            </>
          )}
        </div>
      </div>
    </div>
  )
}
