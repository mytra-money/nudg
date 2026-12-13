<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Button, Dialog, Dropdown, FormControl, Select, TextInput, call, toast } from 'frappe-ui'
import { MessageInput, MessageList } from '@whatsapp/ui/components/Messages'
import type { ReactPayload, WhatsAppMessage } from '@whatsapp/ui/components/Messages'
import DeskTemplatePreview from '@/components/DeskTemplatePreview.vue'
import ProfileDetails from '@/components/ProfileDetails.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import BotHandoffBanner from '@/components/inbox/BotHandoffBanner.vue'
import CannedReplyPicker from '@/components/inbox/CannedReplyPicker.vue'
import ChatHeader from '@/components/inbox/ChatHeader.vue'
import ConversationList from '@/components/inbox/ConversationList.vue'
import WebChatInbox from '@/components/inbox/WebChatInbox.vue'
import {
  CONVERSATION_STATUS_FILTERS,
  conversationStatusAt,
  conversationStatusOf,
} from '@/utils/conversationStatus'
import { useDeskComposer } from '@/composables/useComposer'
import { applyQuickReplyDraft, slashCommand } from '@/utils/cannedReply'
import { displayTitle } from '@/utils/titles'
import { previewText, serviceWindow } from '@/utils/format'
import { errorText } from '@/utils/errors'
import { capabilities, channelsLoaded, workspaceChannels } from '@/stores/channels'
import { isManager, useDesk } from '@/stores/desk'
import { offDeskEvent, onDeskEvent, onResync } from '@/socket'
import {
  assignConversation,
  listAssignableUsers,
  listCatalogItems,
  listQuickReplies,
  sendCatalogProduct,
  unassignConversation,
  useQuickReply,
} from '@/services/catalogApi'
import { fetchDirectoryAccess, saveDirectoryProfile } from '@/services/directoryApi'
import { bootDirectoryAccess } from '@/utils/directoryAccess'
import { initialCreateAccount, labelForAccount } from '@/utils/accountSelection'
import { sessionUser as readSessionUser, userLabel } from '@/utils/frappeSession'
import type { Conversation, ConversationNote, Inbox, Template } from '@/types'

const desk = useDesk()
const route = useRoute()
const router = useRouter()
const composer = useDeskComposer()
const channelFilter = computed(() =>
  route.query.channel === 'web_widget' || route.query.channel === 'whatsapp' ? route.query.channel : 'all',
)
const channelIdFilter = computed(() => typeof route.query.id === 'string' ? route.query.id : '')
const availableSources = computed(() => [
  ...(capabilities.value.whatsapp ? [{ value: 'whatsapp', label: 'WhatsApp Business' }] : []),
  ...(capabilities.value.web_widget ? [{ value: 'web_widget', label: 'Website Live Chat' }] : []),
])
const channelFilterOptions = computed(() => [
  { label: 'All channels', onClick: () => void router.push('/conversations') },
  ...availableSources.value.map((channel) => ({
    label: channel.label,
    onClick: () => void router.push({ path: '/conversations', query: { channel: channel.value } }),
  })),
  ...workspaceChannels.value.map((channel) => ({
    label: `${channel.channel_type === 'whatsapp' ? 'WhatsApp' : 'Website chat'} · ${channel.label}`,
    icon: channel.icon,
    onClick: () => void router.push({ path: '/conversations', query: { channel: channel.channel_type, id: channel.id } }),
  })),
])
const channelFilterLabel = computed(() => {
  const selected = workspaceChannels.value.find((channel) =>
    channel.channel_type === channelFilter.value && channel.id === channelIdFilter.value,
  )
  return selected?.label || availableSources.value.find((source) => source.value === channelFilter.value)?.label || 'All channels'
})
const selectedWebConv = ref<string | null>(null)
const waConversations = ref<Inbox | null>(null)
interface WebConversationRow {
  name: string
  inbox: string
  inbox_name?: string
  contact_name?: string
  contact_email?: string
  contact_phone?: string
  status: string
  last_message_at?: string
  last_message_preview?: string
  last_message_direction?: string
  unread_count?: number
}
const webConversations = ref<WebConversationRow[]>([])
const waHasMore = ref(false)
const webHasMore = ref(false)
const loadingChannels = ref(false)
const inboxErrors = ref<string[]>([])
const pageSize = 30
let waOffset = 0
let webOffset = 0
let listRequest = 0
let selectionRequest = 0
const query = ref('')
const filter = ref<'all' | ReturnType<typeof conversationStatusOf>>('all')
const assignFilter = ref('all')
const filterUsers = ref<Array<{ value: string; label: string }>>([])

const details = ref(false)
const CONTACT_KEY = 'nudg.contact_sidebar'
const contactOpen = ref(typeof localStorage !== 'undefined' ? localStorage.getItem(CONTACT_KEY) !== '0' : true)
watch(contactOpen, (value) => {
  try {
    localStorage.setItem(CONTACT_KEY, value ? '1' : '0')
  } catch {
    /* ignore quota / private mode */
  }
})
const chatSearchOpen = ref(false)
const chatQuery = ref('')
const matchCursor = ref(0)
const desktopProfile = ref<{ openAssign: () => void } | null>(null)
const drawerProfile = ref<{ openAssign: () => void } | null>(null)
const templateOpen = ref(false)
const templateQuery = ref('')
const templateTypeFilter = ref<'all' | 'Utility' | 'Marketing'>('all')

const pickerManual = ref(false)
const pickerQuery = ref('')
const quickLoading = ref(false)
const quickReplies = ref<any[]>([])
const pickerRef = ref<InstanceType<typeof CannedReplyPicker> | null>(null)
const composerRoot = ref<HTMLElement | null>(null)
const notesOpen = ref(false)
const noteText = ref('')
const savingNote = ref(false)
const notes = computed<ConversationNote[]>(() => desk.thread.value?.notes || [])
const presenceLabel = computed(() => {
  const id = desk.profile.value
  if (!id) return ''
  const rows = desk.presence.value[id] || []
  const typing = rows.filter((row) => row.typing).map((row) => row.name)
  const viewing = rows.filter((row) => row.viewing && !row.typing).map((row) => row.name)
  if (typing.length) return `${typing.join(', ')} ${typing.length === 1 ? 'is' : 'are'} typing`
  if (viewing.length) return `${viewing.join(', ')} ${viewing.length === 1 ? 'is viewing' : 'are viewing'} this conversation`
  return ''
})

async function saveNote() {
  const text = noteText.value.trim()
  if (!text || !desk.profile.value || desk.mode.value !== 'live') return
  savingNote.value = true
  try {
    const result = await call<{ notes: ConversationNote[] }>('nudg.desk_api.add_conversation_note', {
      profile: desk.profile.value,
      note_text: text,
    })
    noteText.value = ''
    desk.setThreadNotes(result.notes || [])
  } catch (caught) {
    toast.error(errorText(caught))
  } finally {
    savingNote.value = false
  }
}

const catalogOpen = ref(false)
const catalogQuery = ref('')
const catalogLoading = ref(false)
const catalogSending = ref(false)
const catalogSendingItem = ref('')
const catalogError = ref('')
const catalogItems = ref<any[]>([])

