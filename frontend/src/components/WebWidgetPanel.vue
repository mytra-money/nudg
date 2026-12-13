<script setup lang="ts">
import { capabilities, refreshWorkspaceChannels } from '@/stores/channels'
import { computed, onMounted, ref } from 'vue'
import { Badge, Button, Checkbox, Dialog, FormControl, call, toast } from 'frappe-ui'

import { errorText } from '@/utils/errors'

interface WidgetInbox {
  name: string
  inbox_name: string
  status: string
  website_token: string
  widget_color: string
  welcome_title: string
  welcome_tagline: string
  allowed_domains: string
  pre_chat_enabled: number
  whatsapp_fallback_account?: string
  auto_embed_on_site: number
}

const inboxes = ref<WidgetInbox[]>([])
const loading = ref(true)
const dialogOpen = ref(false)
const saving = ref(false)
const identityOpen = ref<Record<string, boolean>>({})
const hmacSecrets = ref<Record<string, string>>({})
const whatsappAccounts = ref<Array<{ label: string; value: string }>>([])
const loadingAccounts = ref(false)
const accountError = ref('')
let accountRequest = 0
const whatsappOptions = computed(() => [
  { label: 'None', value: '' },
  ...whatsappAccounts.value,
  ...(!loadingAccounts.value && form.value.whatsapp_fallback_account &&
      !whatsappAccounts.value.some(({ value }) => value === form.value.whatsapp_fallback_account)
    ? [{ label: 'Current number is unavailable', value: form.value.whatsapp_fallback_account }] : []),
])

async function loadWhatsappAccounts(inbox?: string) {
  const request = ++accountRequest
  whatsappAccounts.value = []
  accountError.value = ''
  loadingAccounts.value = capabilities.value.whatsapp || Boolean(form.value.whatsapp_fallback_account)
  if (!loadingAccounts.value) return
  try {
    const options = await call<Array<{ label: string; value: string }>>(
      'nudg.widget_api.list_widget_whatsapp_accounts', { inbox },
    )
    if (request === accountRequest) whatsappAccounts.value = options || []
  } catch (err) {
    if (request === accountRequest) accountError.value = errorText(err, 'Could not load WhatsApp numbers.')
  } finally {
    if (request === accountRequest) loadingAccounts.value = false
  }
}

const form = ref({
  name: '',
  inbox_name: '',
  status: 'Active',
  widget_color: '#16a34a',
  welcome_title: '',
  welcome_tagline: 'Ask us anything. We typically reply in a few minutes.',
  allowed_domains: '',
  pre_chat_enabled: true,
  whatsapp_fallback_account: '',
  auto_embed_on_site: false,
})

async function load() {
  loading.value = true
  try {
    inboxes.value = await call<WidgetInbox[]>('nudg.widget_api.list_widget_inboxes') || []
  } catch (err) {
    toast.error(errorText(err))
  } finally {
    loading.value = false
  }
}

function openNew() {
  form.value = {
    name: '',
    inbox_name: '',
    status: 'Active',
    widget_color: '#16a34a',
    welcome_title: '',
    welcome_tagline: 'Ask us anything. We typically reply in a few minutes.',
    allowed_domains: '',
    pre_chat_enabled: true,
    whatsapp_fallback_account: '',
    auto_embed_on_site: false,
  }
  dialogOpen.value = true
  void loadWhatsappAccounts(form.value.name || undefined)
}

function openEdit(row: WidgetInbox) {
  form.value = {
    name: row.name,
    inbox_name: row.inbox_name,
    status: row.status || 'Active',
    widget_color: row.widget_color || '#16a34a',
    welcome_title: row.welcome_title || row.inbox_name,
    welcome_tagline: row.welcome_tagline || '',
    allowed_domains: row.allowed_domains || '',
    pre_chat_enabled: Boolean(row.pre_chat_enabled),
    whatsapp_fallback_account: row.whatsapp_fallback_account || '',
    auto_embed_on_site: Boolean(row.auto_embed_on_site),
  }
  dialogOpen.value = true
  void loadWhatsappAccounts(form.value.name || undefined)
}

