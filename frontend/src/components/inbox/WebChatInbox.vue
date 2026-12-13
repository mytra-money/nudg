<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { Avatar, Badge, Button, Dropdown, Select, TextInput, call, toast } from 'frappe-ui'
import { offDeskEvent, onDeskEvent } from '@/socket'
import { errorText } from '@/utils/errors'

const props = defineProps<{
  conversationName?: string | null
}>()
const emit = defineEmits<{ back: [] }>()

function errMsg(err: unknown): string {
  return errorText(err, 'Something went wrong.')
}

interface WebConversation {
  name: string
  inbox: string
  inbox_name?: string
  contact: string
  contact_name: string
  contact_email?: string
  status: 'Open' | 'Pending' | 'Snoozed' | 'Resolved'
  last_message_at?: string
  unread_count?: number
  csat_rating?: number
  linked_doctype?: string
  linked_document?: string
}

interface WebMessage {
  name: string
  content: string
  sent_or_received: 'Received' | 'Sent'
  sender_full_name: string
  creation: string
}

const statusFilter = ref<'all' | 'Open' | 'Pending' | 'Snoozed' | 'Resolved'>('Open')
const conversations = ref<WebConversation[]>([])
const selected = ref<string>('')
const thread = ref<{ conversation: WebConversation; contact: Record<string, any>; messages: WebMessage[]; record_actions?: string[] } | null>(null)
const replyText = ref('')
const sending = ref(false)
const loading = ref(true)

const statusOptions = [
  { value: 'all', label: 'All' },
  { value: 'Open', label: 'Open' },
  { value: 'Pending', label: 'Pending' },
  { value: 'Snoozed', label: 'Snoozed' },
  { value: 'Resolved', label: 'Resolved' },
]

async function createCrmRecord(targetDoctype: 'Lead' | 'Issue') {
  if (!selected.value) return
  try {
    const res = await call<{ linked_doctype: string; linked_document: string }>(
      'nudg.widget_api.create_linked_record',
      { conversation: selected.value, target_doctype: targetDoctype },
    )
    if (thread.value && res) {
      thread.value.conversation.linked_doctype = res.linked_doctype
      thread.value.conversation.linked_document = res.linked_document
    }
    toast.success(`${targetDoctype} ${res?.linked_document || ''} created.`)
  } catch (err) {
    toast.error(errMsg(err))
  }
}

const crmActionOptions = computed(() => (thread.value?.record_actions || []).map((target) => ({
  label: target === 'Lead' ? 'Create lead' : 'Create support ticket',
  onClick: () => void createCrmRecord(target === 'Lead' ? 'Lead' : 'Issue'),
})))

const activeConv = computed(() => thread.value?.conversation)

async function loadList(silent = false) {
  if (!silent) loading.value = true
  try {
    const rows =
      (await call<WebConversation[]>('nudg.widget_api.list_widget_conversations', { status: statusFilter.value })) || []
    if (!silent || JSON.stringify(rows) !== JSON.stringify(conversations.value)) conversations.value = rows
  } catch (err) {
    if (!silent) toast.error(errMsg(err))
  } finally {
    loading.value = false
  }
}

/** What the agent can see change: new messages, notes, status. Equal means nothing to redraw. */
function threadSignature(data: typeof thread.value): string {
  if (!data) return ''
  const messages = data.messages || []
  const last = messages[messages.length - 1]
  return [
    messages.length,
    last?.name || '',
    data.conversation?.status || '',
    (data as { notes?: unknown[] }).notes?.length || 0,
    data.conversation?.linked_document || '',
  ].join('|')
}

function nearBottom(): boolean {
  const box = threadBox.value
  if (!box) return true
  return box.scrollHeight - box.scrollTop - box.clientHeight < 80
}