const assignUser = ref('')
const directoryAccess = ref(bootDirectoryAccess())
const canCreateProfile = computed(() => {
  if (!window.csrf_token) return true
  return Boolean(directoryAccess.value?.profile.create)
})
const newProfileOpen = ref(false)
const newProfileSaving = ref(false)
const newProfile = ref({
  profile_name: '',
  phone_number: '',
  whatsapp_account: '',
})
const currentAccount = computed(() => {
  const selected = desk.account.value
  return selected && selected !== 'all' ? selected : ''
})
const newProfileAccountOptions = computed(() =>
  (desk.inbox.value?.accounts || []).map((row) => ({
    label: row.account_name || row.name,
    value: row.name,
    description: row.is_default ? 'Default' : row.status,
  })),
)
const picked = ref<Template | null>(null)
const scroller = ref<HTMLElement | null>(null)
const sessionUser = readSessionUser()
const now = ref(Date.now())
let clock = 0
let stopResync: (() => void) | undefined
function inboxChanged(payload: unknown) {
  if (!payload || typeof payload !== 'object') return
  const event = payload as { channel?: string; conversation?: string; unread_count?: number }
  if (event.channel === 'web_widget' && event.conversation && event.unread_count === 0) {
    webConversations.value = webConversations.value.map((row) =>
      row.name === event.conversation ? { ...row, unread_count: 0 } : row,
    )
    return
  }
  void refreshFirstPage()
}

onMounted(() => {
  onDeskEvent('nudg_inbox', inboxChanged)
  // Only keeps "5m ago" style labels current. Data arrives over the socket.
  clock = window.setInterval(() => {
    now.value = Date.now()
  }, 30000)
  stopResync = onResync(() => void refreshFirstPage())
  if (window.csrf_token) {
    void fetchDirectoryAccess()
      .then((row) => {
        if (row?.profile) directoryAccess.value = row
      })
      .catch(() => {
        /* keep the boot permissions */
      })
  }
})
watch(() => [channelFilter.value, desk.account.value] as const, async ([channel, account]) => {
  filterUsers.value = []
  if (channel !== 'whatsapp' || !capabilities.value.whatsapp) return
  const rows = await listAssignableUsers('', account || undefined).catch(() => [])
  if (channelFilter.value === 'whatsapp' && desk.account.value === account) filterUsers.value = rows
}, { immediate: true })

watch(() => [
  channelFilter.value, channelIdFilter.value, capabilities.value.whatsapp, capabilities.value.web_widget,
  workspaceChannels.value.map((channel) => `${channel.channel_type}:${channel.id}`).join('|'),
] as const, (next, previous) => {
  if (previous && next.slice(0, 2).some((value, index) => value !== previous[index])) {
    selectionRequest++
    selectedWebConv.value = null
    void desk.openProfile(null)
    filter.value = 'all'
    assignFilter.value = 'all'
  }
  if (desk.thread.value?.profile.whatsapp_account && channelsLoaded.value && window.csrf_token &&
      !workspaceChannels.value.some((item) => item.channel_type === 'whatsapp' && item.id === desk.thread.value?.profile.whatsapp_account)) {
    void desk.openProfile(null)
  }
  if (selectedWebConv.value && !workspaceChannels.value.some((channel) =>
    channel.channel_type === 'web_widget' && channel.id === webConversations.value.find((row) => row.name === selectedWebConv.value)?.inbox,
  )) selectedWebConv.value = null
  void loadChannels(false, true)
}, { immediate: true })
onUnmounted(() => {
  listRequest++
  selectionRequest++
  offDeskEvent('nudg_inbox', inboxChanged)
  window.clearInterval(clock)
  stopResync?.()
  document.removeEventListener('pointerdown', onQuickReplyPointerDown, true)
})

function rowStatus(row: Conversation) {
  return conversationStatusAt(row, now.value)
}

const filterOptions = computed(() => CONVERSATION_STATUS_FILTERS.filter((row) =>
  channelFilter.value === 'whatsapp' || !['window_open', 'template_only', 'failed'].includes(row.value),
).map((row) => ({
  label: row.label,
  value: row.value,
})))

const mobileComposerActions = computed(() => [
  {
    label: 'Send template',
    icon: 'lucide-layout-template',
    onClick: () => {
      templateOpen.value = true
    },
  },
  {
    label: 'Send catalog product',
    icon: 'lucide-shopping-bag',
    onClick: () => {
      void openCatalog()
    },
  },
])

function applyInboxTab(tab: string) {
  if (tab === 'window_open' || tab === 'unassigned') {
    if (channelFilter.value !== 'whatsapp') return
  }
  if (tab === 'all' || tab === 'needs_reply' || tab === 'window_open' || tab === 'unassigned') {
    selectQuickTab(tab)
  }
}

watch(
  () => route.query.tab,
  (tab) => applyInboxTab(String(tab || '')),
  { immediate: true },
)

function selectQuickTab(tab: 'all' | 'needs_reply' | 'window_open' | 'unassigned') {
  if (tab === 'all') {
    filter.value = 'all'
    assignFilter.value = 'all'
  } else if (tab === 'needs_reply') {
    filter.value = 'needs_reply'
    assignFilter.value = 'all'
  } else if (tab === 'window_open') {
    filter.value = 'window_open'
    assignFilter.value = 'all'
  } else if (tab === 'unassigned') {
    filter.value = 'all'
    assignFilter.value = 'unassigned'
  }
}

function assigneesOf(row: { assignment?: { assignee?: string | null; assignees?: string[]; assignment_status?: string } | null }) {
  const listed = (row.assignment?.assignees || []).filter((person): person is string => Boolean(person))
  if (listed.length) return listed
  const one = row.assignment?.assignee
  if (!one || row.assignment?.assignment_status === 'Unassigned') return []
  return [one]
}

const assignOptions = computed(() => [
  { label: 'Anyone', value: 'all' },
  { label: 'Assigned to me', value: 'mine' },
  { label: 'Unassigned', value: 'unassigned' },
  ...filterUsers.value
    .filter((row) => row.value && row.value !== sessionUser)
    .map((row) => ({ label: row.label || row.value, value: row.value })),
])

// Live counts for quick chips
function unreadCount(row: Conversation) {
  return Math.max(0, Number(row.unread_count || 0))
}

function refreshFirstPage() {
  if (waOffset <= pageSize && webOffset <= pageSize && !loadingChannels.value) {
    return loadChannels()
  }
}

async function loadChannels(more = false, reset = false) {
  if (!window.csrf_token || (loadingChannels.value && !reset)) return
  const request = ++listRequest
  const channel = channelFilter.value
  const id = channelIdFilter.value
  const allow = (type: 'whatsapp' | 'web_widget') => !id || workspaceChannels.value.some(
    (item) => item.channel_type === type && item.id === id,
  )
  const readWA = channel !== 'web_widget' && capabilities.value.whatsapp && allow('whatsapp') && (!more || waHasMore.value)
  const readWeb = channel !== 'whatsapp' && capabilities.value.web_widget && allow('web_widget') && (!more || webHasMore.value)
  if (reset) {
    waConversations.value = null
    webConversations.value = []
    waOffset = webOffset = 0
    waHasMore.value = webHasMore.value = false
  }
  loadingChannels.value = true
  inboxErrors.value = []
  const [wa, web] = await Promise.allSettled([
    readWA ? call<Inbox>('nudg.api.get_inbox', { account: id || undefined, start: more ? waOffset : 0, limit: pageSize }) : null,
    readWeb ? call<WebConversationRow[]>('nudg.widget_api.list_widget_conversations', { inbox: id || undefined, start: more ? webOffset : 0, limit: pageSize + 1 }) : null,
  ])
  if (request !== listRequest) return
  if (wa.status === 'fulfilled' && wa.value) {
    const previous = more ? waConversations.value?.conversations || [] : []
    waConversations.value = {
      ...wa.value,
      conversations: [...new Map([...previous, ...wa.value.conversations].map((row) => [row.profile.name, row])).values()],
    }
    waOffset = (more ? waOffset : 0) + wa.value.conversations.length
    waHasMore.value = Boolean(wa.value.has_more)
  } else if (wa.status === 'rejected') {
    if (!more) waConversations.value = null
    inboxErrors.value.push('WhatsApp conversations could not load.')
  }
  if (web.status === 'fulfilled' && web.value) {
    const rows = web.value.slice(0, pageSize)
    const previous = more ? webConversations.value : []
    webConversations.value = [...new Map([...previous, ...rows].map((row) => [row.name, row])).values()]
    webOffset = (more ? webOffset : 0) + rows.length
    webHasMore.value = web.value.length > pageSize
  } else if (web.status === 'rejected') {
    if (!more) webConversations.value = []
    inboxErrors.value.push('Website conversations could not load.')
  }
  loadingChannels.value = false
}

