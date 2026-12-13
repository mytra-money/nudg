<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Button, Dialog, TextInput, call, toast } from 'frappe-ui'
import DeskCard from '@/components/desk/DeskCard.vue'
import EmbeddedSignup from '@/components/EmbeddedSignup.vue'
import EmptyState from '@/components/EmptyState.vue'
import ManualConnectDialog from '@/components/ManualConnectDialog.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { refreshWorkspaceChannels } from '@/stores/channels'
import { useDesk } from '@/stores/desk'
import { accounts as sampleAccounts } from '@/mocks/sample'
import { errorText } from '@/utils/errors'
import type { Account } from '@/types'

const desk = useDesk()
const searchQuery = ref('')
const showConnectModal = ref(false)
const showCredentialsModal = ref(false)
const refreshing = ref<string | null>(null)

onMounted(() => {
  desk.load()
})

async function onConnected() {
  await Promise.all([desk.refresh(), refreshWorkspaceChannels()])
}

function onManualConnected() {
  showCredentialsModal.value = false
  showConnectModal.value = false
  void Promise.all([desk.refresh(), refreshWorkspaceChannels()])
}

const accountsList = computed(() => {
  if (desk.inbox.value?.accounts && desk.inbox.value.accounts.length > 0) {
    return desk.inbox.value.accounts
  }
  return desk.mode.value === 'sample' ? sampleAccounts : []
})

const filteredAccounts = computed(() => {
  return accountsList.value.filter((acc: Account) => {
    const matchesSearch =
      !searchQuery.value ||
      acc.account_name.toLowerCase().includes(searchQuery.value.toLowerCase())
    if (!matchesSearch) return false
    return true
  })
})

function metaStatusLabel(account: Account): string {
  const code = (account.code_verification_status || '').toUpperCase()
  const status = (account.meta_phone_status || '').toUpperCase()
  if (code === 'NOT_VERIFIED') return 'UNVERIFIED'
  if (status === 'PENDING') return 'DISCONNECTED'
  return status || ''
}

function metaStatusTone(label: string): 'green' | 'amber' | 'red' | 'gray' {
  if (label === 'CONNECTED') return 'green'
  if (label === 'UNVERIFIED' || label === 'PENDING') return 'amber'
  if (label === 'DISCONNECTED') return 'red'
  return 'gray'
}

async function refreshStatus(account: Account) {
  if (desk.mode.value === 'sample') return
  refreshing.value = account.name
  try {
    await call('nudg.desk_api.refresh_account_meta_status', { account: account.name })
    toast.success('Status refreshed')
    await desk.load()
  } catch (err) {
    toast.error(errorText(err, 'Could not refresh Meta status.'))
  } finally {
    refreshing.value = null
  }
}
</script>

<template>
  <div class="h-full overflow-y-auto bg-surface-base px-4 py-6 md:px-8">
    <div class="flex flex-col gap-4 border-b border-outline-gray-2 pb-6 md:flex-row md:items-center md:justify-between">
      <div>
        <h2 class="text-lg font-semibold text-ink-gray-9">WhatsApp numbers</h2>
        <p class="text-sm text-ink-gray-6">Connect a number, then use it from the inbox.</p>
      </div>
      <Button variant="solid" theme="green" label="Connect number" @click="showConnectModal = true"/>
    </div>

    <div v-if="accountsList.length === 0" class="mt-8 rounded-xl border border-outline-gray-2 bg-surface-base p-8 text-center">
      <h2 class="text-sm font-semibold text-ink-gray-9">No WhatsApp number yet</h2>
      <p class="mx-auto mt-1 max-w-md text-xs text-ink-gray-6">
        Connect with Facebook, or enter credentials if this number is already on the WhatsApp Cloud API.
      </p>
      <Button variant="solid" theme="green" label="Connect number" @click="showConnectModal = true" class="mt-4"/>
    </div>

    <div v-else class="mt-6">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <p class="text-sm text-ink-gray-7">{{ accountsList.length }} connected</p>
        <TextInput
          v-model="searchQuery"
          placeholder="Search numbers"
          class="w-full sm:w-48"
        />
      </div>
      <div class="mt-4 grid gap-3 md:grid-cols-2">
        <DeskCard
          v-for="account in filteredAccounts"
          :key="account.name"
          class="!p-4"
        >
          <div class="flex items-start justify-between gap-3">
            <h2 class="min-w-0 truncate text-base font-semibold text-ink-gray-9">{{ account.account_name }}</h2>
            <StatusBadge :label="account.status || 'Inactive'" />
          </div>
          <p v-if="account.display_phone_number" class="mt-1 text-xs text-ink-gray-6">{{ account.display_phone_number }}</p>
          <div class="mt-2 flex flex-wrap items-center gap-1.5">
            <StatusBadge
              v-if="metaStatusLabel(account)"
              :label="metaStatusLabel(account)"
              :tone="metaStatusTone(metaStatusLabel(account))"
            />
            <StatusBadge v-if="account.coexistence" label="Business app" tone="blue" />
            <StatusBadge v-if="account.payment_ok === false" label="Payment required" tone="amber" />
            <StatusBadge v-else-if="account.payment_ok === true" label="Payment OK" tone="green" />
          </div>
          <p v-if="account.payment_ok === false" class="mt-2 text-xs text-ink-amber-7">
            Add a payment method in Meta Business Manager, then refresh status.
          </p>
          <p v-if="account.is_default" class="mt-2 text-xs font-medium text-ink-green-7">Default number</p>
          <div class="mt-3">
            <Button
              variant="subtle"
              size="sm"
              label="Refresh status"
              :loading="refreshing === account.name"
              :disabled="desk.mode.value === 'sample'"
              @click="refreshStatus(account)"
            />
          </div>
        </DeskCard>
      </div>
      <EmptyState v-if="filteredAccounts.length === 0" compact title="No numbers match" description="Try a different name." />
    </div>

    <Dialog v-model="showConnectModal" title="Connect WhatsApp">
      <EmbeddedSignup @connected="onConnected" @manual="showConnectModal = false; showCredentialsModal = true" />
      <template #actions>
        <div class="flex w-full justify-end">
          <Button variant="subtle" label="Close" @click="showConnectModal = false" />
        </div>
      </template>
    </Dialog>

    <ManualConnectDialog v-model="showCredentialsModal" @connected="onManualConnected" />
  </div>
</template>
