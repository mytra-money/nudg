<script setup lang="ts">
export interface StepperStep {
  title: string
  description?: string
}

const props = defineProps<{
  steps: StepperStep[]
  currentStep: number
}>()

function stateFor(index: number): 'done' | 'active' | 'pending' {
  if (index + 1 < props.currentStep) return 'done'
  if (index + 1 === props.currentStep) return 'active'
  return 'pending'
}
</script>

<template>
  <nav aria-label="Setup progress" class="w-full">
    <ol class="flex items-center justify-center gap-2 sm:gap-4">
      <li
        v-for="(step, index) in steps"
        :key="step.title"
        class="flex items-center gap-2 sm:gap-3"
      >
        <div class="flex items-center gap-2">
          <span
            class="flex h-6 w-6 shrink-0 items-center justify-center rounded-full border text-xs font-medium transition"
            :class="{
              'border-outline-green-7 bg-surface-green-7 text-white': stateFor(index) === 'done',
              'border-ink-gray-9 bg-ink-gray-9 text-white': stateFor(index) === 'active',
              'border-outline-gray-3 bg-surface-white text-ink-gray-5': stateFor(index) === 'pending',
            }"
          >
            <span v-if="stateFor(index) === 'done'" class="lucide-check size-3.5" aria-hidden="true" />
            <span v-else>{{ index + 1 }}</span>
          </span>
          <div class="hidden text-left sm:block">
            <p
              class="text-xs font-medium leading-tight"
              :class="stateFor(index) === 'pending' ? 'text-ink-gray-5' : 'text-ink-gray-9'"
            >
              {{ step.title }}
            </p>
            <p v-if="step.description" class="text-[11px] text-ink-gray-5">
              {{ step.description }}
            </p>
          </div>
          <span
            class="text-xs font-medium sm:hidden"
            :class="stateFor(index) === 'pending' ? 'text-ink-gray-5' : 'text-ink-gray-9'"
          >
            {{ step.title }}
          </span>
        </div>

        <div
          v-if="index < steps.length - 1"
          class="h-px w-6 sm:w-12"
          :class="stateFor(index) === 'done' ? 'bg-surface-green-7' : 'bg-outline-gray-2'"
          aria-hidden="true"
        />
      </li>
    </ol>
  </nav>
</template>
