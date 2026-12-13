<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Badge, Button, ItemListRow, Select, TabButtons } from 'frappe-ui'
import AccountsView from '@/components/AccountsView.vue'
import WebWidgetPanel from '@/components/WebWidgetPanel.vue'
import StandaloneExternalSites from '@/components/StandaloneExternalSites.vue'
import DeskCard from '@/components/desk/DeskCard.vue'
import ExternalSites from '@/pages/ExternalSites.vue'
import { capabilities, workspaceChannels } from '@/stores/channels'

const route = useRoute()
const router = useRouter()
const tabs = computed(() => [
  { label: 'Connected channels', value: 'channels' },
  ...(capabilities.value.whatsapp || route.query.tab === 'whatsapp'
    ? [{ label: capabilities.value.whatsapp ? 'WhatsApp numbers' : 'Set up WhatsApp', value: 'whatsapp' }] : []),
  ...(capabilities.value.web_widget || route.query.tab === 'widget'
    ? [{ label: capabilities.value.web_widget ? 'Website Live Chat' : 'Set up website chat', value: 'widget' }] : []),
  { label: 'Add-ons', value: 'addons' },
])
const active = computed(() => route.query.tab === 'legacy' && capabilities.value.whatsapp
  ? 'legacy' : tabs.value.find((tab) => tab.value === route.query.tab)?.value || 'channels',
)

function selectTab(value: unknown) {
  if (!tabs.value.some((tab) => tab.value === value)) return
  void router.replace({ path: '/integrations', query: { tab: String(value) } })
}
</script>

<template>
  <div class="flex h-full min-h-0 flex-col bg-surface-base">
    <header v-if="route.query.setup !== '1'" class="shrink-0 overflow-x-auto border-b border-outline-gray-2 px-4 py-2">
      <Select class="md:hidden" :model-value="active === 'legacy' ? 'addons' : active" :options="tabs" aria-label="Channel settings" @update:model-value="selectTab" />
      <TabButtons class="hidden md:flex" :model-value="active === 'legacy' ? 'addons' : active" :options="tabs" aria-label="Channel settings" @update:model-value="selectTab" />
    </header>
    <div class="min-h-0 flex-1 overflow-y-auto">
      <AccountsView v-if="active === 'whatsapp'" />
      <WebWidgetPanel v-else-if="active === 'widget'" />
      <ExternalSites v-else-if="active === 'legacy'" />
      <div v-else class="mx-auto max-w-4xl space-y-4 p-4 sm:p-6">
        <template v-if="active === 'addons'">
          <StandaloneExternalSites
            :focus-channel="typeof route.query.channel === 'string' ? route.query.channel : undefined"
            :focus-type="typeof route.query.type === 'string' ? route.query.type : undefined"
          />
          <Button v-if="capabilities.whatsapp" route="/integrations?tab=legacy" variant="ghost" label="Existing WhatsApp site connections" />
        </template>
        <DeskCard v-else title="Connected channels" description="Manage all customer channels from one place.">
          <template #actions><Button route="/get-started" variant="solid" theme="green" label="Add channel" /></template>
          <p v-if="!workspaceChannels.length" class="text-sm text-ink-gray-6">Connect WhatsApp or add Website Live Chat to get started.</p>
          <div class="divide-y divide-outline-gray-1">
            <ItemListRow v-for="channel in workspaceChannels" :key="`${channel.channel_type}:${channel.id}`" size="lg" class="flex-wrap">
              <template #prefix><span :class="channel.icon" class="size-4" aria-hidden="true" /></template>
              <span class="block text-sm font-medium">{{ channel.label }}</span>
              <span class="block text-xs text-ink-gray-6">{{ channel.channel_type === 'whatsapp' ? 'WhatsApp Business' : 'Website Live Chat' }}</span>
              <template #suffix>
                <div class="flex flex-wrap items-center gap-2">
                  <Badge :label="channel.channel_type === 'web_widget' ? 'Widget created' : channel.status" size="sm" />
                  <Button
                    :route="{ path: '/integrations', query: { tab: 'addons', channel: channel.id, type: channel.channel_type } }"
                    label="Add-ons" size="sm" variant="subtle"
                  />
                </div>
              </template>
            </ItemListRow>
          </div>
        </DeskCard>
      </div>
    </div>
  </div>
</template>
