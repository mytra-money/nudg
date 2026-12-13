import { describe, expect, it } from 'vitest'
import { chooseAccount, defaultWriteAccount, initialCreateAccount, labelForAccount } from '@/utils/accountSelection'
import type { Account } from '@/types'

const sales = (extra: Partial<Account> = {}): Account => ({
  name: 'WhatsApp 0564',
  account_name: 'WhatsApp 0564',
  status: 'Active',
  ...extra,
})

const other = (extra: Partial<Account> = {}): Account => ({
  name: 'WhatsApp 1000',
  account_name: 'WhatsApp 1000',
  status: 'Active',
  ...extra,
})

describe('number dropdown', () => {
  it('keeps the number chosen before a refresh', () => {
    expect(chooseAccount([sales(), other()], 'WhatsApp 0564')).toBe('WhatsApp 0564')
  })

  it('defaults to all ("") when "all" or nothing was saved', () => {
    expect(chooseAccount([sales({ assigned: true })], 'all')).toBe('')
    expect(chooseAccount([sales({ assigned: true, is_default: true }), other()], null)).toBe('')
  })

  it('returns an empty string when there are no numbers', () => {
    expect(chooseAccount([], null)).toBe('')
  })

  it('drops a saved number this user can no longer open and falls back to all ("")', () => {
    expect(chooseAccount([other({ assigned: true })], 'WhatsApp 0564')).toBe('')
  })

  it('picks defaultWriteAccount for creation/write flows', () => {
    expect(defaultWriteAccount([sales({ assigned: true, is_default: true }), other()], null)).toBe('WhatsApp 0564')
    expect(defaultWriteAccount([sales({ assigned: true }), other({ assigned: true, is_default: true })], null)).toBe('WhatsApp 1000')
    expect(defaultWriteAccount([other(), sales({ is_default: true })], null)).toBe('WhatsApp 0564')
    expect(defaultWriteAccount([other(), sales()], null)).toBe('WhatsApp 1000')
    expect(defaultWriteAccount([sales(), other()], 'WhatsApp 1000')).toBe('WhatsApp 1000')
  })

  it('requires explicit selection in create modals when All Accounts is active with multiple numbers', () => {
    expect(initialCreateAccount([sales({ is_default: true }), other()], null)).toBe('')
    expect(initialCreateAccount([sales({ is_default: true }), other()], 'all')).toBe('')
    expect(initialCreateAccount([sales(), other()], 'WhatsApp 1000')).toBe('WhatsApp 1000')
    expect(initialCreateAccount([sales()], null)).toBe('WhatsApp 0564')
    expect(initialCreateAccount([], null)).toBe('')
  })

  it('labels the top-bar number by its account name', () => {
    expect(labelForAccount([sales({ account_name: 'Mytra Care' })], 'WhatsApp 0564')).toBe('Mytra Care')
    expect(labelForAccount([sales()], 'all')).toBe('')
  })
})