let threadRequest = 0
let refreshing = false
async function openThread(name: string, silent = false) {
  if (silent && refreshing) return
  const request = ++threadRequest
  const switching = selected.value !== name
  if (switching) thread.value = null
  selected.value = name
  if (silent) refreshing = true
  try {
    const data = await call<typeof thread.value>('nudg.widget_api.get_widget_thread', { conversation: name })
    if (request !== threadRequest) return
    const unchanged = !switching && threadSignature(data) === threadSignature(thread.value)
    const stayAtBottom = switching || nearBottom()
    const row = conversations.value.find((c) => c.name === name)
    const hadUnread = Boolean(row?.unread_count)
    if (!unchanged) thread.value = data
    if (row) row.unread_count = 0
    // Tell the shell only when something it shows (the unread badges) has changed.
    if (!silent || hadUnread) window.dispatchEvent(new CustomEvent('nudg:channels-updated'))
    if (!unchanged && stayAtBottom) scrollBottom()
  } catch (err) {
    if (request !== threadRequest) return
    if (!silent) {
      thread.value = null
      toast.error(errMsg(err))
    }
  } finally {
    if (silent) refreshing = false
  }
}

async function sendReply() {
  const body = replyText.value.trim()
  if (!body || !selected.value) return
  sending.value = true
  try {
    const res = await call<{ message: WebMessage }>('nudg.widget_api.send_widget_reply', {
      conversation: selected.value,
      body,
    })
    replyText.value = ''
    if (thread.value && res?.message) {
      thread.value.messages.push(res.message)
    }
  } catch (err) {
    toast.error(errMsg(err))
  } finally {
    sending.value = false
  }
}

async function changeStatus(status: unknown) {
  const next = String(status || '')
  if (!selected.value || !next) return
  try {
    await call('nudg.widget_api.update_widget_conversation_status', {
      conversation: selected.value,
      status: next,
    })
    if (thread.value) thread.value.conversation.status = next as WebConversation['status']
    await loadList()
  } catch (err) {
    toast.error(errMsg(err))
  }
}

const threadBox = ref<HTMLElement | null>(null)
let timer: ReturnType<typeof setInterval> | undefined

function scrollBottom() {
  setTimeout(() => {
    if (threadBox.value) threadBox.value.scrollTop = threadBox.value.scrollHeight
  }, 20)
}

function formatTime(raw?: string) {
  if (!raw) return ''
  const dt = new Date(raw.replace(' ', 'T'))
  return Number.isNaN(dt.getTime()) ? '' : dt.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
}

function onInboxEvent(payload: unknown) {
  const event = payload as { channel?: string; conversation?: string } | null
  if (event?.channel !== 'web_widget') return
  if (!props.conversationName) void loadList(true)
  if (event.conversation && event.conversation === selected.value) void openThread(selected.value, true)
}

onMounted(() => {
  if (props.conversationName) {
    void openThread(props.conversationName)
  } else {
    void loadList()
  }
  onDeskEvent('nudg_inbox', onInboxEvent)
  // Live events do the real work. This is only a safety net for a dropped connection,
  // so it runs quietly, never while the tab is hidden, and never redraws an unchanged chat.
  timer = setInterval(() => {
    if (document.hidden) return
    if (!props.conversationName) void loadList(true)
    if (selected.value) void openThread(selected.value, true)
  }, 10000)
})

watch(
  () => props.conversationName,
  (next) => {
    if (next) void openThread(next)
  },
)

onUnmounted(() => {
  threadRequest++
  offDeskEvent('nudg_inbox', onInboxEvent)
  if (timer) clearInterval(timer)
})
</script>

