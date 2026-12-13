<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { RouterLink, RouterView, useRoute, useRouter } from 'vue-router'
import { useMediaQuery } from '@vueuse/core'
import {
  Alert,
  Badge,
  BottomSheet,
  Button,
  call,
  DesktopShell,
  KeyboardShortcutsDialog,
  ItemListRow,
  MobileNav,
  MobileNavItem,
  MobileShell,
  Sidebar,
  SidebarHeader,
  SidebarItem,
  SidebarRail,
  SidebarRailItem,
  SidebarSection,
  useKeyboardShortcut,
} from 'frappe-ui'
import {
  CommandPalette,
  CommandPaletteEmpty,
  CommandPaletteGroup,
  CommandPaletteInput,
  CommandPaletteItem,
  CommandPaletteList,
} from 'frappe-ui/experimental'
import WorkspaceHeader from '@/components/WorkspaceHeader.vue'
import UserProfileMenu from '@/components/UserProfileMenu.vue'
import CompanySwitcher from '@/components/CompanySwitcher.vue'
import { activeCompany, companies, hasCompanyChoice } from '@/stores/company'
import DeskGate from '@/components/DeskGate.vue'
import { isManager, useDesk } from '@/stores/desk'
import { navGroups, shellNav } from '@/router'
import { canOpenContacts } from '@/utils/directoryAccess'
import logoUrl from '@/assets/logo.svg'

const desk = useDesk()
const route = useRoute()
const router = useRouter()
const isDesktop = useMediaQuery('(min-width: 768px)')
if (typeof document !== 'undefined') {
  document.documentElement.removeAttribute('data-theme')
}
if (typeof localStorage !== 'undefined') {
  localStorage.removeItem('theme')
}

const sessionLive = Boolean(window.csrf_token)

import {
  capabilities,
  refreshWorkspaceChannels,
  workspaceChannels,
} from '@/stores/channels'

const visibleNav = computed(() => shellNav.filter((link) =>
  (!link.managerOnly || isManager.value) &&
  (!link.whatsappOnly || capabilities.value.whatsapp) &&
  (!link.channelTool || capabilities.value[link.channelTool]) &&
  (!link.requiresDirectory || canOpenContacts()),
))
const groups = computed(() => navGroups.map((label) => ({
  label,
  links: visibleNav.value.filter((link) => link.group === label),
})).filter((group) => group.links.length))

const unreadConversationsCount = computed(() => {
  const rows = desk.inbox.value?.conversations || []
  return rows.reduce((sum, row) => {
    return Number(row.unread_count || 0) > 0 ? sum + 1 : sum
  }, 0)
})

const accounts = ref<Array<{ name: string; account_name: string }>>([])
const whatsappLocked = computed(() => route.meta.channelTool
  ? !capabilities.value[route.meta.channelTool]
  : Boolean(route.meta.whatsappOnly && !capabilities.value.whatsapp),
)
const companyName = computed(() => {
  if (hasCompanyChoice.value) return activeCompany.value || 'All companies'
  return companies.value[0] || 'Workspace'
})
const headerScopeLabel = computed(() => {
  if (route.path === '/conversations') {
    const type = route.query.channel
    if (type !== 'whatsapp' && type !== 'web_widget') return ''
    return workspaceChannels.value.find((channel) => channel.channel_type === type && channel.id === route.query.id)?.label
      || (type === 'whatsapp' ? 'WhatsApp' : 'Website chat')
  }
  if (
    !route.meta.whatsappOnly && !route.meta.channelTool &&
    !['/conversations', '/contacts', '/analytics', '/logs', '/external-sites', '/settings'].includes(route.path)
  ) return ''

  const selected = desk.account.value
  if (!selected || selected === 'all') return ''
  const fromInbox = desk.inbox.value?.accounts?.find((row) => row.name === selected)
  if (fromInbox) return fromInbox.account_name || fromInbox.name
  const fromList = accounts.value.find((row) => row.name === selected)
  return fromList?.account_name || fromList?.name || ''
})

