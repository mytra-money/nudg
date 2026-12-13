import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { call } from 'frappe-ui'
import CatalogsView from '@/pages/Catalogs.vue'

vi.mock('frappe-ui', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>()
  return {
    ...actual,
    call: vi.fn(),
  }
})

describe('CatalogsView', () => {
  beforeEach(() => {
    window.csrf_token = undefined
    vi.mocked(call).mockReset()
  })

  it('renders Commerce Catalogs header, collections, and products', async () => {
    const wrapper = mount(CatalogsView, {
      global: {
        stubs: {
          RouterLink: {
            template: '<a><slot /></a>',
          },
        },
      },
    })
    await flushPromises()

    // Page title lives in AppShell; the view owns badges + catalog content.
    expect(wrapper.text()).toContain('Sundarban Signature Spices')
    // Demo mode defaults to All Accounts, so catalogs from all demo numbers are visible.
    expect(wrapper.text()).toContain('Festive Hampers & Spice Trunks')
    expect(wrapper.text()).toContain('Royal Green Cardamom')
    expect(wrapper.text()).toContain('Tellicherry Black Pepper')
    expect(wrapper.text()).toContain('Connected to WhatsApp')
    expect(wrapper.text()).toContain('Pull from Meta')
    expect(wrapper.text()).not.toContain("Couldn't sync catalog")
    expect(wrapper.text()).not.toContain('sync is not enabled')
  })

  it('filters product items by search query', async () => {
    const wrapper = mount(CatalogsView, {
      global: {
        stubs: {
          RouterLink: {
            template: '<a><slot /></a>',
          },
        },
      },
    })
    await flushPromises()

    const itemSearch = wrapper.find('input[placeholder="Search products or SKU..."]')
    expect(itemSearch.exists()).toBe(true)

    await itemSearch.setValue('Saffron')
    expect(wrapper.text()).toContain('Organic Kashmiri Mongra Saffron')
    expect(wrapper.text()).not.toContain('Tellicherry Black Pepper')
  })

  it('opens Single-Product Message modal when Send to Customer is clicked', async () => {
    const wrapper = mount(CatalogsView, {
      global: {
        stubs: {
          RouterLink: {
            template: '<a><slot /></a>',
          },
        },
      },
    })
    await flushPromises()

    const sendBtn = wrapper.findAll('button').find((btn) => btn.text().includes('Send to Customer'))
    expect(sendBtn).toBeDefined()

    await sendBtn!.trigger('click')
    await flushPromises()
    const content = document.body.textContent || wrapper.text()
    expect(content).toContain('Send Single-Product Message (SPM)')
    expect(content).toContain('Customer Chat Preview')
    expect(content).toContain('View Product')
  })
})
