import { useState } from 'react'
import { Loader2 } from 'lucide-react'
import { authApi } from '@/api/auth'

/** For an expired invitation: asks for a fresh link, which goes to the address the invitation was sent to. */
export function RequestNewLink({ token }: { token: string }) {
  const [state, setState] = useState<'idle' | 'sending' | 'sent' | 'limited' | 'failed'>('idle')
  const ask = () => {
    setState('sending')
    authApi.requestNewInviteLink(token)
      .then(() => setState('sent'))
      .catch((err: unknown) => setState((err as { response?: { status?: number } })?.response?.status === 429 ? 'limited' : 'failed'))
  }
  if (state === 'sent') return <p className="text-sm text-emerald-700 text-center" role="status">A new link is on its way to the address the invitation was sent to.</p>
  return (
    <div className="text-center space-y-2">
      <button type="button" onClick={ask} disabled={state === 'sending'}
        className="inline-flex items-center gap-2 px-4 py-2 bg-indigo-600 hover:bg-indigo-700 disabled:opacity-60 text-white rounded-lg text-sm font-medium">
        {state === 'sending' && <Loader2 className="h-4 w-4 animate-spin" />}Send me a new link
      </button>
      {state === 'limited' && <p className="text-sm text-rose-600">Too many requests for this invitation. Try again in an hour.</p>}
      {state === 'failed' && <p className="text-sm text-rose-600">The request did not go through. Try again in a moment.</p>}
    </div>
  )
}
