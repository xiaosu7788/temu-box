import { ref, shallowRef } from 'vue'
import type {
  EcomAgentPresentation,
  EcomAgentConversationSummary,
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
  mentionAlias?: string
}

export interface AgentImage {
  id?: string
  url: string
  thumbnail_url?: string
  mime?: string
  filename: string
  description: string
  width?: number | null
  height?: number | null
  prompt?: string
  model?: string
  size?: string
  quality?: string
  outputFormat?: string
}

export interface AgentMessage {
  id: string
  role: 'user' | 'assistant' | 'system'
  content: string
  streaming?: boolean
  productContextId?: string
  contextBreak?: boolean
  images?: AgentImage[]
  attachment?: AgentAttachment
  attachments?: AgentAttachment[]
  toolName?: string
  toolStatus?: 'running' | 'done' | 'error'
  toolDetail?: string
  durationMs?: number
  retryTaskId?: string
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

export interface AgentConversationTaskRun {
  taskId: string
  conversationId: string
  controller: AbortController
  assistantMessageId: string
  messageText: string
  referenceId: string
}

export interface AgentTabSyncMessage {
  source: string
  ownerId?: number | null
  type: 'conversation-changed' | 'conversation-deleted'
  summary?: EcomAgentConversationSummary
  conversationIds?: string[]
}

function createAgentSessionId() {
  return typeof crypto.randomUUID === 'function'
    ? crypto.randomUUID()
    : `agent-${Date.now()}-${Math.random().toString(36).slice(2)}`
}

export const agentSessionId = ref(createAgentSessionId())
export const agentProductContextId = ref('')
export const agentConversationId = ref('')
export const agentConversationTitle = ref('新对话')
export const agentConversationRevision = ref(0)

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
export const agentConversationTaskRuns = new Map<string, AgentConversationTaskRun>()
export const deletedAgentConversationIds = new Set<string>()
export const agentTabId = createAgentSessionId()

const agentSyncChannel = typeof window !== 'undefined' && typeof window.BroadcastChannel !== 'undefined'
  ? new window.BroadcastChannel('temu-box-agent-conversations')
  : null

export function broadcastAgentSync(message: Omit<AgentTabSyncMessage, 'source' | 'ownerId'>) {
  agentSyncChannel?.postMessage({
    ...message,
    source: agentTabId,
    ownerId: agentSessionOwnerId.value,
  })
}

export function subscribeAgentSync(listener: (message: AgentTabSyncMessage) => void) {
  if (!agentSyncChannel) return () => undefined
  const handler = (event: MessageEvent<AgentTabSyncMessage>) => {
    const message = event.data
    if (!message || message.source === agentTabId) return
    if (
      typeof message.ownerId === 'number'
      && message.ownerId !== agentSessionOwnerId.value
    ) return
    listener(message)
  }
  agentSyncChannel.addEventListener('message', handler)
  return () => agentSyncChannel.removeEventListener('message', handler)
}

let messageSequence = 0

function createProductContextId() {
  return `context-${createAgentSessionId()}`
}

agentProductContextId.value = createProductContextId()

function emptyAgentPlan(): AgentPlanState {
  return {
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
}

export function nextAgentMessageId(prefix: string) {
  messageSequence += 1
  return `${prefix}-${Date.now()}-${messageSequence}`
}

export function beginAgentProductContext(clearMessages = false) {
  agentSessionEpoch.value += 1
  agentActiveController.value?.abort()
  agentActiveController.value = null
  agentActiveTaskId.value = ''
  agentSending.value = false
  agentStopRequested.value = false
  agentLiveTools.value = []
  agentLiveImages.value = []
  agentStreamText.value = ''
  if (clearMessages) agentMessages.value = []
  agentPlan.value = emptyAgentPlan()
  agentActiveProject.value = null
  agentLastResultContext.value = {}
  agentSessionId.value = createAgentSessionId()
  agentProductContextId.value = createProductContextId()
}

export function resetAgentImageSession(ownerId: number | null = null) {
  for (const run of agentConversationTaskRuns.values()) run.controller.abort()
  agentConversationTaskRuns.clear()
  deletedAgentConversationIds.clear()
  beginAgentProductContext(true)
  agentConversationId.value = ''
  agentConversationTitle.value = '新对话'
  agentConversationRevision.value = 0
  agentSessionHydrated.value = false
  agentSessionOwnerId.value = ownerId
}

export function restoreAgentSessionId(value: unknown) {
  const sessionId = typeof value === 'string' ? value.trim() : ''
  if (!/^[A-Za-z0-9._:-]{8,180}$/.test(sessionId)) return
  agentSessionId.value = sessionId
}

export function restoreAgentProductContextId(value: unknown, fallback = ''): string {
  const candidates = [value, fallback]
  for (const candidate of candidates) {
    const contextId = typeof candidate === 'string' ? candidate.trim() : ''
    if (/^[A-Za-z0-9._:-]{1,180}$/.test(contextId)) {
      agentProductContextId.value = contextId
      return contextId
    }
  }
  return agentProductContextId.value
}
