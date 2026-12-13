<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Alert, Badge, Button, Checkbox, Dialog, FormControl, ItemListRow, Select, call, dialog, toast } from 'frappe-ui'
import { workspaceChannels, type WorkspaceChannel } from '@/stores/channels'
import { errorText } from '@/utils/errors'

type Action = 'Lead' | 'Issue' | 'Lead and Issue'
interface ChannelLink {
  channel_doctype: 'WA Account' | 'Nudg Inbox'
  channel_name: string
  record_action: Action
}
interface Site {
  name: string
  site_name: string
  site_url: string
  status: string
  has_api_key?: boolean
  has_hidden_channels?: boolean
  channels: ChannelLink[]
}

const props = defineProps<{ focusChannel?: string; focusType?: string }>()
const sites = ref<Site[]>([])
const loading = ref(false)
const saving = ref(false)
const open = ref(false)
const error = ref('')
const form = ref(emptyForm())
function inFocus(link: ChannelLink) {
  return link.channel_name === props.focusChannel && (
    !props.focusType || (link.channel_doctype === 'WA Account' ? 'whatsapp' : 'web_widget') === props.focusType
  )
}
const show = computed(() => props.focusChannel
  ? sites.value.filter((site) => site.channels.some(inFocus))
  : sites.value,
)

function emptyForm() {
  return { name: '', site_name: '', site_url: '', api_key: '', api_secret: '', channels: [] as ChannelLink[] }
}

function toLink(channel: WorkspaceChannel): ChannelLink {
  return {
    channel_doctype: channel.channel_type === 'whatsapp' ? 'WA Account' : 'Nudg Inbox',
    channel_name: channel.id,
    record_action: channel.channel_type === 'whatsapp' ? 'Lead' : 'Issue',
  }
}

function getLink(channel: WorkspaceChannel) {
  const target = toLink(channel)
  return form.value.channels.find((row) => row.channel_doctype === target.channel_doctype && row.channel_name === target.channel_name)
}

function assignChannel(channel: WorkspaceChannel, checked: boolean | 0 | 1 | undefined) {
  const previous = getLink(channel)
  if (checked && !previous) form.value.channels.push(toLink(channel))
  if (!checked && previous) form.value.channels = form.value.channels.filter((row) => row !== previous)
}

function edit(site?: Site) {
  form.value = emptyForm()
  error.value = ''
  if (site) {
    Object.assign(form.value, {
      name: site.name, site_name: site.site_name, site_url: site.site_url,
      channels: site.channels.map((row) => ({ ...row })),
    })
  } else {
    const initial = workspaceChannels.value.find((channel) => inFocus(toLink(channel)))
    if (initial) form.value.channels.push(toLink(initial))
  }
  open.value = true
}

async function load() {
  error.value = ''
  loading.value = true
  try {
    sites.value = await call<Site[]>('nudg.widget_api.list_external_sites')
  } catch (caught) {
    error.value = errorText(caught, 'Could not load external site add-ons.')
  } finally {
    loading.value = false
  }
}

async function save() {
  if (saving.value || !form.value.channels.length || !form.value.site_name.trim() || !form.value.site_url.trim()) return
  saving.value = true
  error.value = ''
  const current = sites.value.find((site) => site.name === form.value.name)
  try {
    await call('nudg.widget_api.save_external_site', {
      ...form.value,
      name: form.value.name || undefined,
      api_key: form.value.api_key.trim() || undefined,
      api_secret: form.value.api_secret || undefined,
      status: current?.status === 'Disabled' ? 'Disabled' :
        current?.status === 'Connected' || (form.value.api_secret && (form.value.api_key || current?.has_api_key))
          ? 'Connected' : 'Pending',
    })
    open.value = false
    await load()
    toast.success('External site links saved.')
  } catch (caught) {
    error.value = errorText(caught, 'Could not save channel links.')
  } finally {
    saving.value = false
  }
}

function remove(site: Site) {
  dialog.danger({
    title: 'Remove external site?',
    message: `Remove ${site.site_name} from its linked channels?`,
    onConfirm: async () => {
      try {
        await call('nudg.widget_api.delete_external_site', { name: site.name })
        await load()
      } catch (caught) {
        toast.error(errorText(caught, 'Could not remove the external site.'))
      }
    },
  })
}

