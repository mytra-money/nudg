<script setup lang="ts">
import { computed } from 'vue'
import { RouterLink } from 'vue-router'
import { Avatar, Button, ItemListRow } from 'frappe-ui'
import { capabilities } from '@/stores/channels'
import { useSessionStore } from '@/stores/session'
import { sessionFullName, sessionUserImage } from '@/utils/frappeSession'

const session = useSessionStore()
const name = computed(() => sessionFullName() || session.user || 'Local preview')
const photo = computed(() => sessionUserImage() || undefined)

const settings = computed(() => [
  ...(capabilities.value.whatsapp ? [{ label: 'Quick Replies', icon: 'lucide-zap', route: { path: '/settings' } }] : []),
  ...(session.isManager && capabilities.value.whatsapp ? [
    { label: 'Team & Agents', icon: 'lucide-users', route: { path: '/settings', query: { tab: 'team' } } },
    { label: 'WhatsApp Accounts', icon: 'lucide-smartphone', route: { path: '/settings', query: { tab: 'profile' } } },
    { label: 'Routing & Assignment', icon: 'lucide-route', route: { path: '/settings', query: { tab: 'routing' } } },
    { label: 'Automation', icon: 'lucide-bot', route: { path: '/automation' } },

  ] : []),
  ...(session.isManager ? [{ label: 'Channels', icon: 'lucide-plug', route: { path: '/integrations' } }] : []),
])
</script>

<template>
  <div class="h-full overflow-y-auto bg-surface-gray-1">
    <div class="mx-auto max-w-xl px-4 pb-10 pt-8">
      <h1 class="sr-only md:hidden">Profile</h1>

      <div class="flex flex-col items-center gap-2 text-center">
        <Avatar :label="name" :image="photo" size="3xl" class="size-30 shadow-sm" aria-hidden="true" />
        <Button v-if="session.isLive" variant="ghost" size="lg" label="View profile" href="/me" target="_self" />
      </div>

      <section v-if="settings.length" class="mt-8" aria-labelledby="profile-workspace-settings">
        <h2 id="profile-workspace-settings" class="mb-2 px-4 text-lg-medium text-ink-gray-5">Settings</h2>
        <nav aria-labelledby="profile-workspace-settings" class="divide-y divide-outline-gray-1 overflow-hidden rounded-7 bg-surface-base">
          <ItemListRow
            v-for="item in settings"
            :key="item.label"
            :as="RouterLink"
            :to="item.route"
            size="lg"
            class="min-h-14 !rounded-none !px-4 hover:bg-surface-gray-2 focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-outline-gray-5"
          >
            <template #prefix>
              <span :class="item.icon" class="mx-1 size-5 text-ink-gray-8" aria-hidden="true" />
            </template>
            <span class="text-ink-gray-9">{{ item.label }}</span>
            <template #suffix>
              <span class="lucide-chevron-right size-4 text-ink-gray-5" aria-hidden="true" />
            </template>
          </ItemListRow>
        </nav>
      </section>

      <Button v-if="session.isLive" class="mt-6 w-full" variant="ghost" size="lg" label="Log out" href="/logout" target="_self" />
    </div>
  </div>
</template>
