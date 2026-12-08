/**
 * Where to go after signing in: only a path inside this console (starts with a single "/"),
 * never another site, so a crafted `next` cannot send someone elsewhere.
 */
export function safeNextPath(raw: string | null | undefined): string | null {
  if (!raw) return null
  if (!raw.startsWith('/') || raw.startsWith('//') || raw.includes('\\')) return null
  return raw
}

/** The sign-in address that brings the person back to `path` afterwards. */
export const loginFor = (path: string): string => `/login?next=${encodeURIComponent(path)}`
