<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { Alert, Button, FormControl, call, toast } from 'frappe-ui'
import { errorText } from '@/utils/errors'

const emit = defineEmits<{ connected: []; manual: [] }>()

type SignupConfig = {
  enabled: boolean
  ready: boolean
  app_id: string
  config_id: string
  graph_api_version: string
  has_secret: boolean
  missing?: string[]
}

type SessionInfo = {
  waba_id: string
  phone_number_id: string
  messaging_account_id: string
}

declare global {
  interface Window {
    FB?: {
      init: (options: Record<string, unknown>) => void
      login: (callback: (response: { authResponse?: { code?: string } }) => void, options: Record<string, unknown>) => void
    }
    fbAsyncInit?: () => void
  }
}

type MetaIssue = {
  step: string
  severity: 'error' | 'warning'
  code?: number | null
  title: string
  detail: string
  action: string
}

type MetaChecks = {
  app_subscribed?: boolean | null
  phone_status?: string
  quality_rating?: string
  code_verification_status?: string
  override_callback_uri?: string
  other_subscribed_apps?: string[]
  webhook_verify_configured?: boolean
}

type SignupDiagnostics = {
  account?: string
  account_name?: string
  ready: boolean
  health: 'ready' | 'warning' | 'error'
  issues: MetaIssue[]
  checks: MetaChecks
}

const config = ref<SignupConfig | null>(null)
const status = ref('')
const error = ref('')
const pin = ref('')
const busy = ref(false)
const connectionType = ref('cloud')
const keepBusinessApp = computed(() => connectionType.value === 'business_app')
const connectionOptions = [
  { label: 'Cloud API', value: 'cloud' },
  { label: 'Keep using the WhatsApp Business app', value: 'business_app' },
]
const checking = ref(false)
const diagnostics = ref<SignupDiagnostics | null>(null)

let sessionInfo: SessionInfo = { waba_id: '', phone_number_id: '', messaging_account_id: '' }
let sessionEvent = ''
let pendingCode = ''
let finishing = false

onMounted(() => {
  window.addEventListener('message', onFacebookMessage)
  void loadConfig()
})

onUnmounted(() => {
  window.removeEventListener('message', onFacebookMessage)
})

const unavailableReason = computed(() => {
  const current = config.value
  if (!current || current.ready) return ''
  const missing = current.missing || []
  if (missing.length === 1 && missing[0] === 'app_secret') {
    return 'Type the Meta app secret again in WA Signup Settings and save.'
  }
  if (missing.includes('enabled')) {
    return 'Turn on WA Signup Settings, then open this dialog again.'
  }
  return 'Save the Meta App ID, configuration ID, and app secret in WA Signup Settings.'
})

async function loadConfig() {
  try {
    const res = (await call('nudg.desk_api.get_embedded_signup_config')) as SignupConfig
    config.value = res
  } catch (err) {
    error.value = errorText(err, 'Could not load Embedded Signup settings.')
  }
}

function firstMessagingAccountId(data?: {
  messaging_account_ids?: unknown
  messaging_account_id?: unknown
}): string {
  const ids = data?.messaging_account_ids
  if (Array.isArray(ids) && ids.length) {
    const first = ids.find((item) => item != null && String(item).trim())
    if (first != null) return String(first)
  }
  if (data?.messaging_account_id != null && String(data.messaging_account_id).trim()) {
    return String(data.messaging_account_id)
  }
  return ''
}

function onFacebookMessage(event: MessageEvent) {
  if (event.origin !== 'https://www.facebook.com' && event.origin !== 'https://web.facebook.com') return
  let data: {
    type?: string
    event?: string
    data?: {
      waba_id?: string
      phone_number_id?: string
      messaging_account_ids?: unknown
      messaging_account_id?: unknown
      error_message?: string
    }
  }
  try {
    data = typeof event.data === 'string' ? JSON.parse(event.data) : event.data
  } catch {
    return
  }
  if (!data || data.type !== 'WA_EMBEDDED_SIGNUP') return
  const name = String(data.event || '').toUpperCase()
  if (name) sessionEvent = name
  if (data.data?.waba_id) {
    sessionInfo = {
      waba_id: String(data.data.waba_id),
      phone_number_id: data.data.phone_number_id ? String(data.data.phone_number_id) : '',
      messaging_account_id: firstMessagingAccountId(data.data),
    }
  }
  if (name === 'CANCEL') {
    status.value = ''
    error.value = 'Signup was closed before it finished.'
    pendingCode = ''
    return
  }
  if (name === 'ERROR') {
    error.value = 'Facebook could not finish signup. Close the window and try again.'
    pendingCode = ''
    return
  }
  if (pendingCode) void finishSignup()
}

