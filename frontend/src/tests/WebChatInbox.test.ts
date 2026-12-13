import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { call } from 'frappe-ui'
import WebChatInbox from '@/components/inbox/WebChatInbox.vue'

vi.mock('frappe-ui', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>()
  return { ...actual, call: vi.fn() }
})

const conversation = {
  name: 'CONV-1',
  contact_name: 'Visitor One',
  status: 'Open',
  unread_count: 0,
  inbox: 'INBOX-1',
}

function thread(messages: string[] = ['MSG-1']) {
  return {
    conversation,
    contact: {},
    messages: messages.map((name) => ({
      name,
      content: `body ${name}`,
      sent_or_received: 'Received',
      sender_full_name: 'Visitor One',
      creation: '2026-12-13 10:00:00',
    })),
    record_actions: [],
  }
}

type Handler = (...args: unknown[]) => void

/** A stand-in for Frappe's realtime bus and its socket. */
function fakeRealtime() {
  const events = new Map<string, Set<Handler>>()
  const sockets = new Map<string, Set<Handler>>()
  const add = (map: Map<string, Set<Handler>>, name: string, fn: Handler) => {
    if (!map.has(name)) map.set(name, new Set())
    map.get(name)!.add(fn)
  }
  window.frappe = {
    realtime: {
      on: (name: string, fn: (data: unknown) => void) => add(events, name, fn as Handler),
      off: (name: string, fn: (data: unknown) => void) => events.get(name)?.delete(fn as Handler),
      socket: {
        on: (name: string, fn: Handler) => add(sockets, name, fn),
        off: (name: string, fn: Handler) => sockets.get(name)?.delete(fn),
      },
    },
  } as unknown as typeof window.frappe
  return {
    emit: (name: string, data: unknown) => events.get(name)?.forEach((fn) => fn(data)),
    socket: (name: string) => sockets.get(name)?.forEach((fn) => fn()),
    listeners: () => [...events.values(), ...sockets.values()].reduce((n, set) => n + set.size, 0),
  }
}

describe('WebChatInbox live updates', () => {
  let current = thread()
  let bus: ReturnType<typeof fakeRealtime>

  beforeEach(() => {
    vi.useFakeTimers()
    current = thread()
    bus = fakeRealtime()
    vi.mocked(call).mockReset()
    vi.mocked(call).mockImplementation(async (method: string) => {
      if (method.endsWith('list_widget_conversations')) return [conversation]
      if (method.endsWith('get_widget_thread')) return structuredClone(current)
      return {}
    })
  })

  afterEach(() => {
    vi.useRealTimers()
    Object.defineProperty(document, 'hidden', { configurable: true, value: false })
  })

  async function open() {
    const wrapper = mount(WebChatInbox, { props: { conversationName: 'CONV-1' } })
    await flushPromises()
    return wrapper
  }

  const fetches = () => vi.mocked(call).mock.calls.length

  it('never polls: nothing is fetched as time passes', async () => {
    const wrapper = await open()
    const before = fetches()

    await vi.advanceTimersByTimeAsync(10 * 60 * 1000)
    await flushPromises()

    expect(fetches()).toBe(before)
    wrapper.unmount()
  })

  it('shows a new message when the live event arrives', async () => {
    const wrapper = await open()
    expect(wrapper.text()).toContain('body MSG-1')

    current = thread(['MSG-1', 'MSG-2'])
    bus.emit('nudg_inbox', { channel: 'web_widget', conversation: 'CONV-1' })
    await flushPromises()

    expect(wrapper.text()).toContain('body MSG-2')
    wrapper.unmount()
  })

  it('ignores events for other conversations and other channels', async () => {
    const wrapper = await open()
    const before = fetches()

    bus.emit('nudg_inbox', { channel: 'web_widget', conversation: 'CONV-OTHER' })
    bus.emit('nudg_inbox', { channel: 'whatsapp', conversation: 'CONV-1' })
    await flushPromises()

    expect(fetches()).toBe(before)
    wrapper.unmount()
  })

  it('keeps the same message elements and stays quiet when an event brings nothing new', async () => {
    const wrapper = await open()
    const updates = vi.fn()
    window.addEventListener('nudg:channels-updated', updates)
    const before = wrapper.find('[data-testid="web-message"]').element

    bus.emit('nudg_inbox', { channel: 'web_widget', conversation: 'CONV-1' })
    await flushPromises()

    window.removeEventListener('nudg:channels-updated', updates)
    expect(wrapper.find('[data-testid="web-message"]').element).toBe(before)
    expect(updates).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('catches up once after the connection drops and comes back', async () => {
    const wrapper = await open()
    current = thread(['MSG-1', 'MSG-2'])

    bus.socket('connect') // first connection is not a reconnect
    await flushPromises()
    expect(wrapper.text()).not.toContain('body MSG-2')

    bus.socket('disconnect')
    bus.socket('connect')
    await flushPromises()

    expect(wrapper.text()).toContain('body MSG-2')
    wrapper.unmount()
  })

  it('catches up when a tab hidden for a while becomes visible again', async () => {
    const wrapper = await open()
    current = thread(['MSG-1', 'MSG-2'])

    Object.defineProperty(document, 'hidden', { configurable: true, value: true })
    document.dispatchEvent(new Event('visibilitychange'))
    await vi.advanceTimersByTimeAsync(60_000)
    Object.defineProperty(document, 'hidden', { configurable: true, value: false })
    document.dispatchEvent(new Event('visibilitychange'))
    await flushPromises()

    expect(wrapper.text()).toContain('body MSG-2')
    wrapper.unmount()
  })

  it('does not catch up after only a brief switch away', async () => {
    const wrapper = await open()
    const before = fetches()

    Object.defineProperty(document, 'hidden', { configurable: true, value: true })
    document.dispatchEvent(new Event('visibilitychange'))
    await vi.advanceTimersByTimeAsync(5_000)
    Object.defineProperty(document, 'hidden', { configurable: true, value: false })
    document.dispatchEvent(new Event('visibilitychange'))
    await flushPromises()

    expect(fetches()).toBe(before)
    wrapper.unmount()
  })

  it('stops listening when it is closed', async () => {
    const wrapper = await open()
    expect(bus.listeners()).toBeGreaterThan(0)

    wrapper.unmount()

    expect(bus.listeners()).toBe(0)
  })
})
