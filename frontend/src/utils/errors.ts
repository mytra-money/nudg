const FALLBACK = 'Something went wrong. Please try again.'

function describeMetaError(data: unknown): string | undefined {
  if (Array.isArray(data)) data = data[0]
  if (!data || typeof data !== 'object') return undefined
  const root = data as Record<string, unknown>
  const error = (root.error && typeof root.error === 'object' ? root.error : root) as Record<string, any>
  if (error.error_user_msg) return String(error.error_user_msg)
  const details = error.error_data?.details
  const message = error.message || error.error_user_title || error.title
  if (message && details && details !== message) return `${message}: ${details}`
  return message || details ? String(message || details) : undefined
}

function parseJson(text: string): unknown {
  try {
    return JSON.parse(text)
  } catch {
    return undefined
  }
}

/** Meta's own reason for a stored WhatsApp error, or the stored text as is. */
export function formatErrorMessage(raw?: string | null): string | undefined {
  const text = String(raw ?? '').trim()
  if (!text) return undefined
  const start = text.search(/[[{]/)
  if (start === -1) return text
  const described = describeMetaError(parseJson(text.slice(start)))
  if (!described) return text
  const prefix = text.slice(0, start).trim().replace(/[:\-–]\s*$/, '')
  return prefix ? `${prefix}: ${described}` : described
}

function exceptionLine(traceback: string): string {
  const lines = traceback.trim().split('\n')
  return (lines[lines.length - 1] || '').replace(/^(?:[A-Za-z_]\w*\.)+\w+:\s*/, '').trim()
}

function plain(text: string): string {
  return text
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&nbsp;/g, ' ')
    .replace(/EAA\w+/g, 'EAA[REDACTED]')
    .replace(/[ \t]+\n/g, '\n')
    .replace(/[ \t]{2,}/g, ' ')
    .replace(/\n{3,}/g, '\n\n')
    .trim()
}

/**
 * The reason a call failed, as Frappe's desk would show it: the `frappe.throw` messages in full,
 * then the exception line (Frappe only sends tracebacks to System Users), then the fallback.
 */
export function errorText(error: unknown, fallback = FALLBACK): string {
  if (typeof error === 'string') {
    const text = error.includes('Traceback (most recent call last)') ? exceptionLine(error) : error
    return formatErrorMessage(plain(text)) || fallback
  }
  if (!error || typeof error !== 'object') return fallback

  const { messages, exc, exc_type } = error as { messages?: unknown; exc?: unknown; exc_type?: unknown }
  const serverMessages = Array.isArray(messages) ? messages.filter(Boolean).map(String) : []
  if (serverMessages.length) return formatErrorMessage(plain(serverMessages.join('\n'))) || fallback
  if (typeof exc === 'string' && exc.trim()) {
    const line = formatErrorMessage(plain(exceptionLine(exc)))
    if (line) return exc_type && !line.startsWith(String(exc_type)) ? `${exc_type}: ${line}` : line
  }
  if (exc_type) return `${fallback} (${exc_type})`
  if (error instanceof Error && error.message) return formatErrorMessage(plain(error.message)) || fallback
  return fallback
}
