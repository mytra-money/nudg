<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Alert, Button, Combobox, FormControl, call } from 'frappe-ui'
import logoUrl from '@/assets/logo.svg'
import { errorText } from '@/utils/errors'

const busy = ref(false)
const error = ref('')

const countries = ref<string[]>([])
const currencies = ref<string[]>([])

const form = ref({
  company_name: '',
  country: 'India' as string | number | null,
  currency: 'INR',
  industry: '',
})

const countryOptions = computed(() =>
  (countries.value.length ? countries.value : ['India', 'United States', 'United Kingdom', 'United Arab Emirates', 'Singapore']).map(
    (name) => ({ label: name, value: name }),
  ),
)

const currencyOptions = computed(() =>
  (currencies.value.length ? currencies.value : ['INR', 'USD', 'EUR', 'GBP', 'AED', 'SGD']).map((name) => ({
    label: name,
    value: name,
  })),
)

onMounted(async () => {
  try {
    const res = (await call('nudg.api.get_company_setup_options')) as {
      countries?: string[]
      currencies?: string[]
    }
    if (Array.isArray(res?.countries) && res.countries.length) countries.value = res.countries
    if (Array.isArray(res?.currencies) && res.currencies.length) currencies.value = res.currencies
  } catch {
    /* fallback lists remain usable */
  }
})

async function submitCompany() {
  if (busy.value) return
  error.value = ''
  if (!form.value.company_name.trim()) {
    error.value = 'Organization name is required.'
    return
  }

  busy.value = true
  try {
    await call('nudg.api.create_company', {
      company_name: form.value.company_name.trim(),
      country: String(form.value.country || ''),
      currency: form.value.currency,
      industry: form.value.industry.trim(),
    })
    window.location.href = '/nudg/get-started?choose=1'
  } catch (caught) {
    error.value = errorText(caught, 'Could not complete organization setup.')
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="flex h-dvh flex-col bg-surface-gray-1">
    <header class="flex h-12 shrink-0 items-center gap-2 border-b border-outline-gray-2 bg-surface-base px-4 sm:px-6">
      <img :src="logoUrl" alt="" class="size-6" />
      <span class="font-semibold text-ink-gray-9">Nudg</span>
    </header>
    <main class="min-h-0 flex-1 overflow-y-auto px-4 py-8 sm:py-14">
      <div class="mx-auto max-w-lg space-y-5">
        <div class="space-y-2">
          <p class="text-sm text-ink-gray-6">Step 1 of 3</p>
          <h1 class="text-2xl font-semibold text-ink-gray-9">Set up your company</h1>
          <p class="text-sm text-ink-gray-6">Create the workspace for your team.</p>
        </div>
        <Alert v-if="error" theme="red" :title="error" />
        <form class="space-y-4 rounded-4 border border-outline-gray-2 bg-surface-base p-4" @submit.prevent="submitCompany">
          <FormControl v-model="form.company_name" label="Company name" placeholder="Sundarban Spices" required />
          <Combobox v-model="form.country" label="Country" placeholder="Search countries" :options="countryOptions" />
          <details class="border-t border-outline-gray-2 pt-3">
            <summary class="cursor-pointer text-sm font-medium text-ink-gray-8">Company details</summary>
            <div class="mt-3 grid gap-3 sm:grid-cols-2">
              <FormControl v-model="form.currency" type="combobox" label="Currency" placeholder="Search currencies" :options="currencyOptions" />
              <FormControl v-model="form.industry" label="Industry" />
            </div>
          </details>
          <div class="flex justify-end">
            <Button type="submit" variant="solid" theme="green" class="w-full sm:w-auto" label="Create company" :loading="busy" />
          </div>
        </form>
      </div>
    </main>
  </div>
</template>
