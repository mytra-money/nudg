<script setup lang="ts">
import { PageHeader } from 'frappe-ui'
import { RouterLink } from 'vue-router'

defineProps<{
  title: string
  parent?: { label: string; to: string } | null
  scopeLabel?: string | null
}>()
</script>

<template>
  <PageHeader>
    <div v-if="$slots.leading" class="mr-2 shrink-0">
      <slot name="leading" />
    </div>

    <div class="min-w-0 flex-1 py-1">
      <nav v-if="parent" aria-label="Parent page" class="text-xs text-ink-gray-6">
        <RouterLink
          :to="parent.to"
          class="rounded hover:text-ink-gray-9 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-outline-green-3"
        >
          {{ parent.label }}
        </RouterLink>
      </nav>
      <h1 class="truncate text-base font-semibold text-ink-gray-9">{{ title }}</h1>
    </div>

    <span
      v-if="scopeLabel"
      class="ml-2 max-w-[35%] truncate rounded-2 bg-surface-gray-2 px-2 py-1 text-xs font-medium text-ink-gray-7"
      :title="scopeLabel"
    >
      {{ scopeLabel }}
    </span>

    <div v-if="$slots.default" class="ml-1 shrink-0">
      <slot />
    </div>
  </PageHeader>
</template>
