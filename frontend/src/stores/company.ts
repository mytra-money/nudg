import { computed, ref } from 'vue'
import { sessionUser } from '@/utils/frappeSession'

/**
 * Which company the person is working in.
 *
 * Everyone sees the companies they belong to. Choosing one narrows every list in the app to it,
 * and "All companies" (the empty string) shows everything they may open. The server enforces it:
 * the choice rides on each request as a header and can only narrow what the user already sees.
 */

export const COMPANY_HEADER = 'X-Nudg-Company'
export const ALL_COMPANIES = ''

export const companies = ref<string[]>(
  typeof window !== 'undefined' && Array.isArray(window.companies) ? [...window.companies] : [],
)

function storageKey(): string {
  return `nudg.company.${sessionUser() || 'user'}`
}

function readSaved(): string {
  try {
    return localStorage.getItem(storageKey()) || ALL_COMPANIES
  } catch {
    return ALL_COMPANIES
  }
}

function initialCompany(): string {
  const saved = readSaved()
  if (saved && companies.value.includes(saved)) return saved
  return companies.value.length === 1 ? companies.value[0] : ALL_COMPANIES
}

export const activeCompany = ref<string>(initialCompany())

/** More than one company: show the switcher. One company needs no choice. */
export const hasCompanyChoice = computed(() => companies.value.length > 1)

/** The company to send with requests. A person with one company sends nothing. */
export function requestCompany(): string {
  if (!hasCompanyChoice.value) return ALL_COMPANIES
  return companies.value.includes(activeCompany.value) ? activeCompany.value : ALL_COMPANIES
}

export function setActiveCompany(name: string): void {
  activeCompany.value = name && companies.value.includes(name) ? name : ALL_COMPANIES
  try {
    localStorage.setItem(storageKey(), activeCompany.value)
  } catch {
    /* private mode: the choice lasts until the page closes */
  }
}

let installed = false

/** Add the chosen company to every call the app makes to this site's API. */
export function installCompanyHeader(): void {
  if (installed || typeof window === 'undefined') return
  installed = true
  const original = window.fetch.bind(window)
  window.fetch = (input: RequestInfo | URL, init?: RequestInit) => {
    const company = requestCompany()
    if (!company) return original(input, init)
    const href = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
    let url: URL
    try {
      url = new URL(href, window.location.href)
    } catch {
      return original(input, init)
    }
    if (url.origin !== window.location.origin || !url.pathname.startsWith('/api/')) {
      return original(input, init)
    }
    const headers = new Headers(init?.headers ?? (input instanceof Request ? input.headers : undefined))
    headers.set(COMPANY_HEADER, company)
    return original(input, { ...init, headers })
  }
}
