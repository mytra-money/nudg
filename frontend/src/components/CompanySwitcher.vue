<script setup lang="ts">
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { Select } from 'frappe-ui'
import { activeCompany, companies, hasCompanyChoice, setActiveCompany } from '@/stores/company'

const props = defineProps<{ inline?: boolean }>()
const router = useRouter()

const ALL = 'all'

const options = computed(() => [
  { label: 'All companies', value: ALL, description: 'Everything you can open' },
  ...companies.value.map((name) => ({ label: name, value: name })),
])

function onUpdate(value: string | number | null | undefined) {
  const next = value == null || value === ALL ? '' : String(value)
  if (next === activeCompany.value) return
  setActiveCompany(next)
  // Lists, counts and the open conversation all belong to the old company: start clean.
  window.location.assign(router.resolve('/').href)
}
</script>

<template>
  <div v-if="hasCompanyChoice" :class="props.inline ? 'min-w-0' : 'px-2 pb-2'" data-testid="company-switcher">
    <Select
      :model-value="activeCompany || ALL"
      :options="options"
      aria-label="Company"
      placeholder="All companies"
      @update:model-value="onUpdate"
    />
  </div>
</template>
