import { ref, shallowRef } from 'vue'
import type {
  EcomAgentPresentation,
  EcomAssistSuggestion,
  EcomPackageSlot,
} from './api'

export interface AgentAttachment {
  id: string
  url: string
  filename: string
  mime?: string
  uploading?: boolean
  localKey?: string
}

export interface AgentImage {
  id?: string
  url: string
  thumbnail_url?: string
  mime?: string
  filename: string
  description: string
}

export interface AgentMessage {
  id: string
  role: 'user' | 'assistant' | 'system'
  content: string
  images?: AgentImage[]
  attachment?: AgentAttachment
  attachments?: AgentAttachment[]
  toolName?: string
  toolStatus?: 'running' | 'done' | 'error'
  toolDetail?: string
  durationMs?: number
  usage?: EcomAssistSuggestion['usage']
  presentation?: EcomAgentPresentation
  timestamp: number
}

export interface AgentPlanState {
  title: string
  package_key: string
  product: Record<string, unknown>
  style_lock: Record<string, unknown>
  conversion_driver: 'visual' | 'pain' | 'emotion' | 'auto'
  reference_states: NonNullable<EcomAssistSuggestion['reference_states']>
  slots: EcomPackageSlot[]
  platform: string
  category: string
  references: string[]
  copy_language: 'en' | 'zh' | 'none'
  text_render_mode: 'ai' | 'overlay'
}

export interface AgentActiveProject {
  id: string
  title: string
  status: string
  slots: Array<{
    slot_key: string
    title: string
    status: string
    has_assets: boolean
  }>
}

export interface AgentLiveTool {
  tool: string
  label: string
  slotKey?: string
}

function createAgentSessionId() {
  return typeof crypto.randomUUID === 'function'
    ? crypto.randomUUID()
    : `agent-${Date.now()}-${Math.random().toString(36).slice(2)}`
}

export const agentSessionId = ref(createAgentSessionId())

export const agentMessages = ref<AgentMessage[]>([])
export const agentSending = ref(false)
export const agentStopRequested = ref(false)
export const agentLiveTools = ref<AgentLiveTool[]>([])
export const agentLiveImages = ref<AgentImage[]>([])
export const agentStreamText = ref('')
export const agentActiveTaskId = ref('')
export const agentActiveController = shallowRef<AbortController | null>(null)
export const agentSessionHydrated = ref(false)
export const agentSessionOwnerId = ref<number | null>(null)
export const agentSessionEpoch = ref(0)

export const agentPlan = ref<AgentPlanState>({
  title: '',
  package_key: 'full',
  product: {},
  style_lock: {},
  conversion_driver: 'auto',
  reference_states: [],
  slots: [],
  platform: 'Temu',
  category: '',
  references: [],
  copy_language: 'zh',
  text_render_mode: 'ai',
})

export const agentActiveProject = ref<AgentActiveProject | null>(null)
export const agentLastResultContext = ref<Record<string, unknown>>({})

let messageSequence = 0

export function nextAgentMessageId(prefix: string) {
  messageSequence += 1
  return `${prefix}-${Date.now()}-${messageSequence}`
}

export function resetAgentImageSession(ownerId: number | null = null) {
  agentSessionEpoch.value += 1
  agentActiveController.value?.abort()
  agentActiveController.value = null
  agentActiveTaskId.value = ''
  agentSending.value = false
  agentStopRequested.value = false
  agentLiveTools.value = []
  agentLiveImages.value = []
  agentStreamText.value = ''
  agentMessages.value = []
  agentPlan.value = {
    title: '',
    package_key: 'full',
    product: {},
    style_lock: {},
    conversion_driver: 'auto',
    reference_states: [],
    slots: [],
    platform: 'Temu',
    category: '',
    references: [],
    copy_language: 'zh',
    text_render_mode: 'ai',
  }
  agentActiveProject.value = null
  agentLastResultContext.value = {}
  agentSessionHydrated.value = false
  agentSessionOwnerId.value = ownerId
  agentSessionId.value = createAgentSessionId()
}

export function restoreAgentSessionId(value: unknown) {
  const sessionId = typeof value === 'string' ? value.trim() : ''
  if (!/^[A-Za-z0-9._:-]{8,180}$/.test(sessionId)) return
  agentSessionId.value = sessionId
}
