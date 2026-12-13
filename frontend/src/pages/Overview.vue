<script setup lang="ts">
import { computed, onMounted, watch } from 'vue'
import { Avatar, Badge, Button, ItemListRow } from 'frappe-ui'
import { NumberCard } from 'frappe-ui/charts'
import DeskCard from '@/components/desk/DeskCard.vue'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import LoadingState from '@/components/LoadingState.vue'
import { isManager, useDesk } from '@/stores/desk'
import { capabilities, channelsCount, selectedChannels, workspaceChannels } from '@/stores/channels'
import { formatRemaining, formatTime, initials, previewText } from '@/utils/format'
import { errorText } from '@/utils/errors'
import { useIntegrationStatus } from '@/utils/integration'
import { router } from '@/router'

const { live, status, loading, error, bootInstalled, load } = useIntegrationStatus()
const desk = useDesk()

onMounted(() => {
  void load()
  if (!desk.inbox.value) void desk.load()
  else void desk.refresh()
  if (desk.mode.value === 'live') void desk.loadLogs()
})

watch(
  () => desk.account.value,
  () => {
    if (desk.mode.value === 'live') void desk.loadLogs()
  },
)

const setupVisible = computed(() => live.value && (
  !capabilities.value.whatsapp || (isManager.value && Boolean(
    selectedChannels.value?.some((channel) => !capabilities.value[channel]),
  ))
))
const companyCreated = Boolean(window.companies?.length)
const setupSteps = computed(() => [
  { id: 'whatsapp' as const, label: 'Connect WhatsApp', to: '/integrations?tab=whatsapp' },
  { id: 'web_widget' as const, label: 'Set up Website Live Chat', to: '/integrations?tab=widget' },
].filter((step) => !selectedChannels.value?.length || selectedChannels.value.includes(step.id)))
function accountCount(value: number | null) {
  return value === null ? 'Not reported' : String(value)
}

function channelPath() {
  return isManager.value ? '/integrations' : '/settings'
}

function navigateTo(path: string) {
  try {
    if (router && typeof router.push === 'function') {
      void router.push(path)
      return
    }
  } catch {
    /* headless/mock fallback */
  }
  if (typeof window !== 'undefined' && window.location) {
    window.location.href = path
  }
}

function handleOpenProfile(name: string) {
  void desk.openProfile(name)
  navigateTo('/conversations')
}

const selectedAccount = computed(() => desk.account.value)
const conversations = computed(() => {
  const rows = desk.inbox.value?.conversations ?? []
  if (!selectedAccount.value) return rows
  return rows.filter((item) => item.profile.whatsapp_account === selectedAccount.value)
})
const accounts = computed(() => desk.inbox.value?.accounts ?? [])
const templates = computed(() => {
  const rows = desk.inbox.value?.templates ?? []
  if (!selectedAccount.value) return rows
  return rows.filter((item) => !item.whatsapp_account || item.whatsapp_account === selectedAccount.value)
})
const logs = computed(() => desk.logs.value ?? [])

const needsReplyList = computed(() =>
  conversations.value.filter((item) => item.needs_reply || item.conversation_status === 'needs_reply'),
)
const needsReplyCount = computed(() => needsReplyList.value.length)

const openWindowsList = computed(() =>
  conversations.value.filter((item) => item.window?.status === 'open'),
)
const openWindowsCount = computed(() => openWindowsList.value.length)

const approvedTemplatesCount = computed(() =>
  templates.value.filter((item) => item.status === 'Approved').length,
)

const activeAccounts = computed(() => accounts.value.filter((item) => item.status === 'Active'))
const activeAccountsCount = computed(() => activeAccounts.value.length)

const selectedAccountRow = computed(() =>
  accounts.value.find((item) => item.name === selectedAccount.value) || null,
)
const defaultAccountRow = computed(
  () => accounts.value.find((item) => item.is_default) || activeAccounts.value[0] || accounts.value[0] || null,
)
const shownAccountName = computed(() => {
  const row = selectedAccountRow.value || defaultAccountRow.value
  return row?.account_name || row?.name || 'No account'
})
const defaultAccountName = computed(
  () => defaultAccountRow.value?.account_name || defaultAccountRow.value?.name || 'No account',
)
const channelConnected = computed(() => activeAccountsCount.value > 0)

