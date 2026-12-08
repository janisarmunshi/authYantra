import type { RegisterForm } from '@/lib/authSchemas'

/**
 * What the server is sent when someone creates an account. The username is optional, and the
 * server refuses an empty one (it must be at least 3 characters), so a blank box is left out.
 */
export function registrationPayload(data: RegisterForm, inviteToken?: string) {
  const username = data.username?.trim()
  return {
    email: data.email.trim(),
    password: data.password,
    ...(username ? { username } : {}),
    ...(inviteToken ? { invite_token: inviteToken } : {}),
  }
}

/** The text to show for a failed request: the server's own words, whether it sent one message or a list. */
export function errorMessage(detail: unknown, fallback: string): string {
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    const first = detail[0] as { msg?: string; loc?: unknown[] } | undefined
    if (first?.msg) {
      const field = Array.isArray(first.loc) ? String(first.loc[first.loc.length - 1]) : ''
      return field && field !== 'body' ? `${field}: ${first.msg}` : first.msg
    }
  }
  return fallback
}
