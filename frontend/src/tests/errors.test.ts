import { describe, expect, it } from 'vitest'
import { errorText, formatErrorMessage } from '@/utils/errors'

describe('formatErrorMessage', () => {
  it('extracts Meta error message from a JSON payload', () => {
    expect(
      formatErrorMessage(
        '{"error":{"message":"Authentication Error","code":190,"type":"OAuthException","fbtrace_id":"x"}}',
      ),
    ).toBe('Authentication Error')
  })

  it('extracts Meta error message for 24h window closed error', () => {
    expect(
      formatErrorMessage(
        '{"error":{"message":"Re-engagement message","code":131047}}',
      ),
    ).toBe('Re-engagement message')
  })

  it('prefers error_user_msg and combines message with details', () => {
    expect(
      formatErrorMessage(
        'Failed to send: {"error":{"message":"Invalid parameter","error_data":{"details":"Missing currency"}}}',
      ),
    ).toBe('Failed to send: Invalid parameter: Missing currency')
  })

  it('leaves short plain text alone', () => {
    expect(formatErrorMessage('Template required')).toBe('Template required')
  })
})

describe('errorText', () => {
  it('strips tracebacks and redacts Meta access tokens', () => {
    expect(
      errorText(
        'Traceback (most recent call last):\n  File "app.py", line 1\nfrappe.exceptions.ValidationError: Bad token EAA12345secret',
      ),
    ).toBe('Bad token EAA[REDACTED]')
  })

  it('extracts Frappe server messages and formats embedded Meta JSON', () => {
    expect(
      errorText({
        messages: ['Failed to send message: {"error":{"message":"Invalid OAuth access token","code":190}}'],
      }),
    ).toBe('Failed to send message: Invalid OAuth access token')
  })

  it('keeps a short Frappe message and uses fallback when empty', () => {
    expect(errorText('Save the Meta App ID, configuration ID, and app secret before connecting.')).toBe(
      'Save the Meta App ID, configuration ID, and app secret before connecting.',
    )
    expect(errorText(null, 'Fallback message')).toBe('Fallback message')
  })
})
