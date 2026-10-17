import { authApi } from '@/api/auth'

export const GOOGLE_STATE_KEY = 'google_oauth_state'
/** Full URL of the OAuth consent page to resume after a Google round-trip. */
export const PENDING_CONSENT_KEY = 'ay.pendingConsent'

/** Starts the Google sign-in flow: stashes CSRF state and redirects the browser. */
export async function startGoogleLogin(): Promise<void> {
  const redirectUri = `${window.location.origin}/oauth/google/callback`
  const { authorization_url, state } = await authApi.googleAuthorize(redirectUri)
  sessionStorage.setItem(GOOGLE_STATE_KEY, state)
  window.location.href = authorization_url
}

export function googleErrorMessage(err: unknown): string {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  return typeof detail === 'string' ? detail : 'Could not start Google sign-in.'
}