async function save() {
  if (!form.value.inbox_name.trim()) {
    toast.error('Enter an inbox name.')
    return
  }
  saving.value = true
  try {
    await call('nudg.widget_api.save_widget_inbox', {
      name: form.value.name || undefined,
      inbox_name: form.value.inbox_name.trim(),
      status: form.value.status,
      widget_color: form.value.widget_color,
      welcome_title: form.value.welcome_title.trim() || form.value.inbox_name.trim(),
      welcome_tagline: form.value.welcome_tagline.trim(),
      allowed_domains: form.value.allowed_domains.trim(),
      pre_chat_enabled: form.value.pre_chat_enabled ? 1 : 0,
      whatsapp_fallback_account: form.value.whatsapp_fallback_account,
      auto_embed_on_site: form.value.auto_embed_on_site ? 1 : 0,
    })
    dialogOpen.value = false
    toast.success('Website Live Chat saved.')
    await Promise.all([load(), refreshWorkspaceChannels()])
  } catch (err) {
    toast.error(errorText(err))
  } finally {
    saving.value = false
  }
}

function snippetFor(token: string) {
  const origin = typeof window !== 'undefined' ? window.location.origin : ''
  return `<script>\n  window.nudgSettings = { websiteToken: "${token}" };\n<\/script>\n<script src="${origin}/assets/nudg/js/sdk.js" async><\/script>`
}

async function copySnippet(token: string) {
  try {
    await navigator.clipboard.writeText(snippetFor(token))
    toast.success('Embed snippet copied.')
  } catch {
    toast.error('Could not copy snippet.')
  }
}

async function revealHmacSecret(inboxName: string) {
  try {
    const res = await call<{ hmac_secret: string }>('nudg.widget_api.get_widget_hmac_secret', {
      inbox: inboxName,
    })
    hmacSecrets.value[inboxName] = res?.hmac_secret || ''
  } catch (err) {
    toast.error(errorText(err))
  }
}

async function copyText(text: string, label: string) {
  try {
    await navigator.clipboard.writeText(text)
    toast.success(`${label} copied.`)
  } catch {
    toast.error(`Could not copy ${label.toLowerCase()}.`)
  }
}

function setUserSnippet() {
  return `window.nudgSDK.setUser(user.id, {\n  name: user.name,\n  email: user.email,\n  phone: user.phone,\n  identifier_hash: user.hmac_hash, // HMAC-SHA256(hmac_secret, user.id)\n});`
}

onMounted(load)
</script>