const recordOptions = ref([
  { label: 'Create leads', value: 'Lead' },
  { label: 'Create support tickets', value: 'Issue' },
  { label: 'Create leads or support tickets', value: 'Lead and Issue' },
])

onMounted(load)
</script>

<template>
  <section class="space-y-4">
    <div class="flex flex-wrap items-start justify-between gap-3">
      <div>
        <h2 class="text-lg font-semibold text-ink-gray-9">External site add-ons</h2>
        <p class="mt-1 text-sm text-ink-gray-6">Link a Frappe or ERPNext site to one or more channels.</p>
      </div>
      <Button variant="solid" theme="green" icon-left="lucide-plus" label="Link external site" :disabled="loading || !workspaceChannels.length" @click="edit()" />
    </div>

    <Alert v-if="error && !open" theme="red" :title="error" />
    <Alert v-else-if="!loading && !workspaceChannels.length" theme="gray" title="Add a channel first" description="An external site must be linked to a customer channel." />
    <p v-else-if="loading" class="text-sm text-ink-gray-6" role="status">Loading external sites…</p>
    <p v-else-if="!show.length" class="text-sm text-ink-gray-6">No external sites linked.</p>

    <div v-for="site in show" :key="site.name" class="rounded-4 border border-outline-gray-2 p-3">
      <div class="flex flex-wrap items-start justify-between gap-2">
        <div class="min-w-0">
          <h3 class="break-words text-base font-semibold">{{ site.site_name }}</h3>
          <p class="break-all text-xs text-ink-gray-6">{{ site.site_url }}</p>
        </div>
        <Badge :theme="site.status === 'Connected' ? 'green' : 'gray'" :label="site.status" />
      </div>
      <div class="mt-3 divide-y divide-outline-gray-1">
        <ItemListRow v-for="link in site.channels" :key="`${link.channel_doctype}:${link.channel_name}`">
          <span class="break-words">{{ workspaceChannels.find((channel) => toLink(channel).channel_doctype === link.channel_doctype && channel.id === link.channel_name)?.label || link.channel_name }}</span>
          <template #suffix><Badge :label="recordOptions.find((option) => option.value === link.record_action)?.label || link.record_action" /></template>
        </ItemListRow>
      </div>
      <div class="mt-3 flex flex-wrap gap-2">
        <Button variant="subtle" label="Edit links" :disabled="site.has_hidden_channels" @click="edit(site)" />
        <Button variant="ghost" theme="red" label="Remove" :disabled="site.has_hidden_channels" @click="remove(site)" />
      </div>
    </div>

    <Dialog v-model="open" :title="form.name ? 'Edit external site links' : 'Link an external site'" size="xl">
      <form class="space-y-4" @submit.prevent="save">
        <Alert v-if="error" theme="red" :title="error" />
        <FormControl v-model="form.site_name" label="Site name" :disabled="Boolean(form.name)" required />
        <FormControl v-model="form.site_url" label="Site URL" placeholder="https://erp.example.com" required />
        <div class="grid gap-3 sm:grid-cols-2">
          <FormControl v-model="form.api_key" label="API key" :placeholder="form.name ? 'Leave blank to keep' : undefined" />
          <FormControl v-model="form.api_secret" type="password" label="API secret" :placeholder="form.name ? 'Leave blank to keep' : undefined" />
        </div>
        <fieldset class="space-y-2">
          <legend class="pb-2 text-sm font-medium">Linked channels</legend>
          <div v-for="channel in workspaceChannels" :key="`${channel.channel_type}:${channel.id}`" class="rounded-4 border border-outline-gray-2 p-2">
            <Checkbox
              :model-value="Boolean(getLink(channel))" :label="channel.label"
              :description="channel.channel_type === 'whatsapp' ? 'WhatsApp Business' : 'Website Live Chat'"
              @update:model-value="(checked) => assignChannel(channel, checked)"
            />
            <Select
              v-for="link in form.channels.filter((row) => row === getLink(channel))"
              :key="link.channel_name" v-model="link.record_action" label="Record action"
              :options="recordOptions" class="mt-2"
            />
          </div>
        </fieldset>
      </form>
      <template #actions>
        <Button label="Cancel" @click="open = false" />
        <Button variant="solid" theme="green" :loading="saving" :disabled="!form.channels.length || !form.site_name.trim() || !form.site_url.trim()" label="Save links" @click="save" />
      </template>
    </Dialog>
  </section>
</template>
