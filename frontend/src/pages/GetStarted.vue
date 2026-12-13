<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Alert, Badge, Button, Checkbox, ItemListRow, call } from 'frappe-ui'
import DeskPage from '@/components/desk/DeskPage.vue'
import DeskCard from '@/components/desk/DeskCard.vue'
import { selectedChannels, workspaceChannels } from '@/stores/channels'
import { errorText } from '@/utils/errors'

const route = useRoute()
const router = useRouter()
const choosing = computed(() => route.query.choose === '1')
const guided = computed(() => route.query.setup === '1')
const options = [
  { id: 'whatsapp', label: 'WhatsApp Business', icon: 'lucide-message-circle', detail: 'Reply to customers on WhatsApp.', tab: 'whatsapp' },
  { id: 'web_widget', label: 'Website Live Chat', icon: 'lucide-globe', detail: 'Add a chat widget to your website.', tab: 'widget' },
] as const
const choice = ref(new Set(selectedChannels.value || []))
const saving = ref(false)
const error = ref('')
const steps = computed(() => options.filter((option) =>
  !selectedChannels.value?.length || selectedChannels.value.includes(option.id),
))
const connected = (id: (typeof options)[number]['id']) => workspaceChannels.value.some((channel) =>
  channel.channel_type === id && channel.status === 'Active',
)
const nextStep = computed(() => steps.value.find((option) => !connected(option.id)))

watch(choosing, (value) => {
  if (value) choice.value = new Set(selectedChannels.value || [])
})

function setChoice(id: (typeof options)[number]['id'], checked: boolean | 0 | 1 | undefined) {
  const next = new Set(choice.value)
  if (checked) next.add(id)
  else next.delete(id)
  choice.value = next
}

async function finish(skip = false) {
  if (saving.value) return
  const selected = skip ? [] : [...choice.value]
  saving.value = true
  error.value = ''
  try {
    if (window.csrf_token && window.companies?.length) {
      await call('nudg.channels.save_channel_preferences', { selected })
    }
    selectedChannels.value = selected
    await router.push(skip ? '/' : '/get-started?setup=1')
  } catch (caught) {
    error.value = errorText(caught, 'Could not save your channel choices.')
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <DeskPage variant="scroll">
    <div class="mx-auto max-w-xl space-y-4">
      <template v-if="choosing">
        <p class="text-sm text-ink-gray-6">Step 2 of 3</p>
        <h2 class="text-xl-semibold text-ink-gray-9">Choose channels</h2>
        <p class="text-sm text-ink-gray-6">Select the channels you want to set up.</p>
        <Alert v-if="error" theme="red" :title="error" />
        <div class="space-y-2">
          <Checkbox
            v-for="option in options" :key="option.id" :model-value="choice.has(option.id)"
            :label="option.label" :description="option.detail"
            class="w-full rounded-4 border border-outline-gray-2 p-3"
            @update:model-value="(value) => setChoice(option.id, value)"
          />
        </div>
        <div class="flex flex-wrap justify-end gap-2">
          <Button variant="ghost" label="Choose later" :disabled="saving" @click="finish(true)" />
          <Button variant="solid" theme="green" label="Continue to setup" :loading="saving" :disabled="!choice.size" @click="finish()" />
        </div>
      </template>
      <template v-else>
        <p v-if="guided" class="text-sm text-ink-gray-6">Step 3 of 3</p>
        <DeskCard :title="guided ? 'Set up your channels' : 'Getting started'" description="Connect the channels your customers use.">
          <div class="divide-y divide-outline-gray-1">
            <ItemListRow v-for="option in steps" :key="option.id" size="lg">
              <template #prefix><span :class="option.icon" class="size-4" aria-hidden="true" /></template>
              <span class="block text-sm font-medium">{{ option.label }}</span>
              <span class="mt-1 block text-xs text-ink-gray-6">{{ option.detail }}</span>
              <template #suffix>
                <Badge v-if="connected(option.id)" label="Added" theme="green" size="sm" />
                <Button
                  v-else
                  :route="`/integrations?tab=${option.tab}${guided ? '&setup=1' : ''}`"
                  :variant="guided && nextStep?.id === option.id ? 'solid' : 'subtle'"
                  :theme="guided && nextStep?.id === option.id ? 'green' : 'gray'"
                  size="sm"
                  :aria-label="`Set up ${option.label}`"
                >Set up</Button>
              </template>
            </ItemListRow>
          </div>
        </DeskCard>
        <div class="flex flex-wrap items-center justify-between gap-2">
          <Button route="/get-started?choose=1" variant="ghost" label="Change channel choices" />
          <Button v-if="guided && nextStep" route="/" variant="ghost" label="Finish setup later" />
          <Button v-else-if="guided" route="/" variant="solid" theme="green" label="Go to workspace" />
        </div>
      </template>
    </div>
  </DeskPage>
</template>
