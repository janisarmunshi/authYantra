import { useEffect, useState, type ReactNode } from 'react'
import { KeyRound, Loader2 } from 'lucide-react'
import { authApi } from '@/api/auth'
import { useAuth } from '@/context/AuthContext'

const APP_URL = import.meta.env.VITE_WORTHWISE_URL as string | undefined

/** Lets only owners, admins and platform super users into the console; everyone else is pointed to the app. */
export function ConsoleGate({ children }: { children: ReactNode }) {
  const { logout } = useAuth()
  const [state, setState] = useState<'checking' | 'allowed' | 'denied'>('checking')

  useEffect(() => {
    let live = true
    authApi.consoleAccess()
      .then((r) => live && setState(r.allowed ? 'allowed' : 'denied'))
      // a failed check must not open the console
      .catch(() => live && setState('denied'))
    return () => { live = false }
  }, [])

  if (state === 'checking') {
    return (
      <div className="min-h-screen flex items-center justify-center">
        <Loader2 className="h-8 w-8 animate-spin text-indigo-500" />
      </div>
    )
  }
  if (state === 'allowed') return <>{children}</>
  return (
    <div className="min-h-screen bg-gradient-to-br from-slate-900 via-slate-800 to-indigo-950 flex items-center justify-center p-4">
      <div className="w-full max-w-md bg-white rounded-2xl shadow-2xl p-8 text-center space-y-4">
        <div className="inline-flex items-center justify-center w-12 h-12 rounded-2xl bg-indigo-500">
          <KeyRound className="h-6 w-6 text-white" />
        </div>
        <h1 className="text-lg font-semibold text-slate-800">This console is for administrators</h1>
        <p className="text-sm text-slate-600">Your account works in WorthWise. Ask an administrator if you need changes to your access.</p>
        <div className="flex justify-center gap-3">
          {APP_URL && <a href={`${APP_URL.replace(/\/$/, '')}/?signin=1`} className="px-4 py-2 bg-indigo-600 hover:bg-indigo-700 text-white rounded-lg text-sm font-medium">Open WorthWise</a>}
          <button onClick={logout} className="px-4 py-2 border border-slate-300 rounded-lg text-sm text-slate-700 hover:bg-slate-50">Sign out</button>
        </div>
      </div>
    </div>
  )
}