function activityAt(row: Conversation) {
  const value = row.last_activity || row.preview?.creation || ''
  return Date.parse(value.replace(' ', 'T')) || 0
}

const allRows = computed<Conversation[]>(() => {
  const data = window.csrf_token ? waConversations.value : desk.inbox.value
  const selected = channelIdFilter.value
  const waRows: Conversation[] = channelFilter.value === 'web_widget' ? [] :
    (data?.conversations || []).filter((row) => {
      const account = row.profile.whatsapp_account
      return (!selected || selected === account) && (!window.csrf_token || !channelsLoaded.value ||
        workspaceChannels.value.some((channel) => channel.channel_type === 'whatsapp' && channel.id === account))
    }).map((row) => ({
      ...row,
      channel: 'whatsapp',
      channelId: row.profile.whatsapp_account,
      inbox_label: labelForAccount(data?.accounts || [], row.profile.whatsapp_account) || '',
    }))
  const webRows: Conversation[] = channelFilter.value === 'whatsapp' ? [] : webConversations.value
    .filter((row) => (!selected || selected === row.inbox) && (!channelsLoaded.value || workspaceChannels.value.some(
      (channel) => channel.channel_type === 'web_widget' && channel.id === row.inbox,
    )))
    .map<Conversation>((row) => {
      const needsReply = row.status === 'Open' && row.last_message_direction !== 'Outgoing'
      return {
        profile: {
          name: `web:${row.name}`,
          profile_name: row.contact_name || row.contact_email || 'Website Visitor',
          phone_number: row.contact_email || row.contact_phone || '',
          whatsapp_account: '',
          status: 'Active',
          wa_id: '',
        },
        preview: row.last_message_preview ? {
          name: `webmsg:${row.name}`,
          to: row.name,
          direction: row.last_message_direction === 'Outgoing' ? 'Outgoing' : 'Incoming',
          message: row.last_message_preview,
          creation: row.last_message_at || '',
        } : null,
        last_activity: row.last_message_at,
        has_messages: Boolean(row.last_message_preview || row.last_message_at),
        unread_count: row.unread_count || 0,
        needs_reply: needsReply,
        failed: false,
        conversation_status: needsReply ? 'needs_reply' : 'template_only',
        window: { status: 'closed', expires_at: null, last_incoming_at: null },
        channel: 'web_widget',
        channelId: row.inbox,
        inbox_label: row.inbox_name || '',
      }
    })
  return [...waRows, ...webRows].sort((a, b) =>
    activityAt(b) - activityAt(a) || a.profile.name.localeCompare(b.profile.name),
  )
})
const conversations = computed(() => {
  const rows = allRows.value
  return rows.filter((row) => {
    const haystack = `${row.profile.profile_name} ${row.profile.phone_number} ${previewText(row.preview)}`.toLowerCase()
    if (query.value && !haystack.includes(query.value.toLowerCase())) return false
    const people = assigneesOf(row)
    if (assignFilter.value === 'mine' && !people.includes(sessionUser)) return false
    if (assignFilter.value === 'unassigned' && people.length) return false
    if (
      assignFilter.value !== 'all' &&
      assignFilter.value !== 'mine' &&
      assignFilter.value !== 'unassigned' &&
      !people.includes(assignFilter.value)
    ) {
      return false
    }
    if (filter.value === 'all') return true
    if (filter.value === 'window_open') return rowStatus(row) === 'window_open'
    return rowStatus(row) === filter.value
  })
})

const currentAssignment = computed(() => {
  const name = desk.profile.value
  if (!name) return null
  return desk.inbox.value?.conversations.find((row) => row.profile.name === name)?.assignment || null
})

const current = computed(() => {
  const thread = desk.thread.value
  if (!thread || channelFilter.value === 'web_widget' || selectedWebConv.value) return null
  const account = thread.profile.whatsapp_account
  if (channelIdFilter.value && channelIdFilter.value !== account) return null
  if (window.csrf_token && channelsLoaded.value && !workspaceChannels.value.some(
    (channel) => channel.channel_type === 'whatsapp' && channel.id === account,
  )) return null
  return thread
})
const recordActions = ref<string[]>([])
const creatingRecord = ref(false)
watch(() => current.value?.profile.name, async (name, _, onCleanup) => {
  let active = true
  onCleanup(() => { active = false })
  recordActions.value = []
  if (!name || !window.csrf_token) return
  const actions = await call<string[]>('nudg.services.channel_addons.list_whatsapp_record_actions', { profile: name }).catch(() => [])
  if (active) recordActions.value = actions
})
async function createExternalRecord(target: string) {
  const profile = current.value?.profile.name
  if (!profile || creatingRecord.value || !recordActions.value.includes(target)) return
  creatingRecord.value = true
  try {
    const result = await call<{ linked_document: string }>('nudg.services.channel_addons.create_whatsapp_record', {
      profile, target_doctype: target,
    })
    toast.success(`Created ${result.linked_document} on the linked site.`)
  } catch (caught) {
    toast.error(errorText(caught, 'Could not create the record on the linked site.'))
  } finally {
    creatingRecord.value = false
  }
}
const windowState = computed(() => {
  const messages = current.value?.messages
  if (!messages) return null
  return serviceWindow(messages, now.value)
})

const pinLatest = ref(true)
let shownProfile = ''
let ignoreScroll = false

function scrollToLatest() {
  const el = scroller.value
  if (!el || !pinLatest.value) {
    ignoreScroll = false
    return
  }
  ignoreScroll = true
  el.scrollTop = el.scrollHeight
  requestAnimationFrame(() => {
    ignoreScroll = false
  })
}

async function loadEarlier() {
  const el = scroller.value
  const before = el?.scrollHeight || 0
  await desk.loadOlder()
  await nextTick()
  if (!el) return
  el.scrollTop = el.scrollHeight - before
}

function onChatScroll() {
  if (ignoreScroll) return
  const el = scroller.value
  if (!el) return
  const gap = el.scrollHeight - el.scrollTop - el.clientHeight
  pinLatest.value = gap < 120
}

watch(
  () => [current.value?.profile.name || '', current.value?.messages.length || 0, current.value?.messages.at(-1)?.name || ''] as const,
  async ([name]) => {
    if (name !== shownProfile) {
      shownProfile = name
      pinLatest.value = true
    }
    await nextTick()
    scrollToLatest()
    requestAnimationFrame(scrollToLatest)
  },
  { flush: 'post', immediate: true },
)