const channelStatus = computed(() => {
  if (error.value) return { label: 'Connection issue', theme: 'red' as const }
  if (capabilities.value.whatsapp && capabilities.value.web_widget) {
    return { label: 'WhatsApp and website chat active', theme: 'green' as const }
  }
  if (capabilities.value.whatsapp) return { label: 'WhatsApp active', theme: 'green' as const }
  if (capabilities.value.web_widget) return { label: 'Website chat active', theme: 'green' as const }
  return { label: 'No active messaging channel', theme: 'amber' as const }
})

const priorityQueue = computed(() => {
  if (needsReplyList.value.length > 0) {
    return needsReplyList.value.slice(0, 4)
  }
  return conversations.value.slice(0, 4)
})

const recentLogs = computed(() => logs.value.slice(0, 4))
</script>

<template>
  <div class="h-full overflow-y-auto bg-surface-base">
    <div class="mx-auto flex min-h-full w-full max-w-7xl flex-col px-4 py-6 sm:px-6 sm:py-8 lg:px-8">
      <!-- Status / actions only — AppShell owns the page title -->
      <header class="flex flex-col gap-3 border-b border-outline-gray-2 pb-5 sm:flex-row sm:items-center sm:justify-between">
        <p class="text-sm text-ink-gray-6">
          Real-time customer conversations, team SLAs, and connected support channels.
        </p>

        <div class="flex flex-wrap items-center gap-2.5">
          <Badge v-if="live" :label="channelStatus.label" :theme="channelStatus.theme" />

          <Button
            v-if="live"
            variant="subtle"
            size="sm"
            :loading="loading"
            icon-left="lucide-refresh-cw"
            label="Refresh"
            @click="load"
          />

          <Button variant="solid" theme="green" size="sm" icon-left="lucide-inbox" label="Open Inbox" @click="navigateTo('/conversations')"/>
        </div>
      </header>

      <!-- Error State (when status load fails in live mode) -->
      <div v-if="setupVisible && !error" class="mt-6 grid gap-4 lg:grid-cols-2">
        <DeskCard
          :title="isManager ? 'Getting started' : 'Your workspace'"
          :description="isManager ? 'Connect and test the channels your customers use.' : 'Open the Inbox to work on your assigned channels.'"
        >
          <p v-if="!isManager && !workspaceChannels.length" class="text-sm text-ink-gray-6">Ask your manager to assign you a channel.</p>
          <div v-if="isManager" class="space-y-3">
            <div class="divide-y divide-outline-gray-1">
              <ItemListRow v-if="companyCreated">
                Create company
                <template #suffix><Badge label="Done" theme="green" size="sm" /></template>
              </ItemListRow>
              <ItemListRow v-for="step in setupSteps" :key="step.id">
                {{ step.label }}
                <template #suffix>
                  <Badge v-if="capabilities[step.id]" label="Added" size="sm" />
                  <Button v-else :route="step.to" size="sm" variant="subtle" label="Set up" :aria-label="step.label" />
                </template>
              </ItemListRow>
            </div>
            <div class="flex flex-wrap gap-2">
              <Button route="/get-started" variant="solid" theme="green" label="Continue setup" />
              <Button v-if="workspaceChannels.length" route="/conversations" variant="outline" label="Open Inbox" />
            </div>
            <p v-if="!capabilities.whatsapp" class="text-sm text-ink-gray-6">
              Connect WhatsApp to unlock templates, campaigns, catalogs, and automation.
            </p>
          </div>
        </DeskCard>
        <DeskCard title="Your channels">
          <p v-if="!workspaceChannels.length" class="text-sm text-ink-gray-6">No channels yet.</p>
          <div v-for="channel in workspaceChannels" :key="`${channel.channel_type}:${channel.id}`" class="flex flex-wrap items-center justify-between gap-2 border-b border-outline-gray-1 py-2 last:border-0">
            <span class="text-sm">{{ channel.label }}</span>
            <Badge :label="channel.channel_type === 'web_widget' ? 'Website Live Chat' : 'WhatsApp Business'" />
          </div>
        </DeskCard>
      </div>
      <div v-else-if="error" class="mt-8">
        <ErrorState
          title="Could not load integration status"
          :message="error"
          allow-retry
          @retry="load"
        />
      </div>

      <!-- Main Dashboard Content (when no fatal error) -->
      <div v-else class="mt-6 flex flex-1 flex-col gap-6">
        <!-- Interactive Preview Mode Callout Banner -->
        <div
          v-if="!live"
          class="flex flex-col gap-3 rounded-xl border border-outline-green-3/80 bg-surface-green-1/60 p-4 text-xs text-ink-green-7 sm:flex-row sm:items-center sm:justify-between"
        >
          <div class="flex items-center gap-3">
            <div class="grid size-8 shrink-0 place-items-center rounded-lg bg-surface-green-7 text-ink-base shadow-xs">
              <span class="lucide-sparkles size-4" aria-hidden="true" />
            </div>
            <div>
              <p class="font-semibold text-ink-gray-9">Sample workspace</p>
              <p class="text-ink-gray-6">
                Explore conversations, templates, and logs with sample data.
              </p>
            </div>
          </div>
          <a
            href="/conversations"
            class="inline-flex shrink-0 items-center gap-1.5 font-semibold text-ink-green-7 hover:underline"
            @click.prevent="navigateTo('/conversations')"
          >
            Explore inbox <span class="lucide-arrow-right size-3.5" aria-hidden="true" />
          </a>
        </div>

        <!-- Metric KPI Cards (frappe-ui NumberCard) -->
        <section aria-labelledby="kpi-heading">
          <h2 id="kpi-heading" class="sr-only">Key Performance Indicators</h2>
          <div class="grid grid-cols-2 gap-4 lg:grid-cols-4">
            <a
              href="/conversations?tab=needs_reply"
              class="block min-w-0"
              @click.prevent="navigateTo('/conversations?tab=needs_reply')"
            >
              <NumberCard
                title="Needs reply"
                :value="needsReplyCount"
                :color="needsReplyCount > 0 ? 'var(--ink-red-7)' : 'var(--ink-green-7)'"
                :delta-caption="needsReplyCount > 0 ? 'pending response' : 'all caught up'"
              />
            </a>
            <a
              v-if="capabilities.whatsapp || !live"
              href="/conversations?channel=whatsapp&tab=window_open"
              class="block min-w-0"
              @click.prevent="navigateTo('/conversations?channel=whatsapp&tab=window_open')"
            >
              <NumberCard
                title="Open 24h windows"
                :value="openWindowsCount"
                color="var(--ink-green-7)"
                :delta-caption="openWindowsCount > 0 ? 'free-form eligible' : 'template only'"
              />
            </a>
            <a
              v-if="capabilities.whatsapp || !live"
              href="/template-studio"
              class="block min-w-0"
              @click.prevent="navigateTo('/template-studio')"
            >
              <NumberCard
                title="Templates"
                :value="approvedTemplatesCount"
                :target="templates.length"
                color="var(--ink-blue-7)"
                delta-caption="approved for send"
              />
            </a>
            <a :href="channelPath()" class="block min-w-0" @click.prevent="navigateTo(channelPath())">
              <NumberCard
                title="Connected channels"
                :value="live ? channelsCount : activeAccountsCount"
                :color="(live ? channelsCount > 0 : channelConnected) ? 'var(--ink-green-7)' : 'var(--ink-amber-7)'"
                :delta-caption="capabilities.whatsapp ? (selectedAccountRow ? shownAccountName : `Default: ${defaultAccountName}`) : 'Active support channels'"
              />
            </a>
          </div>
        </section>

        <!-- Quick Launchpad Navigation Tiles -->
        <section aria-labelledby="launchpad-heading">
          <h2 id="launchpad-heading" class="text-sm font-semibold uppercase tracking-wide text-ink-gray-8">
            Workspaces & Launchpad
          </h2>
          <div class="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <DeskCard
              as="a"
              href="/conversations"
              interactive
              padding
              class="!p-4"
              @click.prevent="navigateTo('/conversations')"
            >
              <div class="flex items-start gap-3">
                <div class="grid size-9 shrink-0 place-items-center rounded-lg bg-surface-green-1 text-ink-green-7">
                  <span class="lucide-inbox size-5" aria-hidden="true" />
                </div>
                <div class="min-w-0">
                  <p class="text-sm font-semibold text-ink-gray-9">Conversations</p>
                  <p class="mt-0.5 text-xs text-ink-gray-6">Live chats, agent assignment, media messages, and replies.</p>
                </div>
              </div>
            </DeskCard>

            <DeskCard
              v-if="capabilities.whatsapp || !live"
              as="a"
              href="/marketing"
              interactive
              class="!p-4"
              @click.prevent="navigateTo('/marketing')"
            >
              <div class="flex items-start gap-3">
                <div class="grid size-9 shrink-0 place-items-center rounded-lg bg-surface-green-1 text-ink-green-8">
                  <span class="lucide-megaphone size-5" aria-hidden="true" />
                </div>
                <div class="min-w-0">
                  <p class="text-sm font-semibold text-ink-gray-9">Marketing & Broadcasts</p>
                  <p class="mt-0.5 text-xs text-ink-gray-6">Launch outbound campaigns to customer groups.</p>
                </div>
              </div>
            </DeskCard>

            <DeskCard
              v-if="capabilities.whatsapp || !live"
              as="a"
              href="/catalogs"
              interactive
              class="!p-4"
              @click.prevent="navigateTo('/catalogs')"
            >
              <div class="flex items-start gap-3">
                <div class="grid size-9 shrink-0 place-items-center rounded-lg bg-orange-50 text-orange-700">
                  <span class="lucide-shopping-bag size-5" aria-hidden="true" />
                </div>
                <div class="min-w-0">
                  <p class="text-sm font-semibold text-ink-gray-9">Catalogs</p>
                  <p class="mt-0.5 text-xs text-ink-gray-6">Products, prices, and synced commerce catalogs.</p>
                </div>
              </div>
            </DeskCard>

            <DeskCard
              v-if="capabilities.whatsapp || !live"
              as="a"
              href="/template-studio"
              interactive
              class="!p-4"
              @click.prevent="navigateTo('/template-studio')"
            >
              <div class="flex items-start gap-3">
                <div class="grid size-9 shrink-0 place-items-center rounded-lg bg-sky-50 text-sky-700">
                  <span class="lucide-layout-template size-5" aria-hidden="true" />
                </div>
                <div class="min-w-0">
                  <p class="text-sm font-semibold text-ink-gray-9">Template Studio</p>
                  <p class="mt-0.5 text-xs text-ink-gray-6">Design message templates with dynamic params & quick replies.</p>
                </div>
              </div>
            </DeskCard>

            <DeskCard
              v-if="!capabilities.whatsapp && live"
              as="a"
              href="/analytics"
              interactive
              class="!p-4"
              @click.prevent="navigateTo('/analytics')"
            >
              <div class="flex items-start gap-3">
                <div class="grid size-9 shrink-0 place-items-center rounded-lg bg-sky-50 text-sky-700">
                  <span class="lucide-chart-column size-5" aria-hidden="true" />
                </div>
                <div class="min-w-0">
                  <p class="text-sm font-semibold text-ink-gray-9">Analytics</p>
                  <p class="mt-0.5 text-xs text-ink-gray-6">Track response times, conversation volume, and team SLAs.</p>
                </div>
              </div>
            </DeskCard>

            <DeskCard
              v-if="!capabilities.whatsapp && live"
              as="a"
              href="/integrations?tab=addons"
              interactive
              class="!p-4"
              @click.prevent="navigateTo('/integrations?tab=addons')"
            >
              <div class="flex items-start gap-3">
                <div class="grid size-9 shrink-0 place-items-center rounded-lg bg-surface-green-1 text-ink-green-8">
                  <span class="lucide-globe size-5" aria-hidden="true" />
                </div>
                <div class="min-w-0">
                  <p class="text-sm font-semibold text-ink-gray-9">Channel add-ons</p>
                  <p class="mt-0.5 text-xs text-ink-gray-6">Sync conversations with external Frappe &amp; ERPNext sites.</p>
                </div>
              </div>
            </DeskCard>

            <DeskCard
              as="a"
              :href="channelPath()"
              interactive
              class="!p-4"
              @click.prevent="navigateTo(channelPath())"
            >
              <div class="flex items-start gap-3">
                <div class="grid size-9 shrink-0 place-items-center rounded-lg bg-surface-amber-1 text-ink-amber-8">
                  <span class="lucide-plug size-5" aria-hidden="true" />
                </div>
                <div class="min-w-0">
                  <p class="text-sm font-semibold text-ink-gray-9">Integrations & Channels</p>
                  <p class="mt-0.5 text-xs text-ink-gray-6">Configure Website Widget, WhatsApp numbers, and webhooks.</p>
                </div>
              </div>
            </DeskCard>
          </div>
        </section>

        <DeskCard
          title="Conversations Needing Attention"
          description="Threads requiring prompt agent reply or nearing 24-hour window closure."
          aria-labelledby="priority-queue-heading"
        >
          <template #actions>
            <a
              href="/conversations"
              class="inline-flex items-center gap-1 text-xs font-semibold text-ink-green-7 hover:underline"
              @click.prevent="navigateTo('/conversations')"
            >
              View all ({{ conversations.length }}) &rarr;
            </a>
          </template>

          <div v-if="priorityQueue.length" class="divide-y divide-outline-gray-1">
            <div
              v-for="item in priorityQueue"
              :key="item.profile.name"
              class="flex flex-col gap-3 py-3.5 sm:flex-row sm:items-center sm:justify-between"
            >
              <div class="flex min-w-0 items-center gap-3">
                <Avatar
                  :label="item.profile.profile_name || item.profile.phone_number"
                  size="lg"
                />
                <div class="min-w-0">
                  <div class="flex items-center gap-2">
                    <p class="truncate text-sm font-semibold text-ink-gray-9">
                      {{ item.profile.profile_name || item.profile.phone_number }}
                    </p>
                    <Badge
                      v-if="item.needs_reply"
                      theme="red"
                      variant="subtle"
                      size="sm"
                      label="Needs Reply"
                    />
                    <Badge
                      v-else-if="item.window?.status === 'open'"
                      theme="green"
                      variant="subtle"
                      size="sm"
                      :label="formatRemaining(item.window.expires_at)"
                    />
                  </div>
                  <p class="truncate text-xs text-ink-gray-6">
                    <span class="font-medium text-ink-gray-5">{{ item.profile.phone_number }}</span>
                    <span class="mx-1">·</span>
                    <span>{{ previewText(item.preview) }}</span>
                  </p>
                </div>
              </div>

              <div class="flex shrink-0 items-center gap-2">
                <span v-if="item.preview?.creation" class="text-[11px] text-ink-gray-5">
                  {{ formatTime(item.preview.creation) }}
                </span>
                <Button
                  variant="subtle"
                  size="sm"
                  class="font-medium text-ink-green-7"
                  label="Reply"
                  @click="handleOpenProfile(item.profile.name)"
                />
              </div>
            </div>
          </div>

          <div v-else class="py-8 text-center">
            <div class="mx-auto grid size-10 place-items-center rounded-full bg-surface-green-1 text-ink-green-7">
              <span class="lucide-check-circle-2 size-5" aria-hidden="true" />
            </div>
            <p class="mt-2 text-sm font-medium text-ink-gray-9">All customer messages are handled!</p>
            <p class="text-xs text-ink-gray-5">No active conversations currently require immediate reply.</p>
          </div>
        </DeskCard>

        <div class="grid flex-1 grid-cols-1 items-stretch gap-6 lg:grid-cols-2 lg:grid-rows-[minmax(11rem,1fr)_auto]">
          <DeskCard
            class="flex h-full min-h-0 flex-col"
            title="Recent Message Stream"
            description="Latest incoming inquiries, outgoing replies, and delivery status updates."
          >
            <template #actions>
              <a
                href="/logs"
                class="inline-flex items-center gap-1 text-xs font-semibold text-ink-green-7 hover:underline"
                @click.prevent="navigateTo('/logs')"
              >
                Audit logs &rarr;
              </a>
            </template>

            <div v-if="recentLogs.length" class="min-h-0 flex-1 divide-y divide-outline-gray-1 overflow-y-auto">
              <div
                v-for="log in recentLogs"
                :key="log.name"
                class="flex items-start justify-between gap-3 py-3"
              >
                <div class="min-w-0">
                  <div class="flex items-center gap-2">
                    <span class="text-xs font-semibold text-ink-gray-8">{{ log.event_type }}</span>
                    <span
                      class="inline-flex items-center rounded-full px-2 py-0.5 text-[10px] font-medium"
                      :class="
                        log.level === 'Error'
                          ? 'bg-surface-red-2 text-ink-red-8'
                          : log.level === 'Warning'
                            ? 'bg-surface-amber-2 text-ink-amber-8'
                            : 'bg-gray-100 text-gray-700'
                      "
                    >
                      {{ log.level }}
                    </span>
                    <span v-if="log.account" class="text-[11px] text-ink-gray-5">
                      {{ log.account }}
                    </span>
                  </div>
                  <p class="mt-1 truncate text-xs text-ink-gray-6">
                    {{ errorText(log.message, log.level === 'Error' ? 'Something went wrong.' : 'Activity recorded.') }}
                  </p>
                </div>
                <span class="shrink-0 text-[11px] text-ink-gray-5">
                  {{ formatTime(log.timestamp) }}
                </span>
              </div>
            </div>
            <div v-else class="flex flex-1 items-center justify-center py-6 text-center text-xs text-ink-gray-5">
              No recent message logs recorded.
            </div>
          </DeskCard>

          <DeskCard tone="accent" class="flex h-full min-h-0 flex-col text-sm text-ink-gray-7">
            <template #header>
              <h4 class="flex items-center gap-1.5 font-semibold text-ink-green-7">
                <span class="lucide-shield-check size-4" aria-hidden="true" />
                Support &amp; Channel Guidelines
              </h4>
            </template>
            <ul class="flex min-h-0 flex-1 flex-col gap-3 leading-relaxed">
              <li class="flex flex-1 items-center gap-2.5 rounded-lg bg-surface-base/80 px-3.5 py-3">
                <span class="font-bold text-ink-green-7">•</span>
                <span><strong>Unified Inbox:</strong> Manage live customer conversations, assignments, and internal notes from one queue across all connected channels.</span>
              </li>
              <li v-if="capabilities.whatsapp || !live" class="flex flex-1 items-center gap-2.5 rounded-lg bg-surface-base/80 px-3.5 py-3">
                <span class="font-bold text-ink-green-7">•</span>
                <span><strong>24-Hour WhatsApp Rule:</strong> Free-form WhatsApp replies are allowed within 24 hours of the customer's last message; use approved templates after.</span>
              </li>
              <li v-if="capabilities.web_widget" class="flex flex-1 items-center gap-2.5 rounded-lg bg-surface-base/80 px-3.5 py-3">
                <span class="font-bold text-ink-green-7">•</span>
                <span><strong>Website Widget:</strong> Visitors can start live chats anytime directly from your embedded site widget with real-time agent updates.</span>
              </li>
              <li class="flex flex-1 items-center gap-2.5 rounded-lg bg-surface-base/80 px-3.5 py-3">
                <span class="font-bold text-ink-green-7">•</span>
                <span><strong>Business Hours &amp; Routing:</strong> Configure availability schedules, quick replies, and team permissions in Settings.</span>
              </li>
            </ul>
          </DeskCard>

          <DeskCard title="Integration & System Health" class="flex h-full flex-col">
            <template #actions>
              <span
                class="size-2 rounded-full"
                :class="capabilities.whatsapp || capabilities.web_widget || !live ? 'bg-surface-green-6' : 'bg-surface-amber-6'"
              />
            </template>

            <p v-if="status?.detail" class="text-xs leading-relaxed text-ink-gray-6">
              {{ status.detail }}
            </p>

            <dl class="mt-1 flex-1 divide-y divide-outline-gray-1 text-xs">
              <div class="flex items-center justify-between py-2.5">
                <dt class="text-ink-gray-5">Active Channels</dt>
                <dd class="font-medium text-ink-gray-8">{{ live ? channelsCount : accountCount(activeAccountsCount) }}</dd>
              </div>
              <div v-if="capabilities.web_widget" class="flex items-center justify-between py-2.5">
                <dt class="text-ink-gray-5">Website Widget</dt>
                <dd class="font-medium text-ink-green-8">Active</dd>
              </div>
              <div v-if="capabilities.whatsapp || !live" class="flex items-center justify-between py-2.5">
                <dt class="text-ink-gray-5">WhatsApp App</dt>
                <dd class="font-medium" :class="status?.whatsapp_installed || !live ? 'text-ink-green-8' : 'text-ink-amber-8'">
                  {{ status ? (status.whatsapp_installed ? 'Installed' : 'Not installed') : (!live ? 'Simulated' : 'Checking…') }}
                </dd>
              </div>
              <div class="flex items-center justify-between py-2.5">
                <dt class="text-ink-gray-5">DocTypes</dt>
                <dd class="font-medium text-ink-gray-8">
                  {{ status ? (status.doctypes_ready ? 'Ready' : 'Not ready') : (!live ? 'Ready' : 'Checking…') }}
                </dd>
              </div>
              <div class="flex items-center justify-between py-2.5">
                <dt class="text-ink-gray-5">Default Account</dt>
                <dd class="font-medium text-ink-gray-8">{{ defaultAccountName }}</dd>
              </div>
              <div class="flex items-center justify-between py-2.5">
                <dt class="text-ink-gray-5">Active Accounts</dt>
                <dd class="font-medium text-ink-gray-8">{{ accountCount(activeAccountsCount) }}</dd>
              </div>
              <div class="py-2.5">
                <dt class="text-ink-gray-5">Missing Dependencies</dt>
                <dd class="mt-1 font-medium text-ink-gray-8">
                  <ul v-if="status?.missing_dependencies?.length" class="list-disc space-y-0.5 pl-4 text-ink-red-7">
                    <li v-for="item in status.missing_dependencies" :key="item">{{ item }}</li>
                  </ul>
                  <span v-else class="text-ink-green-7">None · All dependencies satisfied</span>
                </dd>
              </div>
            </dl>
          </DeskCard>

          <DeskCard title="Configured Channels" class="flex h-full flex-col">
            <template #actions>
              <a
                :href="channelPath()"
                class="text-xs font-medium text-ink-green-7 hover:underline"
                @click.prevent="navigateTo(channelPath())"
              >
                Manage &rarr;
              </a>
            </template>

            <div class="flex-1 space-y-2.5">
              <div
                v-for="acc in accounts"
                :key="acc.name"
                class="flex items-center justify-between rounded-lg border border-outline-gray-1 bg-surface-gray-1/70 px-3 py-2 text-xs"
              >
                <div>
                  <p class="font-semibold text-ink-gray-9">{{ acc.account_name || 'WhatsApp account' }}</p>
                  <p class="text-[11px] text-ink-gray-5">
                    {{ acc.is_default ? 'Primary default line' : 'Secondary channel' }}
                  </p>
                </div>
                <span
                  class="inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium"
                  :class="acc.status === 'Active' ? 'bg-surface-green-2 text-ink-green-8' : 'bg-gray-100 text-gray-700'"
                >
                  {{ acc.status }}
                </span>
              </div>
            </div>
          </DeskCard>
        </div>
      </div>
    </div>
  </div>
</template>
