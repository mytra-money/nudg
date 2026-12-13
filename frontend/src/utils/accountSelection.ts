import type { Account } from '@/types'
import { sessionUser } from '@/utils/frappeSession'

const ACCOUNT_KEY = 'nudg.selected_account_v2'

function storageKey() {
  const user = sessionUser()
  return user ? `${ACCOUNT_KEY}:${user}` : ACCOUNT_KEY
}

/** The number this user last chose. 'all' or null until they pick a single number. */
export function readSavedAccount(): string | null {
  try {
    const value = localStorage.getItem(storageKey())
    if (!value) return null
    return value
  } catch {
    return null
  }
}

export function writeSavedAccount(name: string) {
  try {
    if (!name || name === 'all') {
      localStorage.setItem(storageKey(), 'all')
      return
    }
    localStorage.setItem(storageKey(), name)
  } catch {
    /* ignore quota / private mode */
  }
}

/**
 * Default to All Accounts ('') unless the user explicitly saved a valid single account.
 */
export function chooseAccount(accounts: Account[], saved: string | null): string {
  const names = new Set(accounts.map((row) => row.name))
  const remembered = saved && saved !== 'all' ? saved : null
  if (remembered && names.has(remembered)) return remembered
  return ''
}

/**
 * Pick a concrete WhatsApp account for write/creation flows or WhatsApp-only tools.
 * Prefers the selected account when concrete, else the assigned default, else first visible.
 */
export function defaultWriteAccount(accounts: Account[], selected?: string | null): string {
  const names = new Set(accounts.map((row) => row.name))
  if (selected && selected !== 'all' && names.has(selected)) return selected

  const assigned = accounts.filter((row) => row.assigned)
  const pool = assigned.length ? assigned : accounts
  if (!pool.length) return ''
  return (pool.find((row) => row.is_default) || pool[0])!.name
}

/**
 * Chatwoot-style account initialization for creation modals:
 * - If a concrete account is selected in the top bar, pre-fill it.
 * - If only one account exists, auto-select it.
 * - If "All Accounts" is active and 2+ accounts exist, return '' so the user must pick explicitly.
 */
export function initialCreateAccount(accounts: Account[], selected?: string | null): string {
  const names = new Set(accounts.map((row) => row.name))
  if (selected && selected !== 'all' && names.has(selected)) return selected
  if (accounts.length === 1) return accounts[0]!.name
  return ''
}

export function accountSelectOptions(accounts: Array<{ name: string; account_name?: string }>) {
  return accounts.map((row) => ({
    label: row.account_name || row.name,
    value: row.name,
  }))
}

/** Concrete account for API calls; undefined when none is selected. */
export function accountArg(account: string | null | undefined): string | undefined {
  if (!account || account === 'all') return undefined
  return account
}

/** Same label the top-bar number dropdown shows. */
export function labelForAccount(
  accounts: Array<{ name: string; account_name?: string }>,
  account: string | null | undefined,
): string {
  const name = accountArg(account)
  if (!name) return ''
  const match = accounts.find((row) => row.name === name)
  return match?.account_name || name
}