<template>
  <div class="mx-auto max-w-4xl space-y-4 p-4 sm:p-6">
    <div class="flex flex-wrap items-start justify-between gap-3">
      <div>
        <h2 class="text-base font-semibold text-ink-gray-9">Website Live Chat</h2>
        <p class="text-xs text-ink-gray-6">
          Embed a live chat widget on your website or Frappe portal to turn visitors into customers.
        </p>
      </div>
      <Button variant="solid" theme="green" icon-left="lucide-plus" label="New Web Widget" @click="openNew" />
    </div>

    <div v-if="loading" class="text-sm text-ink-gray-5">Loading widgets...</div>

    <div v-else-if="!inboxes.length" class="rounded-xl border border-outline-gray-2 bg-surface-white p-6 text-center text-sm text-ink-gray-6">
      No website live chat widgets yet. Create one to get your embed snippet.
    </div>

    <div v-else class="space-y-3">
      <div
        v-for="row in inboxes"
        :key="row.name"
        class="rounded-xl border border-outline-gray-2 bg-surface-white p-4 space-y-3"
      >
        <div class="flex flex-wrap items-start justify-between gap-3">
          <div class="flex min-w-0 flex-wrap items-center gap-2.5">
            <span class="h-3 w-3 rounded-full" :style="{ backgroundColor: row.widget_color || '#16a34a' }" />
            <span class="font-medium text-ink-gray-9">{{ row.inbox_name }}</span>
            <Badge :theme="row.status === 'Active' ? 'green' : 'gray'" variant="subtle" :label="row.status" />
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <Button size="sm" variant="ghost" icon-left="lucide-external-link" label="Desk" :href="`/app/nudg-inbox/${encodeURIComponent(row.name)}`" />
            <Button size="sm" variant="subtle" label="Copy Script" icon-left="lucide-copy" @click="copySnippet(row.website_token)" />
            <Button size="sm" variant="ghost" label="Edit" @click="openEdit(row)" />
          </div>
        </div>
        <pre class="overflow-x-auto rounded-lg bg-surface-gray-1 p-3 text-xs text-ink-gray-8">{{ snippetFor(row.website_token) }}</pre>

        <div class="border-t border-outline-gray-1 pt-2">
          <Button
            size="sm"
            variant="ghost"
            :icon-right="identityOpen[row.name] ? 'lucide-chevron-up' : 'lucide-chevron-down'"
            label="Logged-In User Identity (Optional setUser + HMAC)"
            @click="identityOpen[row.name] = !identityOpen[row.name]"
          />
          <div v-if="identityOpen[row.name]" class="mt-2 space-y-2.5 rounded-lg bg-surface-gray-1 p-3 text-xs text-ink-gray-7">
            <p>
              If your website has logged-in users, call <code class="font-mono">window.nudgSDK.setUser(...)</code> to skip the Name &amp; Email prompt.
              To prevent impersonation, sign <code class="font-mono">user.id</code> on your server using this inbox's HMAC secret.
            </p>
            <div class="flex flex-wrap items-center gap-2">
              <Button
                v-if="!hmacSecrets[row.name]"
                size="sm"
                variant="subtle"
                icon-left="lucide-key-round"
                label="Reveal HMAC Secret"
                @click="revealHmacSecret(row.name)"
              />
              <template v-else>
                <code class="rounded bg-surface-white px-2 py-1 font-mono text-ink-gray-9 border border-outline-gray-2">{{ hmacSecrets[row.name] }}</code>
                <Button
                  size="sm"
                  variant="subtle"
                  icon-left="lucide-copy"
                  label="Copy Secret"
                  @click="copyText(hmacSecrets[row.name], 'HMAC Secret')"
                />
              </template>
              <Button
                size="sm"
                variant="subtle"
                icon-left="lucide-copy"
                label="Copy setUser Snippet"
                @click="copyText(setUserSnippet(), 'setUser snippet')"
              />
            </div>
            <pre class="overflow-x-auto rounded bg-surface-white p-2.5 text-[11px] text-ink-gray-8 border border-outline-gray-2">{{ setUserSnippet() }}</pre>
          </div>
        </div>
      </div>
    </div>

    <Dialog v-model="dialogOpen" :title="form.name ? 'Edit Web Widget' : 'New Web Widget'">
      <div class="space-y-5">
        <div class="grid gap-3 sm:grid-cols-[minmax(0,1fr)_9rem]">
          <FormControl v-model="form.inbox_name" label="Inbox name" placeholder="Website Support" required />
          <FormControl
            v-model="form.status"
            type="select"
            label="Status"
            :options="[{ label: 'Active', value: 'Active' }, { label: 'Disabled', value: 'Disabled' }]"
          />
        </div>
        <FormControl v-model="form.welcome_title" label="Welcome title" placeholder="Chat with us" />
        <FormControl v-model="form.welcome_tagline" label="Welcome message" />
        <div class="flex items-center gap-3">
          <label for="widget-color" class="text-sm font-medium text-ink-gray-7">Widget color</label>
          <input id="widget-color" v-model="form.widget_color" type="color" class="h-7 w-12 cursor-pointer rounded border border-outline-gray-3 bg-surface-base p-0.5" />
        </div>
        <FormControl
          v-model="form.allowed_domains"
          type="textarea"
          label="Allowed domains"
          description="Optional. Enter one website domain per line."
          placeholder="example.com"
          :rows="2"
        />

        <div class="space-y-2 border-t border-outline-gray-2 pt-4">
          <FormControl
            v-if="capabilities.whatsapp || form.whatsapp_fallback_account"
            v-model="form.whatsapp_fallback_account"
            type="select"
            label="Continue on WhatsApp"
            :disabled="loadingAccounts"
            :options="whatsappOptions"
            :error="accountError || undefined"
          />
          <p v-if="capabilities.whatsapp && !loadingAccounts && !whatsappAccounts.length && !accountError" class="text-sm text-ink-gray-6">
            Choose a connected WhatsApp number with a display phone number in this company.
          </p>
          <template v-else-if="!capabilities.whatsapp && !form.whatsapp_fallback_account">
            <p class="text-sm font-medium text-ink-gray-8">Continue on WhatsApp</p>
            <Button route="/integrations?tab=whatsapp" label="Connect a WhatsApp number" variant="subtle" size="sm" @click="dialogOpen = false" />
          </template>
          <p class="text-sm text-ink-gray-6">
            Visitors open WhatsApp and send a prefilled “Hi”. Keyword rules on the chosen number can reply. Website chat history stays in the website inbox.
          </p>
        </div>

        <div class="grid gap-3 border-t border-outline-gray-2 pt-4">
          <Checkbox v-model="form.pre_chat_enabled" label="Ask for name and email before chat" />
          <Checkbox
            v-model="form.auto_embed_on_site"
            label="Show the widget on this Frappe site's public pages"
            description="Leave off when installing the script on a specific website page."
          />
        </div>
      </div>
      <template #actions>
        <div class="flex w-full flex-wrap justify-end gap-2">
          <Button label="Cancel" @click="dialogOpen = false" />
          <Button variant="solid" theme="green" :loading="saving" label="Save widget" @click="save" />
        </div>
      </template>
    </Dialog>
  </div>
</template>