const SIDEBAR_KEY = 'nudg.sidebar_collapsed_v2'
const sidebarCollapsed = ref(
  typeof localStorage !== 'undefined' ? localStorage.getItem(SIDEBAR_KEY) === '1' : false,
)
watch(sidebarCollapsed, (value) => {
  try {
    localStorage.setItem(SIDEBAR_KEY, value ? '1' : '0')
  } catch {
    /* ignore quota / private mode */
  }
})

async function loadAccounts() {
  if (!sessionLive) return
  try {
    const list = await call<Array<{ name: string; account_name: string }>>(
      'nudg.desk_api.list_user_accounts',
    )
    if (Array.isArray(list)) {
      accounts.value = list
    }
  } catch {
    /* fallback quietly if not logged in or endpoint unavailable */
  }
}

const title = computed(() => route.meta.title || 'Nudg')
const breadcrumb = computed(() => route.meta.parent)

function isActive(path: string) {
  if (path === '/') return route.path === '/'
  return route.path === path || route.path.startsWith(`${path}/`)
}

const shortcutsOpen = ref(false)
const searchOpen = ref(false)
const moreOpen = ref(false)
const keyboardOpen = ref(false)

const searchChats = computed(() => (desk.inbox.value?.conversations || [])
  .filter((row) => !sessionLive || workspaceChannels.value.some((channel) =>
    channel.channel_type === 'whatsapp' && channel.id === row.profile.whatsapp_account,
  ))
  .slice(0, 20),
)

async function selectSearch(value: unknown) {
  if (typeof value !== 'string') return
  if (value.startsWith('page:')) {
    await router.push(value.slice('page:'.length))
    return
  }
  const row = searchChats.value.find(({ profile }) => `profile:${profile.name}` === value)
  if (!row?.profile.whatsapp_account) return
  const account = row.profile.whatsapp_account
  await router.push({ path: '/conversations', query: { channel: 'whatsapp', id: account } })
  if (desk.account.value !== account) await desk.setAccount(account)
  if (desk.account.value === account) await desk.openProfile(row.profile.name)
}

useKeyboardShortcut({
  combo: 'Mod+K',
  description: 'Search Nudg',
  group: 'General',
  enabled: isDesktop,
  handler: () => { searchOpen.value = !searchOpen.value },
})

useKeyboardShortcut({
  combo: 'Mod+B',
  description: 'Toggle navigation sidebar',
  group: 'Navigation',
  enabled: isDesktop,
  handler: () => { sidebarCollapsed.value = !sidebarCollapsed.value },
})

function syncKeyboard() {
  const viewport = window.visualViewport
  keyboardOpen.value = Boolean(viewport && window.innerHeight - viewport.height > 120)
}

const mobilePrimaryTo = ['/', '/conversations']
const mobileShort: Record<string, string> = {
  '/': 'Home',
  '/conversations': 'Inbox',
}
const mobilePrimary = computed(() =>
  mobilePrimaryTo
    .map((to) => visibleNav.value.find((link) => link.to === to))
    .filter((link): link is (typeof visibleNav.value)[number] => Boolean(link)),
)
const mobileMore = computed(() =>
  visibleNav.value.filter((link) => !mobilePrimaryTo.includes(link.to) && link.to !== '/profile'),
)

watch(
  () => route.path,
  () => {
    moreOpen.value = false
  },
)

function onChannelsUpdated() {
  void loadAccounts()
  void refreshWorkspaceChannels()
}

onMounted(() => {
  void loadAccounts()
  void refreshWorkspaceChannels()
  syncKeyboard()
  window.visualViewport?.addEventListener('resize', syncKeyboard)
  window.addEventListener('nudg:channels-updated', onChannelsUpdated)
})

onUnmounted(() => {
  window.visualViewport?.removeEventListener('resize', syncKeyboard)
  window.removeEventListener('nudg:channels-updated', onChannelsUpdated)
})
</script>

