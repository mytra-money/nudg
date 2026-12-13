<script setup lang="ts">
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { Avatar, Button, Dropdown, type DropdownOptions } from 'frappe-ui'
import { useSessionStore } from '@/stores/session'
import { sessionFullName, sessionUserImage } from '@/utils/frappeSession'

const props = defineProps<{ side?: 'right' | 'bottom'; showShortcuts?: boolean }>()
const emit = defineEmits<{ shortcuts: [] }>()
const router = useRouter()
const session = useSessionStore()
const fullName = computed(() => sessionFullName() || session.user || 'Local preview')
const userImage = computed(() => sessionUserImage() || undefined)

const options = computed<DropdownOptions>(() => [
  {
    label: 'My settings',
    icon: 'lucide-settings',
    onClick: () => props.showShortcuts ? void router.push('/profile') : window.location.assign('/me'),
  },
  ...(props.showShortcuts ? [{
    label: 'Keyboard shortcuts',
    icon: 'lucide-keyboard',
    onClick: () => emit('shortcuts'),
  }] : []),
  { label: 'Reload', icon: 'lucide-refresh-cw', onClick: () => window.location.reload() },
  ...(session.isLive ? [{
    label: 'Log out',
    icon: 'lucide-log-out',
    onClick: () => window.location.assign('/logout'),
  }] : []),
])
</script>

<template>
  <Dropdown :options="options" :side="side || 'bottom'" align="end">
    <template #trigger>
      <Button variant="ghost" class="!size-9 !p-0" aria-label="My settings">
        <Avatar :label="fullName" :image="userImage" size="md" />
      </Button>
    </template>
  </Dropdown>
</template>
