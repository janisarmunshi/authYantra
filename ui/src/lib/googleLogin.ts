import { authApi } from '@/api/auth'

export const GOOGLE_STATE_KEY = 'google_oauth_state'
/** Full URL of the OAuth consent page to resume after a Google round-trip. */
export const PENDING_CONSENT_KEY = 'ay.pendingConsent'

/**
 * Starts the Google sign-in flow: stashes CSRF state and redirects the browser.
 * Only the OAuth consent page passes `resumeConsentUrl`; any other caller clears a
 * leftover pending consent so a later Google login cannot silently resume it.
 */
export async function startGoogleLogin(
  options: { resumeConsentUrl?: string } = {},
): Promise<void> {
  if (options.resumeConsentUrl) {
    sessionStorage.setItem(PENDING_CONSENT_KEY, options.resumeConsentUrl)
  } else {
    sessionStorage.removeItem(PENDING_CONSENT_KEY)
  }
  const redirectUri = `${window.location.origin}/oauth/google/callback`
  const { authorization_url, state } = await authApi.googleAuthorize(redirectUri)
  sessionStorage.setItem(GOOGLE_STATE_KEY, state)
  window.location.href = authorization_url
}

export function googleErrorMessage(err: unknown): string {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  return typeof detail === 'string' ? detail : 'Could not start Google sign-in.'
}
