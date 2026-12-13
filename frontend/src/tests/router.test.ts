import { describe, expect, it } from 'vitest'
import { router, shellNav } from '@/router'

describe('desk routes', () => {
  it('exposes the shell routes in order', () => {
    expect(shellNav.map((item) => item.label)).toEqual([
      'Overview',
      'Inbox',
      'Contacts',
      'Templates',
      'Campaigns',
      'Catalogs',
      'Automation',
      'Reports',
      'Delivery Logs',
      'Channels',
      'Workspace Settings',
    ])
    expect(shellNav.map((item) => item.to)).toEqual([
      '/',
      '/conversations',
      '/contacts',
      '/template-studio',
      '/marketing',
      '/catalogs',
      '/automation',
      '/analytics',
      '/logs',
      '/integrations',
      '/settings',
    ])
    const registered = router.getRoutes().map((item) => item.path)
    for (const item of shellNav) {
      expect(registered).toContain(item.to)
    }
  })
})
