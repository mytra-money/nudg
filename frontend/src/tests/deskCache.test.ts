import { reactive } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useInboxStore } from '@/stores/inbox'
import { useThreadStore } from '@/stores/thread'
import { deskCacheKey, threadAccountAllowed } from '@/utils/deskCache'
import { writeSavedAccount } from '@/utils/accountSelection'
import type { Inbox, Thread } from '@/types'

const { call, createResource } = vi.hoisted(() => ({ call: vi.fn(), createResource: vi.fn() }))

vi.mock('frappe-ui', () => ({ call, createResource, toast: { error: vi.fn() } }))
vi.mock('@/socket', () => ({ onDeskEvent: () => false, getSocket: () => undefined }))

function inboxFor(accounts: Inbox['accounts']): Inbox {
  return {
    mode: 'live',
    connected: true,
    user: 'test@meta.com',
    site: 'mytra-nudg',
    default_account: null,
    can_read_logs: false,
    accounts,
    templates: [],
    conversations: [],
  }
}

function cachedThread(): Thread {
  return {
    profile: {
      name: 'nagarajukodela',
      profile_name: 'nagarajukodela',
      phone_number: '+918465068862',
      whatsapp_account: 'WhatsApp 0564',
      status: 'Active',
    },
    messages: [],
    window: { status: 'closed', expires_at: null, last_incoming_at: null },
    references: [],
    links: [],
  }
}

describe('desk cache isolation', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    localStorage.clear()
    call.mockReset()
    createResource.mockReset().mockImplementation(({ initialData }) => {
      const resource = reactive({
        data: initialData,
        setData(data: unknown) { resource.data = data },
      })
      return resource
    })
    window.csrf_token = 'fixture'
    window.user = 'test@meta.com'
    window.site_name = 'mytra-nudg'
    window.sitename = 'mytra-nudg'
  })

  it('keys saved inbox data by site and user', () => {
    expect(deskCacheKey('thread')).toBe('nudg:thread:mytra-nudg:test@meta.com')
    window.user = 'owner@example.com'
    expect(deskCacheKey('thread')).toBe('nudg:thread:mytra-nudg:owner@example.com')
  })

  it('hides a thread whose WhatsApp account is not on this inbox', () => {
    expect(threadAccountAllowed('WhatsApp 0564', [])).toBe(false)
    expect(threadAccountAllowed('WhatsApp 0564', undefined)).toBe(false)
    expect(threadAccountAllowed('WhatsApp 0564', [{ name: 'WhatsApp 1000' }])).toBe(false)
    expect(threadAccountAllowed('WhatsApp 0564', [{ name: 'WhatsApp 0564' }])).toBe(true)
    expect(threadAccountAllowed(undefined, [{ name: 'WhatsApp 0564' }])).toBe(false)
  })

  const bothAccounts = [
    { name: 'WhatsApp 0564', account_name: 'WhatsApp 0564', status: 'Active' },
    { name: 'WhatsApp 1000', account_name: 'WhatsApp 1000', status: 'Active' },
  ]

  it('refreshes directly into the saved account without persisting inbox or thread data', async () => {
    writeSavedAccount('WhatsApp 1000')
    const inbox = useInboxStore()
    const thread = useThreadStore()
    call.mockImplementation(async (method) => method === 'nudg.api.get_inbox' ? inboxFor(bothAccounts) : [])
    await inbox.load()
    expect(inbox.account).toBe('WhatsApp 1000')
    expect(call).toHaveBeenCalledWith('nudg.api.get_inbox', { account: 'WhatsApp 1000' })
    expect(call).not.toHaveBeenCalledWith('nudg.api.get_inbox', { account: undefined })
    expect(createResource.mock.calls.every(([options]) => !options.cache)).toBe(true)
    expect(thread.thread).toBeNull()
  })

  it('discards a thread response that arrives after changing account', async () => {
    writeSavedAccount('WhatsApp 0564')
    const inbox = useInboxStore()
    inbox.inbox = inboxFor(bothAccounts)
    const thread = useThreadStore()
    let finish!: (thread: Thread) => void
    call.mockImplementation(async (method) => {
      if (method === 'nudg.api.get_thread') return new Promise<Thread>((resolve) => { finish = resolve })
      if (method === 'nudg.api.get_inbox') return inboxFor(bothAccounts)
      return []
    })
    const opening = thread.openProfile(cachedThread().profile.name)
    await inbox.setAccount('WhatsApp 1000')
    finish(cachedThread())
    await opening
    expect(thread.thread).toBeNull()
    expect(thread.profile).toBeNull()
  })

  it('hides a response for a different account even when access to both accounts is granted', async () => {
    writeSavedAccount('WhatsApp 1000')
    useInboxStore().inbox = inboxFor(bothAccounts)
    const thread = useThreadStore()
    call.mockResolvedValue(cachedThread())
    await thread.openProfile(cachedThread().profile.name)
    expect(call).toHaveBeenCalledWith('nudg.api.get_thread', {
      profile: cachedThread().profile.name, account: 'WhatsApp 1000',
    })
    expect(thread.thread).toBeNull()
  })
})
