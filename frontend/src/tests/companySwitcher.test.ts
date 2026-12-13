import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

/**
 * The store reads window.companies when it loads, so each test sets up the page first and
 * imports a fresh copy.
 */
async function load(companies: string[], saved?: string) {
  vi.resetModules()
  localStorage.clear()
  window.companies = companies
  window.user = 'Administrator'
  if (saved !== undefined) localStorage.setItem('nudg.company.Administrator', saved)
  return import('@/stores/company')
}

let fetchSpy: ReturnType<typeof vi.fn>
let realFetch: typeof window.fetch

beforeEach(() => {
  fetchSpy = vi.fn(async () => new Response('{}'))
  realFetch = window.fetch
  window.fetch = fetchSpy as unknown as typeof window.fetch
})

afterEach(() => {
  window.fetch = realFetch
  delete window.companies
  delete window.user
})

function sentHeader(): string | null {
  const init = fetchSpy.mock.calls.at(-1)?.[1] as RequestInit | undefined
  return new Headers(init?.headers).get('X-Nudg-Company')
}

describe('company choice', () => {
  it('shows no switcher and sends nothing for a person with one company', async () => {
    const store = await load(['Acme'])
    expect(store.hasCompanyChoice.value).toBe(false)
    expect(store.requestCompany()).toBe('')
    store.installCompanyHeader()
    await window.fetch('/api/method/nudg.channels.get_workspace_channels')
    expect(sentHeader()).toBeNull()
  })

  it('starts on All companies when there are several and nothing was saved', async () => {
    const store = await load(['Acme', 'Globex'])
    expect(store.hasCompanyChoice.value).toBe(true)
    expect(store.activeCompany.value).toBe('')
    expect(store.requestCompany()).toBe('')
  })

  it('remembers the company chosen before a refresh', async () => {
    const store = await load(['Acme', 'Globex'], 'Globex')
    expect(store.activeCompany.value).toBe('Globex')
    expect(store.requestCompany()).toBe('Globex')
  })

  it('drops a remembered company the person can no longer open', async () => {
    const store = await load(['Acme', 'Globex'], 'Initech')
    expect(store.activeCompany.value).toBe('')
  })

  it('ignores an attempt to choose a company that is not theirs', async () => {
    const store = await load(['Acme', 'Globex'])
    store.setActiveCompany('Initech')
    expect(store.activeCompany.value).toBe('')
  })

  it('saves the choice for next time', async () => {
    const store = await load(['Acme', 'Globex'])
    store.setActiveCompany('Acme')
    expect(localStorage.getItem('nudg.company.Administrator')).toBe('Acme')
  })
})

describe('request header', () => {
  it('adds the chosen company to calls to this site’s API', async () => {
    const store = await load(['Acme', 'Globex'], 'Acme')
    store.installCompanyHeader()
    await window.fetch('/api/method/nudg.api.get_inbox', { method: 'POST', headers: { 'X-Test': '1' } })
    expect(sentHeader()).toBe('Acme')
    const init = fetchSpy.mock.calls.at(-1)?.[1] as RequestInit
    expect(new Headers(init.headers).get('X-Test')).toBe('1')
    expect(init.method).toBe('POST')
  })

  it('sends nothing while All companies is chosen', async () => {
    const store = await load(['Acme', 'Globex'])
    store.installCompanyHeader()
    await window.fetch('/api/method/nudg.api.get_inbox')
    expect(sentHeader()).toBeNull()
  })

  it('never sends the choice to another site or to non-API paths', async () => {
    const store = await load(['Acme', 'Globex'], 'Acme')
    store.installCompanyHeader()
    await window.fetch('https://other.example.com/api/method/ping')
    expect(sentHeader()).toBeNull()
    await window.fetch('/assets/nudg/logo.svg')
    expect(sentHeader()).toBeNull()
  })

  it('follows a choice made after the header was installed', async () => {
    const store = await load(['Acme', 'Globex'])
    store.installCompanyHeader()
    store.setActiveCompany('Globex')
    await window.fetch('/api/method/nudg.api.get_inbox')
    expect(sentHeader()).toBe('Globex')
  })
})
