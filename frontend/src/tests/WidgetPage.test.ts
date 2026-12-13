import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

/**
 * The visitor widget page (served by Frappe from nudg/www/nudg_widget.html) must be driven by the
 * realtime socket, not by a timer. These tests run the page's own script against a fake socket
 * and a fake API.
 */

const PAGE = resolve(__dirname, '../../../nudg/www/nudg_widget.html')

type Handler = (...args: unknown[]) => void

class FakeSocket {
  connected = false
  handlers: Record<string, Handler[]> = {}
  emitted: unknown[][] = []
  constructor(public url: string, public options: Record<string, unknown>) {}
  on(event: string, handler: Handler) {
    ;(this.handlers[event] ||= []).push(handler)
    return this
  }
  emit(...args: unknown[]) {
    this.emitted.push(args)
  }
  fire(event: string, ...args: unknown[]) {
    for (const handler of this.handlers[event] || []) handler(...args)
  }
  connect() {
    this.connected = true
    this.fire('connect')
  }
  drop() {
    this.connected = false
    this.fire('disconnect', 'transport close')
  }
}

interface ApiCall {
  method: string
  args: Record<string, unknown>
}

const MESSAGE = (name: string, content: string, received = false, creation = '2026-01-01 10:00:00.000001') => ({
  name,
  content,
  sent_or_received: received ? 'Received' : 'Sent',
  sender_full_name: received ? 'You' : 'Asha',
  content_type: 'text',
  creation,
})

let sockets: FakeSocket[]
let docListeners: Array<[string, EventListenerOrEventListenerObject]>
let calls: ApiCall[]
let responses: Record<string, (args: Record<string, unknown>) => unknown>

function install() {
  const html = readFileSync(PAGE, 'utf-8')
  const body = html.slice(html.indexOf('<body>') + 6, html.indexOf('<script src'))
  const script = /<script>([\s\S]*?)<\/script>/.exec(html)![1]
  const values: Record<string, unknown> = {
    website_token: 'wgt_test',
    csrf_token: null,
    socket_site: 'site.example.com',
    socket_dev_port: null,
  }
  const source = script.replace(/\{\{\s*(\w+)\s*\|\s*tojson\s*\}\}/g, (_m, key: string) => JSON.stringify(values[key]))
  document.body.innerHTML = body
  new Function(source)()
}

async function settle() {
  await vi.advanceTimersByTimeAsync(0)
  await vi.advanceTimersByTimeAsync(0)
}

function apiCalls(method: string) {
  return calls.filter((c) => c.method === method)
}

function bubbles(): string[] {
  return Array.from(document.querySelectorAll('.bubble')).map((el) => el.textContent || '')
}

beforeEach(() => {
  vi.useFakeTimers()
  sockets = []
  docListeners = []
  const addListener = document.addEventListener.bind(document)
  vi.spyOn(document, 'addEventListener').mockImplementation((type: string, listener: EventListenerOrEventListenerObject, options?: boolean | AddEventListenerOptions) => {
    docListeners.push([type, listener])
    addListener(type, listener, options)
  })
  calls = []
  localStorage.clear()
  responses = {
    init_widget: () => ({ welcome_title: 'Support', pre_chat_enabled: false }),
    create_or_resume_session: () => ({ session_token: 'sess', pubsub_token: 'pt_abc', status: 'Open' }),
    get_messages: () => ({
      messages: [MESSAGE('M1', 'hi', true), MESSAGE('M2', 'hello, how can we help?', false, '2026-01-01 10:00:05.000001')],
      status: 'Open',
      pubsub_token: 'pt_abc',
      csat_rating: null,
      identified: false,
    }),
    send_message: () => ({ message: MESSAGE('M3', 'sent', true, '2026-01-01 10:01:00.000001'), pubsub_token: 'pt_new', status: 'Open' }),
  }
  vi.stubGlobal('io', (url: string, options: Record<string, unknown>) => {
    const socket = new FakeSocket(url, options)
    sockets.push(socket)
    return socket
  })
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init: { body: string }) => {
      const method = String(url).split('.').pop() as string
      const args = JSON.parse(init.body || '{}')
      calls.push({ method, args })
      const handler = responses[method]
      return { ok: true, json: async () => ({ message: handler ? handler(args) : {} }) }
    }),
  )
  Object.defineProperty(document, 'hidden', { configurable: true, get: () => false })
  vi.spyOn(window.parent, 'postMessage').mockImplementation(() => undefined)
})