<template>
  <div class="flex h-full min-w-0 flex-1 overflow-hidden bg-surface-gray-1">
    <aside v-if="!props.conversationName" class="w-80 shrink-0 border-r border-outline-gray-2 bg-surface-base flex flex-col">
      <div class="border-b border-outline-gray-2 p-3">
        <Select v-model="statusFilter" :options="statusOptions" @update:modelValue="() => loadList()" />
      </div>
      <div class="flex-1 overflow-y-auto divide-y divide-outline-gray-1">
        <div v-if="loading && !conversations.length" class="p-4 text-sm text-ink-gray-5">Loading...</div>
        <div v-else-if="!conversations.length" class="p-6 text-center text-sm text-ink-gray-5">
          No website conversations yet.
        </div>
        <button
          v-for="row in conversations"
          :key="row.name"
          type="button"
          class="w-full px-3.5 py-3 text-left hover:bg-surface-gray-1 transition"
          :class="selected === row.name ? 'bg-surface-gray-1' : ''"
          @click="openThread(row.name)"
        >
          <div class="flex items-center justify-between gap-2">
            <span class="truncate text-sm font-medium text-ink-gray-9">{{ row.contact_name }}</span>
            <Badge
              :theme="row.status === 'Open' ? 'green' : row.status === 'Resolved' ? 'gray' : 'amber'"
              variant="subtle"
              :label="row.status"
            />
          </div>
          <div class="mt-1 flex items-center justify-between text-xs text-ink-gray-5">
            <span class="truncate">{{ row.inbox_name || 'Web Widget' }}</span>
            <span v-if="row.unread_count" class="rounded-full bg-surface-green-7 px-1.5 py-0.5 text-[10px] font-semibold text-white">
              {{ row.unread_count }}
            </span>
          </div>
        </button>
      </div>
    </aside>

    <main class="flex flex-1 flex-col min-w-0">
      <div v-if="!thread" class="grid flex-1 place-content-center justify-items-center gap-3 text-sm text-ink-gray-5">
        <Button v-if="props.conversationName" variant="ghost" icon-left="lucide-arrow-left" label="Back to Inbox" class="md:hidden" @click="emit('back')" />
        <span>{{ props.conversationName ? 'Website conversation' : 'Select a website conversation to view and reply.' }}</span>
      </div>
      <template v-else>
        <header class="flex flex-wrap items-center justify-between gap-2 border-b border-outline-gray-2 bg-surface-base px-3 py-2">
          <div class="flex items-center gap-3 min-w-0">
            <Button v-if="props.conversationName" variant="ghost" icon="lucide-arrow-left" class="md:hidden" aria-label="Back to Inbox" @click="emit('back')" />
            <Avatar :label="thread.contact.first_name || 'Visitor'" size="lg" />
            <div class="min-w-0">
              <div class="truncate font-semibold text-ink-gray-9">{{ thread.contact.first_name || 'Visitor' }}</div>
              <div class="truncate text-xs text-ink-gray-5">
                Website chat · {{ thread.conversation.inbox_name || 'Support' }}<br />
                {{ [thread.contact.email_id, thread.contact.mobile_no, thread.contact.nudg_identifier].filter(Boolean).join(' · ') || 'Anonymous visitor' }}
              </div>
            </div>
          </div>
          <div class="flex min-w-0 flex-wrap items-center gap-2">
            <Badge
              v-if="activeConv?.linked_document"
              theme="blue"
              variant="subtle"
              :label="`${activeConv.linked_doctype}: ${activeConv.linked_document}`"
            />
            <Dropdown v-if="crmActionOptions.length" :options="crmActionOptions">
              <Button size="sm" variant="subtle" icon-left="lucide-plus" label="Create" />
            </Dropdown>
            <Badge v-if="activeConv?.csat_rating" theme="green" variant="subtle" :label="`CSAT: ${activeConv.csat_rating}/5`" />
            <Select
              :modelValue="activeConv?.status"
              :options="statusOptions.filter((o) => o.value !== 'all')"
              @update:modelValue="changeStatus"
            />
          </div>
        </header>

        <div ref="threadBox" class="flex-1 overflow-y-auto p-4 space-y-3">
          <div
            v-for="m in thread.messages"
            :key="m.name"
            data-testid="web-message"
            class="flex flex-col max-w-lg"
            :class="m.sent_or_received === 'Sent' ? 'ml-auto items-end' : 'items-start'"
          >
            <span class="mb-1 text-[11px] text-ink-gray-5">
              {{ m.sender_full_name || (m.sent_or_received === 'Sent' ? 'Agent' : 'Visitor') }}
              <template v-if="formatTime(m.creation)"> · {{ formatTime(m.creation) }}</template>
            </span>
            <div
              class="rounded-xl px-3.5 py-2 text-sm shadow-xs"
              :class="m.sent_or_received === 'Sent' ? 'bg-surface-green-7 text-white' : 'bg-surface-base border border-outline-gray-2 text-ink-gray-9'"
            >
              {{ m.content }}
            </div>
          </div>
        </div>

        <form class="flex items-center gap-2 border-t border-outline-gray-2 bg-surface-base p-3" @submit.prevent="sendReply">
          <TextInput
            v-model="replyText"
            type="text"
            placeholder="Reply to website visitor..."
            class="flex-1"
          />
          <Button type="submit" variant="solid" theme="green" icon-left="lucide-send" :loading="sending" label="Send" />
        </form>
      </template>
    </main>
  </div>
</template>