async function launchSignup() {
  error.value = ''
  pin.value = ''
  status.value = ''
  diagnostics.value = null
  pendingCode = ''
  finishing = false
  sessionEvent = ''
  sessionInfo = { waba_id: '', phone_number_id: '', messaging_account_id: '' }
  if (!config.value?.ready) {
    error.value = 'Save the App ID, configuration ID, and app secret first.'
    return
  }
  busy.value = true
  try {
    await loadFacebookSdk(config.value.app_id, config.value.graph_api_version)
    status.value = 'Finish the Facebook window. Do not close this page.'
    const extras: Record<string, unknown> = {
      setup: {},
      sessionInfoVersion: '3',
    }
    if (keepBusinessApp.value) {
      extras.featureType = 'whatsapp_business_app_onboarding'
    }
    window.FB?.login(
      (response) => {
        const code = response?.authResponse?.code || ''
        if (!code) {
          busy.value = false
          error.value = 'Facebook did not return a signup code.'
          return
        }
        pendingCode = code
        void finishSignup()
      },
      {
        config_id: config.value.config_id,
        response_type: 'code',
        override_default_response_type: true,
        extras,
      },
    )
  } catch (err) {
    busy.value = false
    error.value = errorText(err, 'Could not open Facebook login.')
  }
}

async function finishSignup() {
  if (!pendingCode || finishing) return
  finishing = true
  const started = Date.now()
  while (!sessionInfo.waba_id && Date.now() - started < 4000) {
    await new Promise((resolve) => window.setTimeout(resolve, 200))
  }
  try {
    const result = (await call('nudg.desk_api.complete_embedded_signup', {
      code: pendingCode,
      waba_id: sessionInfo.waba_id || undefined,
      phone_number_id: sessionInfo.phone_number_id || undefined,
      messaging_account_id: sessionInfo.messaging_account_id || undefined,
      business_app: sessionEvent === 'FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING' || keepBusinessApp.value ? 1 : 0,
    })) as {
      account?: string
      account_name?: string
      pin?: string
      warnings?: string[]
      coexistence?: boolean
      ready?: boolean
      health?: 'ready' | 'warning' | 'error'
      issues?: MetaIssue[]
      checks?: MetaChecks
    }
    pin.value = result.coexistence ? '' : result.pin || ''
    const issues = result.issues || []
    const diag: SignupDiagnostics = {
      account: result.account,
      account_name: result.account_name,
      ready: Boolean(result.ready),
      health: result.health || (issues.length ? 'error' : 'ready'),
      issues,
      checks: result.checks || {},
    }
    diagnostics.value = diag

    if (diag.ready && issues.length === 0) {
      status.value = result.coexistence
        ? `Connected ${result.account_name}. Chats from the WhatsApp Business app are copying in. This can take a few minutes.`
        : `Connected ${result.account_name}.`
      toast.success(status.value)
      emit('connected')
    } else {
      status.value = ''
      const firstTitle = issues[0]?.title || errorText((result.warnings || [])[0], 'Action required in Meta before messages will work.')
      toast.warning(firstTitle)
    }
  } catch (err) {
    error.value = errorText(err, 'Could not finish connecting WhatsApp.')
    toast.error(error.value)
  } finally {
    pendingCode = ''
    finishing = false
    busy.value = false
  }
}

async function recheckConnection() {
  const account = diagnostics.value?.account
  if (!account || checking.value) return
  checking.value = true
  try {
    const needsSub = diagnostics.value?.checks?.app_subscribed === false
    const res = (await call('nudg.desk_api.check_whatsapp_connection', {
      account,
      retry_subscribe: needsSub ? 1 : 0,
    })) as SignupDiagnostics
    diagnostics.value = res
    if (res.ready && res.issues.length === 0) {
      status.value = `Connected ${res.account_name || account}. Meta configuration checks passed.`
      toast.success(status.value)
      emit('connected')
    } else {
      toast.warning(res.issues[0]?.title || 'Meta still reports setup issues.')
    }
  } catch (err) {
    toast.error(errorText(err, 'Could not check live Meta status.'))
  } finally {
    checking.value = false
  }
}

function loadFacebookSdk(app: string, version: string) {
  if (window.FB) {
    window.FB.init({ appId: app, autoLogAppEvents: true, xfbml: false, version })
    return Promise.resolve()
  }
  return new Promise<void>((resolve, reject) => {
    window.fbAsyncInit = () => {
      window.FB?.init({ appId: app, autoLogAppEvents: true, xfbml: false, version })
      resolve()
    }
    const script = document.createElement('script')
    script.async = true
    script.crossOrigin = 'anonymous'
    script.src = 'https://connect.facebook.net/en_US/sdk.js'
    script.onerror = () => reject(new Error('Could not load the Facebook SDK.'))
    document.body.appendChild(script)
  })
}
</script>