afterEach(() => {
  for (const [type, listener] of docListeners) document.removeEventListener(type, listener)
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('visitor widget page', () => {
  it('loads the thread once and joins the conversation room as a guest', async () => {
    install()
    await settle()

    expect(apiCalls('get_messages')).toHaveLength(1)
    expect(sockets).toHaveLength(1)
    expect(sockets[0].url).toMatch(/\/site\.example\.com$/)
    expect(sockets[0].options.extraHeaders).toEqual({ Authorization: 'nudg-widget' })

    sockets[0].connect()
    await settle()
    expect(sockets[0].emitted).toContainEqual(['task_subscribe', 'pt_abc'])
    expect(bubbles()).toEqual(['hi', 'hello, how can we help?'])
  })

  it('makes no requests while connected, however long the page stays open', async () => {
    install()
    await settle()
    sockets[0].connect()
    await settle()
    const before = calls.length

    await vi.advanceTimersByTimeAsync(10 * 60 * 1000)

    expect(calls).toHaveLength(before)
  })

  it('shows an agent reply pushed over the socket without asking the server', async () => {
    install()
    await settle()
    sockets[0].connect()
    await settle()
    const before = calls.length

    sockets[0].fire('nudg_widget', { type: 'message', message: MESSAGE('M9', 'one moment', false, '2026-01-01 10:02:00.000001') })

    expect(bubbles()).toEqual(['hi', 'hello, how can we help?', 'one moment'])
    expect(calls).toHaveLength(before)
  })

  it('ignores an event for a message it already shows', async () => {
    install()
    await settle()
    sockets[0].connect()
    await settle()

    sockets[0].fire('nudg_widget', { type: 'message', message: MESSAGE('M2', 'hello, how can we help?') })

    expect(bubbles()).toEqual(['hi', 'hello, how can we help?'])
  })

  it('asks for a rating when the conversation is resolved and hides it once rated', async () => {
    install()
    await settle()
    sockets[0].connect()
    await settle()
    const csat = document.getElementById('csatBox') as HTMLElement

    sockets[0].fire('nudg_widget', { type: 'status', status: 'Resolved', csat_rating: null })
    expect(csat.style.display).toBe('block')

    sockets[0].fire('nudg_widget', { type: 'status', status: 'Resolved', csat_rating: 5 })
    expect(csat.style.display).toBe('none')
  })

  it('catches up once after the connection drops and comes back, then joins the room again', async () => {
    install()
    await settle()
    sockets[0].connect()
    await settle()
    const reads = () => apiCalls('get_messages').length
    const initial = reads()

    sockets[0].drop()
    await vi.advanceTimersByTimeAsync(5 * 60 * 1000)
    expect(reads()).toBe(initial)

    sockets[0].emitted = []
    sockets[0].connect()
    await settle()

    expect(reads()).toBe(initial + 1)
    const catchUp = apiCalls('get_messages').at(-1)!
    expect(catchUp.args.after).toBe('2026-01-01 10:00:05.000001')
    expect(sockets[0].emitted).toContainEqual(['task_subscribe', 'pt_abc'])
  })

  it('syncs once when the tab comes back after a long time hidden, not after a brief switch', async () => {
    install()
    await settle()
    sockets[0].connect()
    await settle()
    const reads = () => apiCalls('get_messages').length
    const initial = reads()
    let hidden = false
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden })

    hidden = true
    document.dispatchEvent(new Event('visibilitychange'))
    await vi.advanceTimersByTimeAsync(5_000)
    hidden = false
    document.dispatchEvent(new Event('visibilitychange'))
    await settle()
    expect(reads()).toBe(initial)

    hidden = true
    document.dispatchEvent(new Event('visibilitychange'))
    await vi.advanceTimersByTimeAsync(60_000)
    hidden = false
    document.dispatchEvent(new Event('visibilitychange'))
    await settle()
    expect(reads()).toBe(initial + 1)
  })

  it('opens no socket until a conversation exists, then joins the new room after the first message', async () => {
    responses.create_or_resume_session = () => ({ session_token: 'sess', pubsub_token: null, status: null })
    let sentByVisitor = false
    responses.get_messages = () => ({
      messages: sentByVisitor ? [MESSAGE('M3', 'sent', true, '2026-01-01 10:01:00.000001')] : [],
      status: sentByVisitor ? 'Open' : null,
      pubsub_token: sentByVisitor ? 'pt_new' : null,
      identified: false,
    })
    const send = responses.send_message
    responses.send_message = (args) => {
      sentByVisitor = true
      return send(args)
    }
    install()
    await settle()
    expect(sockets).toHaveLength(0)

    const input = document.getElementById('msgInput') as HTMLInputElement
    input.value = 'hello'
    document.getElementById('composerForm')!.dispatchEvent(new Event('submit', { cancelable: true }))
    await settle()

    expect(sockets).toHaveLength(1)
    sockets[0].connect()
    await settle()
    expect(sockets[0].emitted).toContainEqual(['task_subscribe', 'pt_new'])
    expect(bubbles()).toContain('sent')
  })

  it('reports unread replies to the host page while the widget is closed', async () => {
    install()
    await settle()
    sockets[0].connect()
    await settle()
    const post = window.parent.postMessage as unknown as ReturnType<typeof vi.fn>
    post.mockClear()

    sockets[0].fire('nudg_widget', { type: 'message', message: MESSAGE('M9', 'one moment', false, '2026-01-01 10:02:00.000001') })

    const unread = post.mock.calls.map((c) => c[0] as { type: string; count?: number }).filter((m) => m.type === 'nudg:unread')
    expect(unread.at(-1)?.count).toBe(2)
  })
})
