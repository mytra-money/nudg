import { afterEach, describe, expect, it, vi } from 'vitest'
import { computeIsSiteAdmin } from '@/stores/session'
import { sessionFullName, sessionUserImage, userImage, userLabel } from '@/utils/frappeSession'

describe('site admin', () => {
  it('treats Administrator and System Manager as site admins', () => {
    window.user = 'agent@example.com'
    window.roles = ['WhatsApp Manager']
    window.is_system_manager = false
    expect(computeIsSiteAdmin()).toBe(false)

    window.is_system_manager = true
    expect(computeIsSiteAdmin()).toBe(true)
  })

  it('falls back to roles when the boot flag is missing', () => {
    delete window.is_system_manager
    window.user = 'owner@example.com'
    window.roles = ['System Manager']
    expect(computeIsSiteAdmin()).toBe(true)

    window.roles = ['WhatsApp User']
    window.user = 'Administrator'
    expect(computeIsSiteAdmin()).toBe(true)

    window.user = 'agent@example.com'
    expect(computeIsSiteAdmin()).toBe(false)
  })
})

describe('Frappe avatar identity', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('prefers Frappe Desk identity and renders each user’s own image', () => {
    vi.stubGlobal('user', 'me@example.com')
    vi.stubGlobal('user_fullname', 'Older Name')
    vi.stubGlobal('user_image', '/files/older.png')
    vi.stubGlobal('frappe', {
      session: { user: 'me@example.com' },
      boot: {
        user_info: {
          'me@example.com': { fullname: 'Current Name', image: '/files/me.png' },
          'other@example.com': { fullname: 'Other Agent', image: '/files/other.png' },
        },
      },
    })

    expect(sessionFullName()).toBe('Current Name')
    expect(sessionUserImage()).toBe('/files/me.png')
    expect(userLabel('other@example.com')).toBe('Other Agent')
    expect(userImage('other@example.com')).toBe('/files/other.png')
    expect(userImage('another.agent@example.com')).toBe('')
    expect(userLabel('another.agent@example.com')).toBe('another agent')
  })

  it('uses Nudg page boot only for the matching session user', () => {
    vi.stubGlobal('user', 'me@example.com')
    vi.stubGlobal('user_fullname', 'My Name')
    vi.stubGlobal('user_image', '/files/me.png')
    vi.stubGlobal('frappe', undefined)

    expect(sessionFullName()).toBe('My Name')
    expect(sessionUserImage()).toBe('/files/me.png')

    vi.stubGlobal('frappe', { session: { user: 'different@example.com' } })
    expect(sessionFullName()).toBe('different')
    expect(sessionUserImage()).toBe('')
  })
})
