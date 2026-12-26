import { createContext, useContext, useEffect, useState, type ReactNode } from 'react'
import { KeyRound, Loader2 } from 'lucide-react'
import { authApi } from '@/api/auth'
import { useAuth } from '@/context/AuthContext'

const APP_URL = import.meta.env.VITE_WORTHWISE_URL as string | undefined

/** True for the platform super user: the console shows the Platform section. Each Platform endpoint checks again. */
export const PlatformAccessContext = createContext(false)
export const usePlatformAccess = () => useContext(PlatformAccessContext)

/** Lets only owners, admins and platform super users into the console; everyone else is pointed to the app. */
export function ConsoleGate({ children }: { children: ReactNode }) {
  const { logout, completeOrgSelection } = useAuth()
  const [state, setState] = useState<'checking' | 'allowed' | 'denied'>('checking')
  const [adminOrgs, setAdminOrgs] = useState<{ id: string; name: string }[]>([])
  const [switching, setSwitching] = useState(false)
  const [superUser, setSuperUser] = useState(false)

  useEffect(() => {
    let live = true
    authApi.consoleAccess()
      .then((r) => { if (!live) return; setAdminOrgs(r.admin_orgs ?? []); setSuperUser(r.super_user === true); setState(r.allowed ? 'allowed' : 'denied') })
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
  if (state === 'allowed') return <PlatformAccessContext.Provider value={superUser}>{children}</PlatformAccessContext.Provider>
  return (
    <div className="min-h-screen bg-gradient-to-br from-slate-900 via-slate-800 to-indigo-950 flex items-center justify-center p-4">
      <div className="w-full max-w-md bg-white rounded-2xl shadow-2xl p-8 text-center space-y-4">
        <div className="inline-flex items-center justify-center w-12 h-12 rounded-2xl bg-indigo-500">
          <KeyRound className="h-6 w-6 text-white" />
        </div>
        <h1 className="text-lg font-semibold text-slate-800">This console is for administrators</h1>
        <p className="text-sm text-slate-600">Your account works in CountPanda. Ask an administrator if you need changes to your access.</p>
        {adminOrgs.length > 0 && (
          <div className="space-y-2">
            <p className="text-sm text-slate-600">You manage another organization:</p>
            {adminOrgs.map((o) => (
              <button key={o.id} disabled={switching}
                onClick={async () => {
                  setSwitching(true)
                  try {
                    const t = await authApi.switchOrg(o.id)
                    completeOrgSelection(t.access_token, t.refresh_token)
                    setState('allowed')
                  } finally { setSwitching(false) }
                }}
                className="block w-full px-4 py-2 border border-indigo-300 text-indigo-700 rounded-lg text-sm hover:bg-indigo-50 disabled:opacity-60">
                Manage {o.name}
              </button>
            ))}
          </div>
        )}
        <div className="flex justify-center gap-3">
          {APP_URL && <a href={`${APP_URL.replace(/\/$/, '')}/?signin=1`} className="px-4 py-2 bg-indigo-600 hover:bg-indigo-700 text-white rounded-lg text-sm font-medium">Open CountPanda</a>}
          <button onClick={logout} className="px-4 py-2 border border-slate-300 rounded-lg text-sm text-slate-700 hover:bg-slate-50">Sign out</button>
        </div>
      </div>
    </div>
  )
}
