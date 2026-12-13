import { computed, ref } from 'vue'
import { call } from 'frappe-ui'
import { isLiveSession } from '@/stores/session'

export interface WorkspaceChannel {
  id: string
  label: string
  channel_type: 'whatsapp' | 'web_widget'
  icon: string
  color?: string
  status: string
  unread_count: number
}

export interface WorkspaceCapabilities {
  whatsapp: boolean
  web_widget: boolean
  external_site: boolean
  templates: boolean
  catalogs: boolean
  campaigns: boolean
}

function initialCapabilities(): WorkspaceCapabilities {
  const boot = typeof window !== 'undefined' ? window.capabilities : undefined
  if (boot && typeof boot === 'object') {
    return {
      whatsapp: Boolean(boot.whatsapp),
      web_widget: Boolean(boot.web_widget),
      external_site: Boolean(boot.external_site),
      templates: Boolean(boot.templates),
      catalogs: Boolean(boot.catalogs),
      campaigns: Boolean(boot.campaigns),
    }
  }
  const unlocked = !isLiveSession()
  return {
    whatsapp: unlocked,
    web_widget: unlocked,
    external_site: unlocked,
    templates: unlocked,
    catalogs: unlocked,
    campaigns: unlocked,
  }
}

export const workspaceChannels = ref<WorkspaceChannel[]>(window.workspace_channels || [])
export const selectedChannels = ref(window.selected_channels ?? null)
export const channelsCount = ref<number>(
  typeof window !== 'undefined' && typeof window.channels_count === 'number'
    ? window.channels_count
    : isLiveSession()
      ? 0
      : 1,
)
export const capabilities = ref<WorkspaceCapabilities>(initialCapabilities())
export const channelsLoaded = ref<boolean>(
  typeof window !== 'undefined' && typeof window.channels_count === 'number',
)

export const workspaceLocked = computed(() => isLiveSession() && channelsCount.value === 0)

export async function refreshWorkspaceChannels(): Promise<void> {
  if (!isLiveSession()) return
  try {
    const res = await call<{
      channels?: WorkspaceChannel[]
      channels_count?: number
      capabilities?: Partial<WorkspaceCapabilities>
    }>('nudg.channels.get_workspace_channels')
    if (Array.isArray(res?.channels)) workspaceChannels.value = res.channels
    if (typeof res?.channels_count === 'number') {
      channelsCount.value = res.channels_count
    } else if (Array.isArray(res?.channels)) {
      channelsCount.value = res.channels.length
    }
    if (res?.capabilities) {
      capabilities.value = {
        whatsapp: Boolean(res.capabilities.whatsapp),
        web_widget: Boolean(res.capabilities.web_widget),
        external_site: Boolean(res.capabilities.external_site),
        templates: Boolean(res.capabilities.templates),
        catalogs: Boolean(res.capabilities.catalogs),
        campaigns: Boolean(res.capabilities.campaigns),
      }
    }
    channelsLoaded.value = true
  } catch {
    /* keep current state */
  }
}