async function open(row: Conversation) {
  const request = ++selectionRequest
  if (row.channel === 'web_widget') {
    const name = row.profile.name.slice(4)
    void desk.openProfile(null)
    selectedWebConv.value = name
    webConversations.value = webConversations.value.map((item) =>
      item.name === name ? { ...item, unread_count: 0 } : item,
    )
    return
  }
  selectedWebConv.value = null
  const account = row.profile.whatsapp_account
  if (!account) return
  if (desk.account.value !== account) {
    await desk.setAccount(account)
  }
  if (request !== selectionRequest || desk.account.value !== account) return
  if (channelFilter.value === 'web_widget') return
  if (waConversations.value) {
    waConversations.value = {
      ...waConversations.value,
      conversations: waConversations.value.conversations.map((item) =>
        item.profile.name === row.profile.name ? { ...item, unread_count: 0 } : item,
      ),
    }
  }
  await desk.openProfile(row.profile.name)
}

function openNewProfile() {
  newProfile.value = {
    profile_name: '',
    phone_number: '',
    whatsapp_account: initialCreateAccount(desk.inbox.value?.accounts || [], currentAccount.value),
  }
  newProfileOpen.value = true
}

async function createProfileFromChat() {
  const phone = newProfile.value.phone_number.trim()
  const account = newProfile.value.whatsapp_account
  if (!phone) {
    toast.error('Enter a phone number.')
    return
  }
  if (!account) {
    toast.error('Select a WhatsApp account to send from.')
    return
  }
  if (!window.csrf_token) {
    toast.error('Sign in on a Frappe site to create a contact.')
    return
  }
  newProfileSaving.value = true
  try {
    const saved = await saveDirectoryProfile({
      profile_name: newProfile.value.profile_name.trim(),
      phone_number: phone,
      whatsapp_account: account,
      status: 'Active',
    })
    newProfileOpen.value = false
    query.value = ''
    selectQuickTab('all')
    await desk.refresh()
    await desk.openProfile(saved.name)
    toast.success(saved.created ? 'Contact created.' : 'Opened the existing contact.')
  } catch (caught) {
    toast.error(errorText(caught))
  } finally {
    newProfileSaving.value = false
  }
}

function clearSearch() {
  query.value = ''
  selectQuickTab('all')
}

function chooseTemplate(template: Template) {
  picked.value = template
}

async function sendPicked() {
  if (!picked.value) return
  await desk.sendTemplate(picked.value)
  templateOpen.value = false
}

const filteredTemplates = computed(() => {
  const account = currentAccount.value
  const list = desk.inbox.value?.templates || []
  return list.filter((t) => {
    if (account && t.whatsapp_account && t.whatsapp_account !== account) return false
    if (templateTypeFilter.value !== 'all' && t.template_type !== templateTypeFilter.value) return false
    if (!templateQuery.value.trim()) return true
    const term = templateQuery.value.toLowerCase()
    return (
      (t.template_label || '').toLowerCase().includes(term) ||
      (t.template_name || '').toLowerCase().includes(term) ||
      (t.message || '').toLowerCase().includes(term)
    )
  })
})

function onReact(payload: ReactPayload) {
  void desk.react(payload.messageName, payload.emoji)
}

const slash = computed(() => slashCommand(composer.draft || ''))
const pickerOpen = computed(() => pickerManual.value || Boolean(slash.value?.open))
const pickerFilter = computed(() => (slash.value?.open ? slash.value.query : pickerQuery.value))

async function ensureQuickReplies() {
  if (quickLoading.value || quickReplies.value.length) return
  quickLoading.value = true
  try {
    const account = current.value?.profile.whatsapp_account || desk.account.value
    const rows = await listQuickReplies(account || undefined)
    if (account === (current.value?.profile.whatsapp_account || desk.account.value)) quickReplies.value = rows
  } catch (caught) {
    toast.error(errorText(caught))
  } finally {
    quickLoading.value = false
  }
}

function onQuickReplyPointerDown(event: Event) {
  if (!pickerOpen.value) return
  const root = composerRoot.value
  const target = event.target
  if (root && target instanceof Node && root.contains(target)) return
  closePicker()
}

watch(pickerOpen, (open) => {
  if (open) void ensureQuickReplies()
  document.removeEventListener('pointerdown', onQuickReplyPointerDown, true)
  if (open) document.addEventListener('pointerdown', onQuickReplyPointerDown, true)
})

watch(
  () => [desk.account.value, current.value?.profile.whatsapp_account],
  () => {
    quickReplies.value = []
    picked.value = null
    newProfileOpen.value = false
    catalogOpen.value = false
    catalogItems.value = []
    closePicker()
  },
)

async function openQuickReplies() {
  pickerQuery.value = ''
  pickerManual.value = true
  await ensureQuickReplies()
}

function toggleQuickReplies() {
  if (pickerOpen.value) {
    closePicker()
    return
  }
  void openQuickReplies()
}

function closePicker() {
  pickerManual.value = false
  if (slash.value?.open) {
    composer.setDraft(applyQuickReplyDraft(composer.draft || '', ''))
  }
}

function onPickerQuery(value: string) {
  if (slash.value?.open) {
    const draft = composer.draft || ''
    const lines = draft.split('\n')
    const last = lines[lines.length - 1] ?? ''
    lines[lines.length - 1] = last.replace(/(^|\s)\/[^\s]*$/, `$1/${value}`)
    composer.setDraft(lines.join('\n'))
    return
  }
  pickerQuery.value = value
}

async function onPickReply(row: { name: string }) {
  try {
    const reply = await useQuickReply(row.name)
    if (slash.value?.open) {
      composer.setDraft(applyQuickReplyDraft(composer.draft || '', reply.body))
    } else {
      composer.setDraft(reply.body)
    }
    pickerManual.value = false
  } catch (caught) {
    toast.error(errorText(caught))
  }
}

function onComposerKeydown(event: KeyboardEvent) {
  if (!pickerOpen.value) return
  if (!['ArrowDown', 'ArrowUp', 'Enter', 'Escape'].includes(event.key)) return
  pickerRef.value?.onKeydown(event)
  // Keep Enter from sending while the slash/zap picker is open.
  event.preventDefault()
  event.stopPropagation()
}

async function onHandoffResumed() {
  if (desk.profile.value) await desk.openProfile(desk.profile.value)
  await desk.refresh()
}

async function openCatalog() {
  const profile = current.value?.profile
  if (!profile?.whatsapp_account) return
  catalogItems.value = []
  catalogOpen.value = true
  catalogQuery.value = ''
  catalogError.value = ''
  catalogLoading.value = true
  try {
    const rows = await listCatalogItems(undefined, 'Active', profile.whatsapp_account)
    if (current.value?.profile.name === profile.name) catalogItems.value = rows
  } catch (caught) {
    if (current.value?.profile.name !== profile.name) return
    catalogError.value = errorText(caught, 'Could not load catalog products.')
    toast.error(catalogError.value)
  } finally {
    catalogLoading.value = false
  }
}

const catalogWindowOpen = computed(() => windowState.value?.status === 'open')

function catalogIdInvalid(item: any) {
  if (!item || !Object.prototype.hasOwnProperty.call(item, 'meta_catalog_id')) return false
  return !/^\d+$/.test(String(item.meta_catalog_id || '').trim())
}

const catalogSetupError = computed(() => {
  const invalid = catalogItems.value.filter((item) => catalogIdInvalid(item))
  if (!invalid.length) return ''
  const names = [...new Set(invalid.map((item) => item.catalog_name || item.catalog || 'Catalog'))]
  const found = String(invalid[0].meta_catalog_id || '').trim() || 'empty'
  return `Catalog ${names.join(', ')} cannot send any product. Meta Catalog ID must be digits only (found: ${found}). Set the numeric id from Meta Commerce Manager under Catalogs.`
})

