import type { ReactNode } from 'react'
import { usePlatformAccess } from '@/components/ConsoleGate'

/** Platform pages render only for the platform super user (the server refuses everyone else anyway). */
export function PlatformOnly({ children }: { children: ReactNode }) {
  if (!usePlatformAccess()) {
    return <p className="text-sm text-slate-600">This page is for the platform administrator.</p>
  }
  return <>{children}</>
}
