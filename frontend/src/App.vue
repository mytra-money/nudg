<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { Button, FrappeUIProvider } from 'frappe-ui'
import { RouterView, useRoute } from 'vue-router'
import AppShell from '@/components/AppShell.vue'
import Auth from '@/pages/Auth.vue'
import UserProfileMenu from '@/components/UserProfileMenu.vue'
import logoUrl from '@/assets/logo.svg'
import { isManager } from '@/stores/session'
import { Dialogs } from '@/utils/dialogs'
import { useDesk } from '@/stores/desk'
import { refreshWorkspaceChannels, selectedChannels } from '@/stores/channels'

const desk = useDesk()
const route = useRoute()
const needsCompanySetup = computed(() => Boolean(window.needs_company_setup))
const settingUpChannel = computed(() => route.path === '/integrations' && route.query.setup === '1')
const onboarding = computed(() =>
  isManager.value && (settingUpChannel.value ||
    (route.path === '/get-started' && (route.query.choose === '1' || route.query.setup === '1'))),
)

onMounted(() => {
  if (needsCompanySetup.value) return
  selectedChannels.value = window.selected_channels ?? null
  void refreshWorkspaceChannels()
  void desk.load()
})
</script>

<template>
  <FrappeUIProvider>
    <Auth v-if="needsCompanySetup" />
    <div v-else-if="onboarding" class="flex h-dvh flex-col bg-surface-gray-1">
      <header class="flex h-12 shrink-0 items-center justify-between border-b border-outline-gray-2 bg-surface-base px-4 sm:px-6">
        <div class="flex items-center gap-2">
          <img :src="logoUrl" alt="" class="size-6" />
          <span class="font-semibold text-ink-gray-9">Nudg</span>
        </div>
        <UserProfileMenu />
      </header>
      <main class="flex min-h-0 flex-1 flex-col">
        <div v-if="settingUpChannel" class="border-b border-outline-gray-2 bg-surface-base px-4 py-2 sm:px-6">
          <Button route="/get-started?setup=1" variant="ghost" label="Back to channel setup" icon-left="lucide-arrow-left" />
        </div>
        <div class="min-h-0 flex-1"><RouterView /></div>
      </main>
    </div>
    <AppShell v-else />
    <Dialogs />
  </FrappeUIProvider>
</template>