function catalogItemBlocked(item: any) {
  return !catalogWindowOpen.value || catalogIdInvalid(item)
}

const filteredCatalogItems = computed(() => {
  const account = currentAccount.value || current.value?.profile?.whatsapp_account
  let rows = catalogItems.value
  if (account) {
    rows = rows.filter((item) => item.whatsapp_account === account)
  }
  if (!catalogQuery.value.trim()) return rows
  const term = catalogQuery.value.toLowerCase()
  return rows.filter(
    (i) => (i.item_name || '').toLowerCase().includes(term) || (i.sku || '').toLowerCase().includes(term),
  )
})

async function sendProduct(item: any) {
  catalogError.value = ''
  if (!catalogWindowOpen.value) {
    catalogError.value =
      'Catalog send is blocked for every product. This chat has no incoming customer message in the last 24 hours, so the window is closed. Messages you send, including photos, do not open it. Ask the customer to reply, or send an approved template first.'
    toast.error(catalogError.value)
    return
  }
  if (catalogIdInvalid(item)) {
    catalogError.value = catalogSetupError.value || 'This catalog has no numeric Meta Catalog ID, so none of its products can be sent.'
    toast.error(catalogError.value)
    return
  }
  if (!desk.profile.value) {
    catalogError.value = 'Open a conversation before sending a catalog product.'
    toast.error(catalogError.value)
    return
  }
  catalogSending.value = true
  catalogSendingItem.value = item.name
  try {
    await sendCatalogProduct({
      profile: desk.profile.value,
      item: item.name,
    })
    toast.success(`Sent ${item.item_name}`)
    catalogOpen.value = false
    await desk.openProfile(desk.profile.value)
  } catch (caught) {
    catalogError.value = errorText(caught, 'Could not send this product.')
    toast.error(catalogError.value)
  } finally {
    catalogSending.value = false
    catalogSendingItem.value = ''
  }
}

async function assignToMe() {
  if (!desk.profile.value || !sessionUser) return
  try {
    await assignConversation(desk.profile.value, sessionUser)
    toast.success(`Assigned to ${sessionUser}`)
    await desk.refresh()
  } catch (caught) {
    toast.error(errorText(caught))
  }
}

async function assignToUser() {
  if (!desk.profile.value || !assignUser.value) return
  try {
    await assignConversation(desk.profile.value, assignUser.value)
    toast.success('Assigned')
    assignUser.value = ''
    await desk.refresh()
  } catch (caught) {
    toast.error(errorText(caught))
  }
}

async function clearAssignment(user?: string) {
  if (!desk.profile.value) return
  try {
    await unassignConversation(desk.profile.value, user)
    toast.success(user ? 'Removed assignment' : 'Unassigned')
    await desk.refresh()
  } catch (caught) {
    toast.error(errorText(caught))
  }
}

function agentLabel(user?: string | null) {
  if (!user) return 'Unassigned'
  const known = filterUsers.value.find((row) => row.value === user)
  if (known?.label) return known.label
  return userLabel(user)
}

const headerAssignees = computed(() => assigneesOf({ assignment: currentAssignment.value }))

function assigneeSummary(people: string[]) {
  if (!people.length) return 'Unassigned'
  if (people.length === 1) return agentLabel(people[0])
  return `${agentLabel(people[0])} +${people.length - 1}`
}

const chatMatches = computed(() => {
  const term = chatQuery.value.trim().toLowerCase()
  if (!term) return []
  return composer.messages.filter((message) =>
    `${message.message || ''} ${message.template || ''} ${message.file_name || ''}`.toLowerCase().includes(term),
  )
})

function showMatch(index: number) {
  const rows = chatMatches.value
  if (!rows.length) return
  const next = ((index % rows.length) + rows.length) % rows.length
  matchCursor.value = next
  const el = document.getElementById(rows[next]!.name)
  el?.scrollIntoView({ block: 'center', behavior: 'smooth' })
  el?.classList.add('ring-2', 'ring-green-600')
  window.setTimeout(() => el?.classList.remove('ring-2', 'ring-green-600'), 1400)
}

function toggleChatSearch() {
  chatSearchOpen.value = !chatSearchOpen.value
  if (!chatSearchOpen.value) chatQuery.value = ''
}

function isCompact() {
  return window.matchMedia('(max-width: 767px)').matches
}

function openContact() {
  if (isCompact()) {
    details.value = true
    return
  }
  contactOpen.value = true
}

function openAssign() {
  if (isCompact()) {
    details.value = true
    void nextTick(() => drawerProfile.value?.openAssign())
    return
  }
  contactOpen.value = true
  void nextTick(() => desktopProfile.value?.openAssign())
}

async function retryMessage(message: WhatsAppMessage) {
  if (message.media_url) {
    await desk.sendMedia(
      { file_url: message.media_url, file_name: message.file_name },
      message.mime_type || 'application/octet-stream',
      message.message || '',
    )
    return
  }
  if (message.is_template && message.whatsapp_template) {
    const template = (desk.inbox.value?.templates || []).find((row) => row.name === message.whatsapp_template)
    if (template) {
      await desk.sendTemplate(template)
      return
    }
  }
  const text = (message.message || message.template || '').trim()
  if (text) await desk.sendText(text)
}
</script>

