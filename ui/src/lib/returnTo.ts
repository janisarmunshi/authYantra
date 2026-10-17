/**
 * Open-redirect guard for the console's `return_to` parameter.
 * A URL is allowed only when it is http(s) and its origin (scheme + host + port)
 * exactly equals one of the origins registered for the organization's apps.
 */
export function isAllowedReturnTo(
  url: string | null | undefined,
  allowedOrigins: readonly string[] | null | undefined,
): boolean {
  if (!url || !allowedOrigins || allowedOrigins.length === 0) return false
  let parsed: URL
  try {
    parsed = new URL(url)
  } catch {
    return false
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return false
  return allowedOrigins.includes(parsed.origin)
}