<template>
  <div>
    <div class="space-y-3">
      <FormControl
        v-model="connectionType"
        type="select"
        label="Connection type"
        :options="connectionOptions"
        :disabled="busy"
        :description="keepBusinessApp ? 'Use this for a number you already use in the Business app.' : 'Use this for a number you want to manage through the Cloud API.'"
      />
      <p v-if="unavailableReason" class="text-xs text-ink-gray-7">{{ unavailableReason }}</p>
      <div class="grid gap-2">
        <Button
          variant="solid"
          theme="blue"
          loading-text="Connecting…"
          :loading="busy"
          :disabled="!config?.ready"
          label="Continue with Facebook"
          @click="launchSignup"
        />
        <Button
          variant="subtle"
          label="Enter existing credentials"
          :disabled="busy"
          @click="emit('manual')"
        />
      </div>
    </div>
    <p v-if="pin" class="mt-1 text-center text-sm font-medium text-ink-gray-8">Two-step PIN: {{ pin }}. Save it. It is not shown again.</p>
    <Alert
      v-if="error"
      theme="red"
      class="mx-auto mt-4 max-w-md"
      :title="error"
      :primary-action="{ label: 'Try again', onClick: () => launchSignup() }"
    />
    <div
      v-if="diagnostics && (!diagnostics.ready || diagnostics.issues.length)"
      class="mx-auto mt-4 max-w-lg space-y-3 rounded-lg border border-outline-amber-2 bg-surface-amber-1 p-4 text-left"
    >
      <div class="flex items-start justify-between gap-2">
        <div>
          <p class="text-sm font-semibold text-ink-gray-9">
            {{ diagnostics.account_name || diagnostics.account }} saved, but Meta setup needs attention
          </p>
          <p class="mt-0.5 text-xs text-ink-gray-7">
            Messages may not send or arrive until these live Meta checks are resolved:
          </p>
        </div>
      </div>

      <div class="flex flex-wrap gap-2 text-xs">
        <span
          class="rounded-full px-2 py-0.5 font-medium"
          :class="diagnostics.checks.app_subscribed ? 'bg-surface-green-2 text-ink-green-7' : 'bg-surface-red-2 text-ink-red-7'"
        >
          Webhook: {{ diagnostics.checks.app_subscribed ? 'Subscribed' : 'Not subscribed' }}
        </span>
        <span
          v-if="diagnostics.checks.phone_status"
          class="rounded-full px-2 py-0.5 font-medium"
          :class="diagnostics.checks.phone_status === 'CONNECTED' ? 'bg-surface-green-2 text-ink-green-7' : 'bg-surface-red-2 text-ink-red-7'"
        >
          Phone: {{ diagnostics.checks.phone_status }}
        </span>
      </div>

      <div class="space-y-2">
        <div
          v-for="(issue, idx) in diagnostics.issues"
          :key="idx"
          class="rounded-md border bg-surface-white p-3"
          :class="issue.severity === 'error' ? 'border-outline-red-2' : 'border-outline-amber-2'"
        >
          <div class="flex items-center justify-between gap-2">
            <p class="text-xs font-semibold text-ink-gray-9">{{ issue.title }}</p>
            <span v-if="issue.code" class="rounded bg-surface-gray-2 px-1.5 py-0.5 text-[11px] font-mono text-ink-gray-7">
              Meta #{{ issue.code }}
            </span>
          </div>
          <p v-if="issue.detail" class="mt-1 text-xs text-ink-gray-7">{{ issue.detail }}</p>
          <p class="mt-1.5 text-xs font-medium text-ink-gray-8">How to fix: {{ issue.action }}</p>
        </div>
      </div>

      <div class="flex flex-wrap items-center justify-end gap-2 pt-1">
        <Button
          variant="subtle"
          size="sm"
          label="Continue anyway"
          @click="emit('connected')"
        />
        <Button
          variant="outline"
          size="sm"
          label="Reconnect with Facebook"
          @click="launchSignup"
        />
        <Button
          v-if="diagnostics.account"
          variant="solid"
          theme="blue"
          size="sm"
          :loading="checking"
          loading-text="Checking…"
          label="Re-check Meta Status"
          @click="recheckConnection"
        />
      </div>
    </div>
  </div>
</template>