<template>
  <div class="flex h-full min-w-0 overflow-hidden bg-surface-gray-1">
    <!-- Left Conversation Sidebar -->
    <aside
      class="inbox-list min-h-0 flex-col border-r border-outline-gray-2 bg-surface-base"
      :class="(desk.profile.value || selectedWebConv) ? 'hidden md:flex' : 'flex'"
    >
      <div class="flex items-center justify-between gap-2 border-b border-outline-gray-2 px-3 py-2.5">
        <div class="flex items-center gap-2">
          <span class="sr-only">Filter conversations</span>
        </div>
        <div class="flex items-center gap-1">
          <Dropdown :options="channelFilterOptions">
            <Button
              size="sm"
              variant="subtle"
              icon-left="lucide-list-filter"
              :label="channelFilterLabel"
              title="Filter by channel"
            />
          </Dropdown>
          <Button
            v-if="channelFilter !== 'web_widget' && capabilities.whatsapp && canCreateProfile"
            size="sm"
            variant="solid"
            theme="green"
            icon="lucide-plus"
            title="New chat"
            @click="openNewProfile"
          />
        </div>
      </div>

      <!-- Search & Filters Container -->
      <div class="border-b border-outline-gray-2 p-3 space-y-2.5 shrink-0 bg-surface-base">
        <!-- Search Input with clear button -->
        <div class="relative">
          <TextInput
            v-model="query"
            placeholder="Search name or phone"
            class="w-full"
          />
          <button
            v-if="query"
            type="button"
            class="absolute right-2.5 top-1/2 -translate-y-1/2 rounded-full p-1 text-ink-gray-4 hover:bg-surface-gray-2 hover:text-ink-gray-7"
            title="Clear search"
            @click="query = ''"
          >
            <span class="lucide-x size-3" aria-hidden="true" />
          </button>
        </div>

        <div class="grid grid-cols-2 gap-2 pt-0.5">
          <Select
            class="w-full text-xs"
            :model-value="filter"
            :options="filterOptions"
            @update:model-value="(value) => { filter = (String(value || 'all') as typeof filter) }"
          />
          <Select
            v-if="channelFilter === 'whatsapp'"
            class="w-full text-xs"
            aria-label="Assignment"
            :model-value="assignFilter"
            :options="assignOptions"
            @update:model-value="(value) => { assignFilter = String(value || 'all') }"
          />
        </div>
      </div>

      <div v-if="inboxErrors.length" class="space-y-2 px-3 py-2 text-sm text-ink-gray-6" role="status">
        <p v-for="error in inboxErrors" :key="error">{{ error }}</p>
        <Button variant="subtle" label="Retry" size="sm" @click="loadChannels(false, true)" />
      </div>
      <div v-if="loadingChannels && !allRows.length" class="p-4 text-sm text-ink-gray-6" role="status">Loading conversations…</div>
      <div v-else-if="!availableSources.length" class="space-y-3 p-4 text-sm text-ink-gray-6">
        <p>{{ isManager ? 'Connect a channel to start receiving conversations.' : 'Ask your workspace manager to assign you a channel.' }}</p>
        <Button v-if="isManager" route="/get-started" label="Set up channels" variant="subtle" />
      </div>
      <ConversationList
        v-else
        :conversations="conversations"
        :include-contacts="channelFilter === 'whatsapp'"
        :selected="selectedWebConv ? `web:${selectedWebConv}` : desk.profile.value"
        :has-more="!loadingChannels && (waHasMore || webHasMore)"
        :row-status="rowStatus"
        :unread-count="unreadCount"
        :assignees-of="assigneesOf"
        :agent-label="agentLabel"
        @select="open"
        @clear-filters="clearSearch"
        @load-more="loadChannels(true)"
      />
    </aside>

    <!-- Center Chat Pane -->
    <section
      class="inbox-chat min-h-0 flex-row overflow-hidden bg-surface-base"
      :class="(desk.profile.value || selectedWebConv) ? 'flex' : 'hidden md:flex'"
    >
      <WebChatInbox v-if="selectedWebConv" :key="selectedWebConv" :conversation-name="selectedWebConv" @back="selectedWebConv = null" />
      <div v-else class="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden bg-wa-chat">
      <!-- Empty Canvas (No Conversation Selected) -->
      <div
        v-if="!current && !desk.threadLoading.value"
        class="grid flex-1 place-items-center bg-surface-gray-1 p-6 text-center"
      >
        <div class="max-w-sm space-y-2">
          <span class="lucide-message-square mx-auto block size-6 text-ink-gray-5" aria-hidden="true" />
          <h2 class="text-base font-semibold text-ink-gray-9">Choose a conversation</h2>
          <p class="text-sm text-ink-gray-6">Select a conversation to read messages and reply.</p>
        </div>
      </div>

      <!-- Loading State -->
      <div v-else-if="!current && desk.threadLoading.value" class="grid flex-1 place-items-center text-sm text-ink-gray-6">
        <div class="flex items-center gap-2">
          <span class="lucide-loader-2 size-4 animate-spin text-wa-teal" />
          <span>Opening conversation thread…</span>
        </div>
      </div>

      <!-- Active Thread View -->
      <template v-else-if="current">
        <ChatHeader
          :profile="current.profile"
          :window-state="windowState"
          :now="now"
          :mode="desk.mode.value"
          :header-assignees="headerAssignees"
          :notes-count="notes.length"
          :notes-open="notesOpen"
          :chat-search-open="chatSearchOpen"
          :assignee-summary="assigneeSummary"
          :agent-label="agentLabel"
          :record-actions="recordActions"
          :creating-record="creatingRecord"
          @create-record="createExternalRecord"
          @back="desk.openProfile(null)"
          @open-contact="openContact"
          @open-assign="openAssign"
          @assign-to-me="assignToMe"
          @clear-assignment="clearAssignment()"
          @toggle-notes="notesOpen = !notesOpen"
          @toggle-search="toggleChatSearch"
          @simulate-reply="desk.simulateReply()"
        />

        <div v-if="chatSearchOpen" class="flex shrink-0 items-center gap-2 border-b border-wa bg-surface-base px-3 py-2">
          <TextInput v-model="chatQuery" class="min-w-0 flex-1" aria-label="Search in this conversation" placeholder="Search in this conversation" />
          <span class="shrink-0 text-[11px] text-wa-subtle">
            {{ chatQuery.trim() ? `${chatMatches.length ? matchCursor + 1 : 0}/${chatMatches.length}` : '' }}
          </span>
          <Button
            variant="ghost"
            size="sm"
            icon="lucide-chevron-up"
            aria-label="Previous match"
            title="Previous match"
            :disabled="!chatMatches.length"
            @click="showMatch(matchCursor - 1)"
          />
          <Button
            variant="ghost"
            size="sm"
            icon="lucide-chevron-down"
            aria-label="Next match"
            title="Next match"
            :disabled="!chatMatches.length"
            @click="showMatch(matchCursor + 1)"
          />
        </div>

        <div
          v-if="presenceLabel"
          class="border-b border-outline-amber-3 bg-surface-amber-1 px-4 py-2 text-xs font-medium text-ink-amber-10"
        >
          {{ presenceLabel }}
        </div>

        <BotHandoffBanner
          :bot-status="current.bot_status"
          :account="current.profile.whatsapp_account"
          @resumed="onHandoffResumed"
        />

        <div v-if="notesOpen" class="border-b border-outline-gray-2 bg-surface-amber-1/70 px-4 py-3">
          <p class="text-xs text-ink-gray-6">Internal notes stay on this conversation. They are never sent on WhatsApp.</p>
          <ul v-if="notes.length" class="mt-2 max-h-36 space-y-2 overflow-y-auto">
            <li v-for="note in notes" :key="note.name" class="rounded-md bg-surface-base px-3 py-2 text-xs">
              <div class="font-semibold text-ink-gray-8">{{ note.author || 'Agent' }}</div>
              <div class="mt-0.5 whitespace-pre-wrap text-ink-gray-7">{{ note.content }}</div>
            </li>
          </ul>
          <form class="mt-2 flex flex-wrap items-center gap-2" @submit.prevent="saveNote">
            <TextInput v-model="noteText" class="min-w-0 flex-1" placeholder="Add an internal note" />
            <Button type="submit" size="sm" variant="solid" loading-text="Saving…" label="Save" :loading="savingNote" :disabled="!noteText.trim()" />
          </form>
        </div>

        <!-- Message History Canvas -->
        <div
          ref="scroller"
          class="wa-chat-wallpaper min-h-0 min-w-0 flex-1 overflow-y-auto px-3 py-3 sm:px-6 md:px-10"
          @scroll="onChatScroll"
          @load.capture="scrollToLatest"
        >
          <button
            v-if="current?.has_older"
            type="button"
            class="mb-3 w-full rounded-md bg-surface-base/90 px-3 py-2 text-center text-xs font-semibold text-wa-teal shadow-sm"
            @click="loadEarlier"
          >
            Load earlier messages
          </button>
          <MessageList
            :key="current.profile.name"
            :messages="composer.messages"
            :loading="desk.threadLoading.value"
            :sender-name="current.profile.profile_name"
            @reply="composer.setReplyTo"
            @react="onReact"
            @retry="retryMessage"
          />
        </div>

        <!-- Blocked Profile Notification -->
        <div
          v-if="current.profile.status === 'Blocked'"
          class="border-t border-outline-red-3 bg-surface-red-1 px-4 py-3 text-xs text-ink-red-9 shrink-0"
        >
          <div class="flex items-center gap-2">
            <span class="lucide-ban size-4 text-ink-red-7 shrink-0" aria-hidden="true" />
            <span>This customer profile is marked as <strong>Blocked</strong>. Unblock on the WhatsApp Profile record to allow outgoing messaging.</span>
          </div>
        </div>

        <!-- 24h Window Closed Helper Callout Banner -->
        <div
          v-else-if="windowState?.status !== 'open'"
          class="flex flex-col gap-2 border-t border-outline-gray-2 bg-surface-gray-1 px-3 py-2 text-xs text-ink-gray-8 sm:flex-row sm:items-center sm:justify-between sm:px-4"
        >
          <div class="flex min-w-0 items-center gap-2">
            <span class="lucide-clock-alert size-4 shrink-0 text-ink-amber-6" aria-hidden="true" />
            <span class="truncate">
              <strong>24h Window Closed.</strong> Send an approved template to re-open.
            </span>
          </div>
          <Button size="sm" variant="solid" theme="green" label="Select Template" icon-left="lucide-layout-template" @click="templateOpen = true" class="w-full shrink-0 sm:w-auto"/>
        </div>

        <!-- Message Composer Input -->
        <div
          v-if="current.profile.status !== 'Blocked'"
          ref="composerRoot"
          class="inbox-composer relative sticky bottom-0 z-10 shrink-0 border-t border-wa bg-wa-panel px-2 py-2 sm:px-3"
          @keydown.capture="onComposerKeydown"
        >
          <CannedReplyPicker
            ref="pickerRef"
            :open="pickerOpen"
            :query="pickerFilter"
            :replies="quickReplies"
            :loading="quickLoading"
            @select="onPickReply"
            @close="closePicker"
            @update:query="onPickerQuery"
          />
          <MessageInput
            v-bind="composer"
            :sender-name="current.profile.profile_name"
            placeholder="Message… (/ for replies)"
            window-closed-label=""
            window-unopened-label=""
          >
            <template #leading-actions>
              <button
                type="button"
                class="grid size-10 place-items-center rounded-full text-wa-muted hover:bg-black/5"
                :class="pickerOpen ? 'bg-surface-gray-2 text-ink-gray-9' : ''"
                :title="pickerOpen ? 'Close quick replies' : 'Quick replies (/)'"
                :aria-label="pickerOpen ? 'Close quick replies' : 'Quick replies'"
                :aria-expanded="pickerOpen"
                @click="toggleQuickReplies"
              >
                <span class="lucide-zap size-5" aria-hidden="true" />
              </button>
              <div class="sm:hidden">
                <Dropdown :options="mobileComposerActions" side="top" align="start">
                  <template #default>
                    <button
                      type="button"
                      class="grid size-10 place-items-center rounded-full text-wa-muted hover:bg-black/5"
                      title="Templates & Catalog"
                      aria-label="Templates & Catalog"
                    >
                      <span class="lucide-plus size-5" aria-hidden="true" />
                    </button>
                  </template>
                </Dropdown>
              </div>
              <button
                type="button"
                class="hidden size-10 place-items-center rounded-full text-wa-muted hover:bg-black/5 sm:grid"
                title="Send template"
                @click="templateOpen = true"
              >
                <span class="lucide-layout-template size-5" aria-hidden="true" />
              </button>
              <button
                type="button"
                class="hidden size-10 place-items-center rounded-full text-wa-muted hover:bg-black/5 sm:grid"
                title="Catalog"
                @click="openCatalog"
              >
                <span class="lucide-shopping-bag size-5" aria-hidden="true" />
              </button>
            </template>
          </MessageInput>
        </div>
      </template>
      </div>

      <aside
        v-if="current && contactOpen"
        class="inbox-rail inbox-rail-open relative hidden h-auto min-h-0 flex-col self-stretch border-l border-wa bg-surface-base md:flex"
      >
        <div class="flex h-14 shrink-0 items-center gap-2 border-b border-wa px-2">
          <button
            type="button"
            class="grid size-8 shrink-0 place-items-center rounded-full text-wa-muted hover:bg-wa-panel"
            title="Collapse contact info"
            aria-label="Collapse contact info"
            @click="contactOpen = false"
          >
            <span class="lucide-panel-right-close size-4" aria-hidden="true" />
          </button>
          <span class="truncate text-sm font-semibold text-wa-ink">Contact info</span>
        </div>
        <ProfileDetails
          ref="desktopProfile"
          class="min-h-0 flex-1 overflow-y-auto"
          :thread="current"
          :assignment="currentAssignment"
          @assign="(user) => { assignUser = user; assignToUser(); }"
          @unassign="(user: string) => clearAssignment(user)"
        />
      </aside>
    </section>

    <div v-if="details && current" class="fixed inset-0 z-50 md:hidden">
      <button type="button" class="absolute inset-0 bg-black/40" aria-label="Close contact info" @click="details = false" />
      <aside class="absolute inset-x-0 bottom-0 flex max-h-[min(70dvh,32rem)] w-full flex-col overflow-hidden rounded-t-2xl bg-surface-base pb-[env(safe-area-inset-bottom)] shadow-xl">
        <div class="flex h-11 shrink-0 items-center justify-between border-b border-wa px-3">
          <span class="text-sm font-semibold text-wa-ink">Contact info</span>
          <button type="button" class="grid size-8 place-items-center rounded-full text-wa-muted hover:bg-wa-panel" aria-label="Close" @click="details = false">
            <span class="lucide-x size-4" aria-hidden="true" />
          </button>
        </div>
        <ProfileDetails
          ref="drawerProfile"
          class="min-h-0 overflow-y-auto"
          :thread="current"
          :assignment="currentAssignment"
          @assign="(user) => { assignUser = user; assignToUser(); }"
          @unassign="(user: string) => clearAssignment(user)"
        />
      </aside>
    </div>

    <!-- Send WhatsApp Template Modal Dialog (2-Column Studio Preview) -->
    <Dialog v-model="templateOpen" size="7xl" title="Send WhatsApp Template">
      <div class="space-y-3">
        <!-- Search & Filter Controls -->
        <div class="flex flex-col sm:flex-row gap-2">
          <TextInput
            v-model="templateQuery"
            placeholder="Search templates by name, label, or body…"
            class="flex-1"
          />
          <div class="flex items-center gap-1">
            <Button
              size="sm"
              label="All"
              :variant="templateTypeFilter === 'all' ? 'solid' : 'subtle'"
              :theme="templateTypeFilter === 'all' ? 'green' : 'gray'"
              :data-state="templateTypeFilter === 'all' ? 'active' : undefined"
              :aria-pressed="templateTypeFilter === 'all'"
              @click="templateTypeFilter = 'all'"
            />
            <Button
              size="sm"
              label="Utility"
              :variant="templateTypeFilter === 'Utility' ? 'solid' : 'subtle'"
              :theme="templateTypeFilter === 'Utility' ? 'green' : 'gray'"
              :data-state="templateTypeFilter === 'Utility' ? 'active' : undefined"
              :aria-pressed="templateTypeFilter === 'Utility'"
              @click="templateTypeFilter = 'Utility'"
            />
            <Button
              size="sm"
              label="Marketing"
              :variant="templateTypeFilter === 'Marketing' ? 'solid' : 'subtle'"
              :theme="templateTypeFilter === 'Marketing' ? 'green' : 'gray'"
              :data-state="templateTypeFilter === 'Marketing' ? 'active' : undefined"
              :aria-pressed="templateTypeFilter === 'Marketing'"
              @click="templateTypeFilter = 'Marketing'"
            />
          </div>
        </div>

        <!-- Two Column Picker & Live Preview -->
        <div class="grid max-h-[50vh] min-h-0 grid-cols-1 gap-4 md:h-[min(68vh,40rem)] md:max-h-none md:min-h-[24rem] md:grid-cols-2">
          <!-- Template Selection List -->
          <div class="min-h-0 space-y-2 overflow-y-auto pr-1">
            <p v-if="filteredTemplates.length === 0" class="py-8 text-center text-xs text-ink-gray-5">
              No matching templates found.
            </p>
            <button
              v-for="template in filteredTemplates"
              :key="template.name"
              type="button"
              class="flex flex-col w-full rounded-xl border p-3 text-left transition-all"
              :class="
                picked?.name === template.name
                  ? 'border-[var(--wa-teal-deep)] bg-surface-green-1/60 shadow-xs ring-1 ring-[var(--wa-teal-deep)]'
                  : 'border-outline-gray-2 hover:border-outline-gray-4 hover:bg-surface-gray-1'
              "
              @click="chooseTemplate(template)"
            >
              <div class="flex items-center justify-between gap-2">
                <span class="text-sm font-semibold text-ink-gray-9">
                  {{ displayTitle(template.template_label, template.template_name) || 'Untitled template' }}
                </span>
                <StatusBadge :label="template.status || 'Pending'" />
              </div>
              <p class="mt-1 line-clamp-2 text-xs text-ink-gray-6">{{ template.message }}</p>
              <div class="mt-2 flex items-center gap-2 text-[10px] text-ink-gray-5">
                <span class="font-medium text-wa-teal">{{ template.template_type }}</span>
                <span>·</span>
                <span>{{ template.language }}</span>
                <span v-if="template.buttons?.length">· {{ template.buttons.length }} buttons</span>
              </div>
            </button>
          </div>

          <!-- Live WhatsApp Bubble Preview -->
          <div class="flex min-h-0 flex-col overflow-y-auto rounded-xl border border-outline-gray-2 bg-wa-chat/40 p-4">
            <p class="pb-3 text-[11px] font-bold uppercase tracking-wider text-ink-gray-5">Live Template Preview</p>
            <div v-if="picked" class="flex flex-1 flex-col justify-center">
              <DeskTemplatePreview :template="picked" mode="preview" :editable="false" large />
            </div>
            <div v-else class="flex-1 grid place-items-center text-center text-xs text-ink-gray-5 p-6">
              Select a template from the list on the left to preview its formatted layout and action buttons.
            </div>
          </div>
        </div>
      </div>

      <template #actions>
        <div class="flex w-full flex-wrap items-center justify-between gap-2">
          <span v-if="picked" class="text-xs text-ink-gray-6 truncate max-w-xs">
            Selected: <strong>{{ displayTitle(picked.template_label, picked.template_name) || 'Untitled template' }}</strong>
          </span>
          <span v-else />
          <div class="flex gap-2">
            <Button label="Cancel" @click="templateOpen = false" />
            <Button variant="solid" theme="green" label="Send Template" icon-left="lucide-send" loading-text="Sending…" :disabled="!picked" :loading="desk.sending.value" @click="sendPicked"/>
          </div>
        </div>
      </template>
    </Dialog>

    <!-- Send Catalog Product Modal Dialog -->
    <Dialog v-model="catalogOpen" title="Send Catalog Product">
      <div class="space-y-3">
        <div
          v-if="!catalogWindowOpen"
          class="rounded-xl border border-outline-amber-3 bg-surface-amber-1 p-3 text-xs text-ink-amber-10"
        >
          <strong>Catalog send blocked: 24-hour window is closed.</strong>
          This chat has no incoming customer message in the last 24 hours.
          Photos and texts sent from this desk do not open the window.
          Ask the customer to reply, or send an approved template first.
          Every Send Product button is disabled for that same reason.
        </div>
        <div
          v-if="catalogSetupError"
          class="rounded-xl border border-outline-red-3 bg-surface-red-1 p-3 text-xs text-ink-red-9"
        >
          {{ catalogSetupError }}
        </div>
        <div
          v-if="catalogError"
          class="whitespace-pre-wrap rounded-xl border border-outline-red-4 bg-surface-red-1 p-3 text-xs text-ink-red-10"
        >
          <strong>Send failed.</strong>
          {{ catalogError }}
        </div>

        <TextInput
          v-model="catalogQuery"
          placeholder="Search items by product name or SKU…"
          class="w-full"
        />

        <div v-if="catalogLoading" class="py-8 text-center text-xs text-ink-gray-5">
          <span class="lucide-loader-2 size-4 animate-spin text-wa-teal" />
          <p class="mt-2">Loading catalog items…</p>
        </div>
        <div v-else-if="!filteredCatalogItems.length" class="py-8 text-center text-xs text-ink-gray-5">
          No catalog items found. Manage products under <strong>Catalogs</strong>.
        </div>
        <div v-else class="grid max-h-96 gap-2.5 overflow-y-auto">
          <div
            v-for="item in filteredCatalogItems"
            :key="item.name"
            class="flex flex-col gap-3 rounded-xl border border-outline-gray-2 bg-surface-base p-3 transition-colors hover:border-outline-gray-4 sm:flex-row sm:items-center sm:justify-between"
          >
            <div class="flex items-center gap-3 min-w-0">
              <div class="size-11 shrink-0 rounded-lg border border-outline-gray-2 bg-surface-gray-1 flex items-center justify-center overflow-hidden text-base">
                <img v-if="item.image" :src="item.image" class="size-full object-cover" :alt="item.item_name" />
                <span v-else>🛍️</span>
              </div>
              <div class="min-w-0">
                <div class="truncate text-sm font-semibold text-ink-gray-9">{{ item.item_name }}</div>
                <div class="flex items-center gap-2 text-xs text-ink-gray-5 mt-0.5">
                  <span class="font-mono text-ink-green-8 font-semibold">{{ item.currency || 'USD' }} {{ item.price }}</span>
                  <span v-if="item.sku" class="truncate font-mono">SKU: {{ item.sku }}</span>
                </div>
              </div>
            </div>
            <Button
              size="sm"
              :variant="catalogItemBlocked(item) ? 'subtle' : 'solid'"
              :theme="catalogItemBlocked(item) ? 'gray' : 'green'"
              label="Send Product"
              icon-left="lucide-send"
              loading-text="Sending…"
              :loading="catalogSending && catalogSendingItem === item.name"
              class="w-full sm:w-auto"
              :disabled="!catalogWindowOpen || catalogIdInvalid(item) || catalogSending"
              @click="sendProduct(item)"
            />
          </div>
        </div>
      </div>
      <template #actions>
        <Button label="Close" @click="catalogOpen = false" />
      </template>
    </Dialog>

    <Dialog v-model="newProfileOpen" title="New chat">
      <div class="grid gap-3">
        <p class="text-sm text-ink-gray-7">
          Create a contact and open the conversation. If this number already exists, that chat opens instead.
        </p>
        <FormControl v-model="newProfile.profile_name" type="text" label="Name" placeholder="Contact name" />
        <FormControl v-model="newProfile.phone_number" type="text" label="Phone number" placeholder="+91…" />
        <div>
          <label class="mb-1.5 block text-xs font-medium text-ink-gray-7">Send from WhatsApp account</label>
          <Select
            v-model="newProfile.whatsapp_account"
            :options="newProfileAccountOptions"
            :disabled="!newProfileAccountOptions.length"
            placeholder="Select WhatsApp account"
          />
        </div>
      </div>
      <template #actions>
        <Button label="Cancel" @click="newProfileOpen = false" />
        <Button variant="solid" theme="green" loading-text="Creating…" label="Create" :loading="newProfileSaving" @click="createProfileFromChat"/>
      </template>
    </Dialog>
  </div>
</template>
