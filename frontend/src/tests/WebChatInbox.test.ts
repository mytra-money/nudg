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

describe('WebChatInbox background refresh', () => {
  let current = thread()

  beforeEach(() => {
    vi.useFakeTimers()
    current = thread()
    vi.mocked(call).mockReset()
    vi.mocked(call).mockImplementation(async (method: string) => {
      if (method.endsWith('list_widget_conversations')) return [conversation]
      if (method.endsWith('get_widget_thread')) return structuredClone(current)
      return {}
    })
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  async function open() {
    const wrapper = mount(WebChatInbox, { props: { conversationName: 'CONV-1' } })
    await flushPromises()
    return wrapper
  }

  it('does not tell the shell to reload on every poll when nothing changed', async () => {
    const wrapper = await open()
    const updates = vi.fn()
    window.addEventListener('nudg:channels-updated', updates)

    for (let i = 0; i < 3; i++) {
      await vi.advanceTimersByTimeAsync(10000)
      await flushPromises()
    }

    window.removeEventListener('nudg:channels-updated', updates)
    expect(updates).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('keeps the same message elements when a poll finds nothing new', async () => {
    const wrapper = await open()
    const before = wrapper.find('[data-testid="web-message"]').element

    await vi.advanceTimersByTimeAsync(10000)
    await flushPromises()

    const after = wrapper.find('[data-testid="web-message"]').element
    expect(after).toBe(before)
    wrapper.unmount()
  })

  it('shows a new message that arrives between polls', async () => {
    const wrapper = await open()
    expect(wrapper.text()).toContain('body MSG-1')

    current = thread(['MSG-1', 'MSG-2'])
    await vi.advanceTimersByTimeAsync(10000)
    await flushPromises()

    expect(wrapper.text()).toContain('body MSG-2')
    wrapper.unmount()
  })

  it('does not poll while the tab is hidden', async () => {
    const wrapper = await open()
    const calls = vi.mocked(call).mock.calls.length
    Object.defineProperty(document, 'hidden', { configurable: true, value: true })

    await vi.advanceTimersByTimeAsync(30000)
    await flushPromises()

    Object.defineProperty(document, 'hidden', { configurable: true, value: false })
    expect(vi.mocked(call).mock.calls.length).toBe(calls)
    wrapper.unmount()
  })
})