<template>
  <div
    class="nudg-shell h-dvh w-screen max-w-full overflow-hidden bg-surface-base text-ink-gray-9"
    :class="keyboardOpen ? 'keyboard-open' : ''"
  >
    <!-- Desktop Shell: Fixed SidebarRail (Domain Icons + Search + Profile) + Collapsible Domain Sidebar -->
    <DesktopShell v-if="isDesktop" :scroll="false">
      <template #sidebar>
        <div class="flex h-full border-r border-outline-gray-2">
          <SidebarRail class="border-r border-outline-gray-2">
            <SidebarRailItem label="Nudg home" route="/" variant="ghost">
              <img :src="logoUrl" alt="" class="size-8 rounded-4" />
            </SidebarRailItem>
            <SidebarRailItem label="Search" icon="lucide-search" variant="ghost" @click="searchOpen = true" />
            <SidebarRailItem
              :label="sidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'"
              :icon="sidebarCollapsed ? 'lucide-panel-left-open' : 'lucide-panel-left-close'"
              :aria-expanded="!sidebarCollapsed"
              aria-controls="nudg-domain-sidebar"
              variant="ghost"
              @click="sidebarCollapsed = !sidebarCollapsed"
            />
            <div class="-mx-[11px] flex min-h-0 flex-1 flex-col items-center gap-1 self-stretch overflow-x-hidden overflow-y-auto py-2">
              <template v-if="sidebarCollapsed">
                <SidebarRailItem
                  v-for="link in visibleNav"
                  :key="link.to"
                  :label="link.label"
                  :icon="link.icon"
                  :route="link.to"
                  :active="isActive(link.to)"
                  :badge="link.to === '/conversations' ? unreadConversationsCount : undefined"
                  variant="ghost"
                />
              </template>
            </div>
            <UserProfileMenu side="right" @shortcuts="shortcutsOpen = true" show-shortcuts />
          </SidebarRail>
          <Sidebar
            v-model:collapsed="sidebarCollapsed"
            id="nudg-domain-sidebar"
            aria-label="Nudg"
            width="14rem"
            collapsed-width="0px"
            :inert="sidebarCollapsed"
          >
            <SidebarHeader :title="companyName" :show-logo="false" />
            <CompanySwitcher />
            <div class="min-h-0 flex-1 space-y-3 overflow-y-auto px-2 py-2">
              <SidebarSection v-for="group in groups" :key="group.label" :label="group.label">
                <SidebarItem v-for="link in group.links" :key="link.to" :label="link.label" :icon="link.icon" :route="link.to" :active="isActive(link.to)">
                  <template v-if="link.to === '/conversations' && unreadConversationsCount > 0" #suffix>
                    <Badge variant="subtle" size="sm" :label="unreadConversationsCount" />
                  </template>
                </SidebarItem>
              </SidebarSection>
            </div>
          </Sidebar>
        </div>
      </template>

      <WorkspaceHeader :title="title" :parent="breadcrumb" :scope-label="headerScopeLabel" />

      <div
        v-if="route.meta.desk && desk.mode.value === 'sample'"
        class="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-outline-amber-2 bg-surface-amber-1 px-4 py-1.5 text-xs text-ink-amber-7"
      >
        <span><strong>Preview Mode</strong> · Sample data shown. Connect a channel in Get Started to go live.</span>
      </div>

      <main class="min-h-0 min-w-0 flex-1 overflow-hidden">
        <RouterView v-slot="{ Component, route: viewRoute }">
          <div v-if="whatsappLocked" class="mx-auto max-w-lg space-y-4 p-5">
              <Alert theme="gray" :title="`WhatsApp is needed for ${title}`" :description="isManager ? 'Connect a WhatsApp Business number to use this feature.' : 'Ask your workspace manager to connect and assign you a WhatsApp number.'" />
              <Button v-if="isManager" route="/integrations?tab=whatsapp" variant="solid" theme="green" label="Connect WhatsApp" />
            </div>
            <DeskGate v-else-if="viewRoute.meta.desk">
            <component :is="Component" />
          </DeskGate>
          <component :is="Component" v-else />
        </RouterView>
      </main>
    </DesktopShell>

    <!-- Mobile Shell: separate MobileShell + MobileNav + BottomSheet -->
    <MobileShell v-else>
      <WorkspaceHeader
        v-if="route.path !== '/profile'"
        :title="title"
        :parent="breadcrumb"
        :scope-label="headerScopeLabel"
      />

      <div class="flex h-full min-h-0 flex-col overflow-hidden">
        <div
          v-if="route.meta.desk && desk.mode.value === 'sample'"
          class="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-outline-amber-2 bg-surface-amber-1 px-4 py-1.5 text-xs text-ink-amber-7"
        >
          <span><strong>Preview Mode</strong> · Sample data shown.</span>
        </div>

        <main class="min-h-0 min-w-0 flex-1 overflow-hidden">
          <RouterView v-slot="{ Component, route: viewRoute }">
            <div v-if="whatsappLocked" class="mx-auto max-w-lg space-y-4 p-5">
              <Alert theme="gray" :title="`WhatsApp is needed for ${title}`" :description="isManager ? 'Connect a WhatsApp Business number to use this feature.' : 'Ask your workspace manager to connect and assign you a WhatsApp number.'" />
              <Button v-if="isManager" route="/integrations?tab=whatsapp" variant="solid" theme="green" label="Connect WhatsApp" />
            </div>
            <DeskGate v-else-if="viewRoute.meta.desk">
              <component :is="Component" />
            </DeskGate>
            <component :is="Component" v-else />
          </RouterView>
        </main>
      </div>

      <template #nav>
        <MobileNav v-show="!keyboardOpen" class="nudg-mobile-nav">
          <MobileNavItem
            v-for="link in mobilePrimary"
            :key="link.to"
            :label="mobileShort[link.to] || link.label"
            :icon="link.icon"
            :route="link.to"
            :active="isActive(link.to)"
          />
          <MobileNavItem
            label="Search"
            icon="lucide-search"
            :active="searchOpen"
            @click="searchOpen = true"
          />
          <MobileNavItem
            label="More"
            icon="lucide-ellipsis"
            :active="moreOpen || isActive('/profile') || mobileMore.some((link) => isActive(link.to))"
            @click="moreOpen = true"
          />
        </MobileNav>
      </template>

      <BottomSheet v-model:open="moreOpen" title="More">
        <div class="space-y-4 px-4 pb-5">
          <CompanySwitcher inline />
          <section v-for="group in groups" :key="group.label">
            <h2 class="mb-1 px-2 text-sm font-medium text-ink-gray-6">{{ group.label }}</h2>
            <div class="divide-y divide-outline-gray-1 rounded-4 border border-outline-gray-2">
              <ItemListRow
                v-for="link in group.links" :key="link.to" :as="RouterLink" :to="link.to"
                :active="isActive(link.to)" size="lg" class="min-h-12" @click="moreOpen = false"
              >
                <template #prefix><span :class="link.icon" class="size-4" aria-hidden="true" /></template>
                {{ link.label }}
              </ItemListRow>
            </div>
          </section>
          <ItemListRow :as="RouterLink" to="/profile" size="lg" class="min-h-12" @click="moreOpen = false">
            <template #prefix><span class="lucide-settings size-4" aria-hidden="true" /></template>
            My settings
          </ItemListRow>
        </div>
      </BottomSheet>
    </MobileShell>

    <CommandPalette v-model:open="searchOpen" title="Search Nudg" @select="selectSearch">
      <CommandPaletteInput placeholder="Search pages or conversations" />
      <CommandPaletteList>
        <CommandPaletteGroup v-for="group in groups" :key="group.label" :label="group.label">
          <CommandPaletteItem v-for="link in group.links" :key="link.to" :value="`page:${link.to}`">
            <template #prefix><span :class="link.icon" class="mr-2 size-4" aria-hidden="true" /></template>
            {{ link.label }}
          </CommandPaletteItem>
        </CommandPaletteGroup>
        <CommandPaletteGroup v-if="searchChats.length" label="Recent conversations">
          <CommandPaletteItem v-for="{ profile } in searchChats" :key="profile.name" :value="`profile:${profile.name}`" :keywords="[profile.phone_number]">
            <template #prefix><span class="lucide-message-square mr-2 size-4" aria-hidden="true" /></template>
            {{ profile.profile_name || profile.phone_number }}
          </CommandPaletteItem>
        </CommandPaletteGroup>
      </CommandPaletteList>
      <CommandPaletteEmpty>No matching pages or conversations</CommandPaletteEmpty>
    </CommandPalette>

    <KeyboardShortcutsDialog v-if="isDesktop" v-model:open="shortcutsOpen" />
  </div>
</template>
