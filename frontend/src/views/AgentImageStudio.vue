<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  ChatDotRound,
  Check,
  Clock,
  Close,
  CollectionTag,
  CopyDocument,
  Delete,
  Download,
  EditPen,
  Finished,
  InfoFilled,
  Link,
  MagicStick,
  Menu,
  MoreFilled,
  Picture,
  Plus,
  Promotion,
  Search,
  Setting,
  UploadFilled,
  UserFilled,
  VideoPause,
} from '@element-plus/icons-vue'
import ImageWorkbenchModes from '../components/ImageWorkbenchModes.vue'
import { renderChatMarkdown } from '../chatMarkdown'
import { downloadBlob } from '../imageGalleryArchive'
import { imageFileToWebp } from '../imageReferenceUpload'
import {
  cancelEcommerceAssistTask,
  createImagePreset,
  createEcommerceAgentConversation,
  createEcommerceAssistTask,
  deleteImageUpload,
  deleteImagePreset,
  deleteEcommerceAgentConversations,
  generateEcommerceChatSlot,
  getEcommerceAgentConversation,
  getEcommerceAgentConversations,
  getEcommerceCatalog,
  getEcommerceChatDraft,
  getEcommerceLibraries,
  getEcommerceAssistTask,
  getEcommerceProject,
  getImageJob,
  getImageAvailability,
  getImageMaterials,
  getImagePresets,
  getMe,
  markImageMaterialsUsed,
  optimizeEcommercePrompt,
  renameEcommerceAgentConversation,
  retryEcommerceAssistTask,
  saveImageAssetsAsMaterials,
  saveEcommerceAgentConversation,
  saveEcommerceChatDraft,
  streamEcommerceAssistTask,
  uploadImageMaterial,
  uploadImageReference,
} from '../api'
import type {
  EcomAgentGeneratedResult,
  EcomAgentConversation,
  EcomAgentConversationSummary,
  EcomAssistSuggestion,
  EcomAssistTask,
  EcomChatMessage,
  EcomProject,
  EcomStylePreset,
  EcomTemplate,
  ImagePreset,
  ImageMaterial,
} from '../api'
import { chooseDialogAction, confirmAction, notifyError, notifySuccess, promptText } from '../feedback'
import {
  agentActiveController,
  agentActiveProject,
  agentActiveTaskId,
  agentConversationId,
  agentConversationRevision,
  agentConversationTaskRuns,
  agentConversationTitle,
  agentLastResultContext,
  agentLiveImages,
  agentLiveTools,
  agentMessages,
  agentPlan,
  agentProductContextId,
  agentSending,
  agentSessionHydrated,
  agentSessionEpoch,
  agentSessionId,
  agentSessionOwnerId,
  agentStopRequested,
  agentStreamText,
  beginAgentProductContext,
  broadcastAgentSync,
  deletedAgentConversationIds,
  nextAgentMessageId,
  resetAgentImageSession,
  restoreAgentProductContextId,
  restoreAgentSessionId,
  subscribeAgentSync,
} from '../agentImageSession'
import type {
  AgentActiveProject,
  AgentAttachment,
  AgentConversationTaskRun,
  AgentImage,
  AgentMessage,
  AgentPlanState,
  AgentTabSyncMessage,
} from '../agentImageSession'

const welcomeText = [
  '输入提示词直接生成图片。',
  '提到电商、主图、详情页、套图等需求时，会自动调用电商生图能力。',
].join('\n')

const MESSAGE_PAGE_SIZE = 50
const CONVERSATION_PAGE_SIZE = 30
const INTERNAL_AGENT_TOOLS = new Set(['get_template', 'generate_image', 'submit_result'])
const AGENT_IMAGE_MODEL_STORAGE_KEY = 'temu-box:agent-image-model'
const DEFAULT_IMAGE_SIZES = ['1:1', '3:4', '4:3', '16:9', '9:16']
const DEFAULT_IMAGE_QUALITIES = ['auto', 'low', 'medium', 'high']
const DEFAULT_IMAGE_FORMATS = ['png', 'jpeg', 'webp']

let uploadSequence = 0
let disposed = false
let draftSavePending = false
let draftSavePersist = false
let draftSaveInFlight: Promise<void> | null = null
let stopAgentSync: (() => void) | null = null
let composerMentionStart = 0
let composerMentionEnd = 0

const configured = ref(true)
const ecommerceAgentConfigured = ref(false)
const sending = agentSending
const stopRequested = agentStopRequested
const input = ref('')
const imageAvailability = ref<any>(null)
const chatRouteMode = ref<'auto' | 'image' | 'ecommerce'>('auto')
const selectedImageModel = ref(readStoredAgentImageModel())
const imageSize = ref('')
const imageQuality = ref('auto')
const imageFormat = ref('png')
const imageCount = ref(1)
const promptOptimizing = ref(false)
const draggingFiles = ref(false)
const composerMentionMode = ref(false)
const composerBoxRef = ref<HTMLElement | null>(null)
const localConversationRunningIds = ref<string[]>([])
const readConversationTaskIds = ref<string[]>([])
const stoppingConversationIds = ref<string[]>([])
const attachments = ref<AgentAttachment[]>([])
const uploading = computed(() => attachments.value.some((item) => item.uploading))
const fileInput = ref<HTMLInputElement | null>(null)
const assetPanelOpen = ref(false)
const assetPanelTab = ref<'conversation' | 'media' | 'mine' | 'library'>('conversation')
const assetPromptSearch = ref('')
const assetBusyKey = ref('')
const assetPromptSaving = ref(false)
const materialLoading = ref(false)
const materialUploading = ref(false)
const materialSort = ref<'recent' | 'used'>('recent')
const materialItems = ref<ImageMaterial[]>([])
const materialTotal = ref(0)
const materialFileInput = ref<HTMLInputElement | null>(null)
const conversationAssetRefs = ref<Record<string, string>>({})
const imagePresets = ref<ImagePreset[]>([])
const ecomStylePresets = ref<EcomStylePreset[]>([])
const ecomTemplates = ref<EcomTemplate[]>([])
const promptLibraryLoaded = ref(false)
const promptLibraryLoading = ref(false)
const messagesEl = ref<HTMLElement | null>(null)
const historyOpen = ref(true)
const conversations = ref<EcomAgentConversationSummary[]>([])
const conversationLoading = ref(false)
const conversationLoadingMore = ref(false)
const conversationHasMore = ref(false)
const conversationTotal = ref(0)
const loadingOlderMessages = ref(false)
const conversationManaging = ref(false)
const switchingConversation = ref(false)
const selectedConversationIds = ref<string[]>([])
const renamingConversationId = ref('')
const renamingConversationTitle = ref('')
const conversationBusy = ref(false)
const conversationConflict = ref(false)
const showScrollToBottom = ref(false)
const followLatest = ref(true)
const hiddenMessageCount = ref(0)
const waitingElapsed = ref(0)
const waitingStage = ref('')
const waitingConnection = ref<'connected' | 'reconnecting' | 'reconnected'>('connected')
const selectedGalleryIndex = ref<Record<string, number>>({})
const loadedImageKeys = ref<Record<string, boolean>>({})
let waitingTimer: number | null = null
let waitingStartedAt = 0
let lastScrollTop = 0
let scrollProgrammaticUntil = 0
const resultStripRefs = new Map<string, HTMLElement>()
const conversationTaskRuns = agentConversationTaskRuns
const deletedConversationIds = deletedAgentConversationIds
const messages = agentMessages
const liveTools = agentLiveTools
const liveImages = agentLiveImages
const streamText = agentStreamText
const activeProject = agentActiveProject
const lastResultContext = agentLastResultContext
if (!messages.value.length) messages.value = [welcomeMessage()]

const canSend = computed(() => configured.value
  && Boolean(input.value.trim())
  && !sending.value
  && !promptOptimizing.value
  && !conversationConflict.value
  && !uploading.value
  && (chatRouteMode.value !== 'ecommerce' || ecommerceAgentConfigured.value))
const selectedAgentLogicalModel = computed(() => (
  imageAvailability.value?.logical_models?.find(
    (item: any) => item.id === selectedImageModel.value,
  ) || null
))
const agentModelCapabilities = computed(() => selectedAgentLogicalModel.value?.capabilities || {})
const agentModelOptions = computed<Array<{
  value: string
  label: string
  compactLabel: string
}>>(() => {
  const logicalModels = imageAvailability.value?.logical_models || []
  if (logicalModels.length) {
    return logicalModels.map((item: any) => {
      const id = String(item.id || '').trim()
      const nickname = String(item.nickname || '').trim()
      return {
        value: id,
        label: nickname && nickname !== id ? `${nickname} · ${id}` : id,
        compactLabel: nickname || id,
      }
    })
  }
  return (imageAvailability.value?.models || [imageAvailability.value?.model || ''])
    .filter(Boolean)
    .map((item: string) => ({ value: item, label: item, compactLabel: item }))
})
const agentSizeOptions = computed(() => (
  agentModelCapabilities.value.sizes?.length
    ? agentModelCapabilities.value.sizes
    : DEFAULT_IMAGE_SIZES
))
const agentQualityOptions = computed(() => (
  agentModelCapabilities.value.qualities?.length
    ? agentModelCapabilities.value.qualities
    : DEFAULT_IMAGE_QUALITIES
))
const agentFormatOptions = computed(() => (
  agentModelCapabilities.value.output_formats?.length
    ? agentModelCapabilities.value.output_formats
    : DEFAULT_IMAGE_FORMATS
))
const agentMaxImageCount = computed(() => Math.max(1, Math.min(
  Number(imageAvailability.value?.policy?.max_images_per_job || 4),
  Number(agentModelCapabilities.value.max_images_per_job || 4),
)))
const composerModeLabel = computed(() => ({
  auto: '自动识别',
  image: '普通生图',
  ecommerce: '电商生图',
}[chatRouteMode.value]))
const composerModelLabel = computed(() => (
  agentModelOptions.value.find((item) => item.value === selectedImageModel.value)?.compactLabel
  || '生图模型'
))
const composerModelFullLabel = computed(() => (
  agentModelOptions.value.find((item) => item.value === selectedImageModel.value)?.label
  || composerModelLabel.value
))
const composerQualityLabels: Record<string, string> = {
  auto: '自动',
  low: '低',
  medium: '中',
  high: '高',
}
const resultQualityLabels: Record<string, string> = {
  auto: '智能',
  low: '基础',
  medium: '标准',
  high: '高清',
}
const liveSelectedImage = computed(() => selectedGalleryImage('__live__', liveImages.value))
const liveModelLabel = computed(() => liveSelectedImage.value?.model || '')
const liveSizeLabel = computed(() => (
  liveSelectedImage.value?.size
  || (liveSelectedImage.value?.width && liveSelectedImage.value?.height
    ? `${liveSelectedImage.value.width}×${liveSelectedImage.value.height}`
    : '')
))
const liveQualityLabel = computed(() => {
  const quality = liveSelectedImage.value?.quality || ''
  return quality ? (resultQualityLabels[quality] || quality) : ''
})

function readStoredAgentImageModel() {
  try {
    return localStorage.getItem(AGENT_IMAGE_MODEL_STORAGE_KEY) || ''
  } catch {
    return ''
  }
}

function normalizeAgentImageParams() {
  if (imageSize.value && !agentSizeOptions.value.includes(imageSize.value)) {
    imageSize.value = ''
  }
  if (!agentQualityOptions.value.includes(imageQuality.value)) {
    imageQuality.value = agentQualityOptions.value.includes('auto')
      ? 'auto'
      : (agentQualityOptions.value[0] || 'auto')
  }
  if (!agentFormatOptions.value.includes(imageFormat.value)) {
    imageFormat.value = agentFormatOptions.value[0] || 'png'
  }
  imageCount.value = Math.min(
    Math.max(1, Number(imageCount.value) || 1),
    agentMaxImageCount.value,
  )
}

function ensureAgentImageModel() {
  if (!agentModelOptions.value.some((item) => item.value === selectedImageModel.value)) {
    selectedImageModel.value = (
      imageAvailability.value?.default_model_id
      || agentModelOptions.value[0]?.value
      || ''
    )
  }
  normalizeAgentImageParams()
}

function handleComposerModeCommand(command: 'auto' | 'image' | 'ecommerce') {
  if (command === 'ecommerce' && !ecommerceAgentConfigured.value) return
  chatRouteMode.value = command
  saveComposerSettings()
}

function handleComposerModelCommand(command: string) {
  selectedImageModel.value = command
  try {
    localStorage.setItem(AGENT_IMAGE_MODEL_STORAGE_KEY, command)
  } catch {
    // Browser storage can be unavailable in privacy mode.
  }
  normalizeAgentImageParams()
  saveComposerSettings()
}

function generationSettingsPayload() {
  return {
    mode: chatRouteMode.value,
    model: selectedImageModel.value,
    size: imageSize.value,
    quality: imageQuality.value,
    output_format: imageFormat.value,
    count: imageCount.value,
  }
}

function applyConversationGenerationSettings(rawState: Record<string, unknown>) {
  const raw = rawState.generation_settings
  if (!raw || typeof raw !== 'object') return
  const settings = raw as Record<string, unknown>
  const mode = typeof settings.mode === 'string' ? settings.mode : ''
  if (
    mode === 'auto'
    || mode === 'image'
    || (mode === 'ecommerce' && ecommerceAgentConfigured.value)
  ) {
    chatRouteMode.value = mode
  }
  const model = typeof settings.model === 'string' ? settings.model : ''
  if (model && agentModelOptions.value.some((item) => item.value === model)) {
    selectedImageModel.value = model
  } else {
    ensureAgentImageModel()
  }
  if (typeof settings.size === 'string') imageSize.value = settings.size
  if (typeof settings.quality === 'string') imageQuality.value = settings.quality
  if (typeof settings.output_format === 'string') imageFormat.value = settings.output_format
  if (typeof settings.count === 'number') imageCount.value = settings.count
  normalizeAgentImageParams()
}

function saveComposerSettings() {
  if (!sending.value && !conversationBusy.value) void saveDraft()
}

async function optimizeAgentPrompt() {
  const prompt = input.value.trim()
  if (
    !prompt
    || promptOptimizing.value
    || sending.value
    || uploading.value
  ) return
  promptOptimizing.value = true
  try {
    input.value = await optimizeEcommercePrompt(prompt, chatRouteMode.value)
    notifySuccess('提示词已优化')
  } catch (error) {
    notifyError(error)
  } finally {
    promptOptimizing.value = false
  }
}
const allConversationsSelected = computed(() => (
  conversations.value.length > 0
  && selectedConversationIds.value.length === conversations.value.length
))
const visibleMessages = computed(() => {
  const hidden = Math.max(0, Math.min(hiddenMessageCount.value, messages.value.length))
  return messages.value.slice(hidden)
})
const hasStreamingAssistant = computed(() => messages.value.some((message) => message.streaming))
const hasOlderMessages = computed(() => hiddenMessageCount.value > 0)
const conversationAssets = computed(() => {
  const seen = new Set<string>()
  const assets: Array<AgentImage & { key: string; contextId?: string }> = []
  const add = (image: AgentImage, contextId?: string) => {
    const key = image.id || image.url
    if (!key || seen.has(key)) return
    seen.add(key)
    assets.push({ ...image, key, ...(contextId ? { contextId } : {}) })
  }
  for (const message of messages.value) {
    for (const image of message.images || []) add(image, message.productContextId)
  }
  for (const image of liveImages.value) add(image, agentProductContextId.value)
  return assets.reverse()
})
const myPrompts = computed(() => imagePresets.value.filter((item) => !item.system))
const systemPrompts = computed(() => imagePresets.value.filter((item) => item.system))
const normalizedPromptSearch = computed(() => assetPromptSearch.value.trim().toLowerCase())
const filteredMyPrompts = computed(() => filterPrompts(myPrompts.value))
const filteredSystemPrompts = computed(() => filterPrompts(systemPrompts.value))
const filteredStylePresets = computed(() => {
  const keyword = normalizedPromptSearch.value
  if (!keyword) return ecomStylePresets.value
  return ecomStylePresets.value.filter((item) => {
    const text = `${item.name} ${item.style_lock.visual_direction} ${item.style_lock.lighting} ${item.style_lock.background}`.toLowerCase()
    return text.includes(keyword)
  })
})
const filteredTemplates = computed(() => {
  const keyword = normalizedPromptSearch.value
  if (!keyword) return ecomTemplates.value
  return ecomTemplates.value.filter((item) => {
    const text = `${item.name} ${(item.keywords || []).join(' ')} ${(item.trigger_phrases || []).join(' ')}`.toLowerCase()
    return text.includes(keyword)
  })
})
const waitingCopy = computed(() => {
  if (waitingConnection.value === 'reconnecting') return '连接暂时中断，任务仍在后台继续'
  if (waitingConnection.value === 'reconnected') return '连接已恢复，继续处理'
  if (liveImages.value.length) return '图片已生成，正在整理结果'
  if (streamText.value) return '正在生成回复'
  if (waitingStage.value) return waitingStage.value
  if (waitingElapsed.value >= 60) return '仍在处理，请稍候'
  return '正在理解需求'
})

function filterPrompts(items: ImagePreset[]) {
  const keyword = normalizedPromptSearch.value
  if (!keyword) return items
  return items.filter((item) => `${item.name} ${item.prompt}`.toLowerCase().includes(keyword))
}

function welcomeMessage(): AgentMessage {
  return {
    id: 'welcome',
    role: 'assistant',
    content: welcomeText,
    productContextId: agentProductContextId.value,
    timestamp: Date.now(),
  }
}

function currentContextMessage(message: Omit<AgentMessage, 'productContextId'>): AgentMessage {
  return {
    ...message,
    productContextId: agentProductContextId.value,
  }
}

function hasCurrentProductContext() {
  const productHasContent = Object.values(agentPlan.value.product || {}).some((value) => {
    if (Array.isArray(value)) return value.length > 0
    if (typeof value === 'string') return value.trim().length > 0
    if (value && typeof value === 'object') return Object.keys(value).length > 0
    return Boolean(value)
  })
  return Boolean(
    agentPlan.value.references.length
    || productHasContent
    || agentPlan.value.slots.length
    || activeProject.value
    || messages.value.some((message) => (
      message.productContextId === agentProductContextId.value
      && !message.contextBreak
      && message.id !== 'welcome'
      && (
        message.attachments?.length
        || message.images?.length
        || message.presentation?.results?.length
      )
    )),
  )
}

function messageAttachments(message: AgentMessage) {
  if (message.attachments?.length) return message.attachments
  return message.attachment ? [message.attachment] : []
}

function errorText(error: unknown) {
  const raw = error instanceof Error ? error.message : String(error || '请求失败')
  const response = (error as { response?: { status?: number; data?: { detail?: unknown } } })?.response
  const detail = response?.data?.detail
  const serverText = typeof detail === 'string'
    ? detail
    : typeof (detail as { message?: unknown } | undefined)?.message === 'string'
      ? String((detail as { message: string }).message)
      : ''
  const text = serverText || raw
  const status = Number(response?.status || 0)
  if (status === 429 || /429|rate limit|too many requests|请求过于频繁/i.test(text)) {
    return '模型请求过于频繁，请稍后重试或切换其他模型。'
  }
  if (status === 524 || /524|请求超时|timed?\s*out|timeout/i.test(text)) {
    return '模型响应超时，当前任务可以原地重试或切换其他模型。'
  }
  if (/JSON.*(?:解析|解析失败|无法解析)|invalid json|unexpected token|jsondecode/i.test(text)) {
    return '策划模型返回的内容格式异常，可以直接重试。'
  }
  if ([502, 503, 504].includes(status) || /bad gateway|service unavailable/i.test(text)) {
    return '上游模型服务暂时不可用，请稍后重试。'
  }
  if (/未配置模型|not found.*model|model.*not found|分组中未配置模型/i.test(text)) {
    return '当前渠道没有可用模型，请切换模型或检查后台渠道配置。'
  }
  return text
}

function toChatMessage(message: AgentMessage): EcomChatMessage | null {
  if (message.role === 'system') {
    if (!message.content && !message.toolName && !message.toolDetail) return null
    return {
      role: message.toolName ? 'tool' : 'system',
      content: message.toolName ? '' : message.content,
      ...(message.productContextId ? { productContextId: message.productContextId } : {}),
      ...(message.contextBreak ? { contextBreak: true } : {}),
      ...(message.toolName ? { toolName: message.toolName } : {}),
      ...(message.toolStatus ? { toolStatus: message.toolStatus } : {}),
      ...(message.toolDetail ? { toolDetail: message.toolDetail } : {}),
      ...(message.durationMs ? { durationMs: message.durationMs } : {}),
      ...(message.retryTaskId ? { retryTaskId: message.retryTaskId } : {}),
    }
  }
  if (message.streaming) return null
  if (!message.content && !message.images?.length) return null
  const pendingAttachments = message.attachments?.length
    ? message.attachments
    : message.attachment
      ? [message.attachment]
      : []
  return {
    role: message.role,
    content: message.content,
    createdAt: message.timestamp,
    ...(message.productContextId ? { productContextId: message.productContextId } : {}),
    ...(message.role === 'user' && pendingAttachments.length ? {
      attachments: pendingAttachments
        .filter((item) => item.id && item.url)
        .map((item) => ({
          id: item.id,
          url: item.url,
          filename: item.filename,
        })),
    } : {}),
    ...(message.durationMs ? { durationMs: message.durationMs } : {}),
    ...(message.usage ? { usage: message.usage } : {}),
    ...(message.presentation ? { presentation: message.presentation } : {}),
  }
}

function fromChatMessage(message: EcomChatMessage, fallbackContextId = ''): AgentMessage | null {
  if (!message || !['user', 'assistant', 'tool', 'system'].includes(message.role)) return null
  const productContextId = message.productContextId || fallbackContextId
  if (message.role === 'tool') {
    if (INTERNAL_AGENT_TOOLS.has(message.toolName || '')) return null
    return {
      id: nextAgentMessageId('tool'),
      role: 'system',
      content: '',
      ...(productContextId ? { productContextId } : {}),
      toolName: message.toolName || 'tool',
      toolStatus: message.toolStatus || 'done',
      toolDetail: message.toolDetail || '',
      durationMs: message.durationMs,
      timestamp: Date.now(),
    }
  }
  if (message.role === 'system') {
    return {
      id: nextAgentMessageId('system'),
      role: 'system',
      content: message.content,
      ...(productContextId ? { productContextId } : {}),
      ...(message.contextBreak ? { contextBreak: true } : {}),
      ...(message.retryTaskId ? { retryTaskId: message.retryTaskId } : {}),
      timestamp: message.createdAt || Date.now(),
    }
  }
  const restoredImages = message.presentation?.results.flatMap((result) => (
    (result.assets || []).map((asset) => ({
      id: asset.id,
      url: asset.url,
      thumbnail_url: asset.thumbnail_url,
      mime: asset.mime,
      filename: asset.filename || asset.id || 'image',
      description: `${result.title || result.slot_key || '图片'} · ${result.status}`,
      width: asset.width ?? null,
      height: asset.height ?? null,
      prompt: result.prompt || '',
      model: result.model || '',
      size: result.size || '',
      quality: result.quality || '',
      outputFormat: result.output_format || '',
    }))
  )) || []
  const restoredAttachments = message.attachments?.length
    ? message.attachments
    : message.attachment
      ? [message.attachment]
      : []
  return {
    id: nextAgentMessageId(message.role),
    role: message.role,
    content: message.content,
    ...(productContextId ? { productContextId } : {}),
    ...(message.role === 'user' && restoredAttachments.length ? {
      attachments: cloneValue(restoredAttachments),
    } : {}),
    ...(restoredImages.length ? { images: restoredImages } : {}),
    ...(message.presentation ? { presentation: message.presentation } : {}),
    usage: message.usage,
    durationMs: message.durationMs,
    timestamp: message.createdAt || Date.now(),
  }
}

function upsertConversationSummary(summary: EcomAgentConversationSummary) {
  const index = conversations.value.findIndex((item) => item.id === summary.id)
  if (index >= 0) {
    const previous = conversations.value[index]
    if (previous.revision > summary.revision) return
    conversations.value.splice(index, 1, {
      ...summary,
      ...(summary.running_task_id
        ? {}
        : previous.running_task_id
          ? { running_task_id: previous.running_task_id }
          : {}),
      ...(summary.latest_task_id || !previous.latest_task_id ? {} : {
        latest_task_id: previous.latest_task_id,
        ...(previous.latest_task_status ? { latest_task_status: previous.latest_task_status } : {}),
        ...(previous.latest_task_finished_at
          ? { latest_task_finished_at: previous.latest_task_finished_at }
          : {}),
      }),
    })
  } else {
    conversations.value.push(summary)
    conversationTotal.value += 1
  }
  conversations.value.sort((left, right) => right.updated_at.localeCompare(left.updated_at))
  if (summary.id === agentConversationId.value) {
    agentConversationTitle.value = summary.title
  }
}

function setConversationRunning(conversationId: string, running: boolean) {
  if (!conversationId) return
  const current = new Set(localConversationRunningIds.value)
  if (running) current.add(conversationId)
  else current.delete(conversationId)
  localConversationRunningIds.value = [...current]
  const summary = conversations.value.find((item) => item.id === conversationId)
  if (summary && !running && !summary.running_task_id) return
  if (summary && running && !summary.running_task_id) {
    summary.running_task_id = 'local'
  } else if (summary && !running) {
    delete summary.running_task_id
  }
}

function readTaskStorageKey(ownerId: number | null = agentSessionOwnerId.value) {
  return ownerId ? `temu-box:agent-read-tasks:${ownerId}` : ''
}

function loadReadConversationTasks(ownerId: number) {
  try {
    const raw = localStorage.getItem(readTaskStorageKey(ownerId))
    const parsed = raw ? JSON.parse(raw) : []
    readConversationTaskIds.value = Array.isArray(parsed)
      ? parsed.filter((item): item is string => typeof item === 'string').slice(-500)
      : []
  } catch {
    readConversationTaskIds.value = []
  }
}

function markConversationTaskRead(taskId: string) {
  if (!taskId || readConversationTaskIds.value.includes(taskId)) return
  readConversationTaskIds.value = [...readConversationTaskIds.value, taskId].slice(-500)
  const key = readTaskStorageKey()
  if (!key) return
  try {
    localStorage.setItem(key, JSON.stringify(readConversationTaskIds.value))
  } catch {
    // Read markers remain available for the current page when storage is unavailable.
  }
}

function updateConversationLatestTask(
  conversationId: string,
  taskId: string,
  status: EcomAgentConversationSummary['latest_task_status'],
) {
  const summary = conversations.value.find((item) => item.id === conversationId)
  if (!summary) return
  summary.latest_task_id = taskId
  summary.latest_task_status = status
  summary.latest_task_finished_at = new Date().toISOString()
}

function conversationTaskState(item: EcomAgentConversationSummary) {
  if (isConversationRunning(item.id)) return 'running'
  const taskId = item.latest_task_id || ''
  if (!taskId || readConversationTaskIds.value.includes(taskId)) return ''
  if (item.latest_task_status === 'succeeded') return 'succeeded'
  if (item.latest_task_status === 'failed') return 'failed'
  return ''
}

function isConversationRunning(conversationId: string) {
  return localConversationRunningIds.value.includes(conversationId)
    || Boolean(conversations.value.find((item) => item.id === conversationId)?.running_task_id)
}

function responseErrorCode(error: unknown) {
  const detail = (error as {
    response?: { data?: { detail?: { code?: unknown } } }
  })?.response?.data?.detail
  return detail && typeof detail.code === 'string' ? detail.code : ''
}

function markConversationConflict(conversationId: string, error: unknown) {
  if (responseErrorCode(error) !== 'IMAGE_ECOM_CONVERSATION_CONFLICT') return false
  if (agentConversationId.value === conversationId) {
    if (!conversationConflict.value) {
      notifyError(new Error('对话已在其他窗口更新，请加载最新内容'))
    }
    conversationConflict.value = true
  } else {
    console.warn('后台对话发生版本冲突', conversationId)
    void loadConversationList(false)
  }
  return true
}

async function refreshConflictedConversation() {
  const conversationId = agentConversationId.value
  if (!conversationId || sending.value || conversationBusy.value) return
  conversationBusy.value = true
  try {
    const current = await getEcommerceAgentConversation(conversationId)
    if (agentConversationId.value !== conversationId) return
    agentConversationTitle.value = current.title
    const activeTaskId = applyConversationSnapshot(
      current.messages || [],
      current.state || {},
      current.revision,
    )
    conversationConflict.value = false
    if (activeTaskId) await resumeActiveTask(activeTaskId)
    else await scrollToBottom(true)
    notifySuccess('已加载最新对话')
  } catch (error) {
    notifyError(error)
  } finally {
    conversationBusy.value = false
  }
}

function applyConversationRevision(summary: EcomAgentConversationSummary, broadcast = true) {
  if (summary.id === agentConversationId.value) {
    agentConversationRevision.value = Math.max(agentConversationRevision.value, summary.revision)
  }
  upsertConversationSummary(summary)
  if (broadcast) broadcastAgentSync({ type: 'conversation-changed', summary })
}

async function persistDraft(persistConversation = true) {
  if (conversationConflict.value && agentConversationId.value) return
  const payload = messages.value
    .map(toChatMessage)
    .filter((message): message is EcomChatMessage => Boolean(message))
  if (!payload.length) return
  const conversationId = agentConversationId.value
  try {
    const saved = await saveEcommerceChatDraft(payload, {
      ...(conversationId ? { conversation_id: conversationId } : {}),
      plan: agentPlan.value,
      session_id: agentSessionId.value,
      product_context_id: agentProductContextId.value,
      generation_settings: generationSettingsPayload(),
      ...(activeProject.value ? { active_project: activeProject.value } : {}),
      ...(Object.keys(lastResultContext.value).length ? { result_context: lastResultContext.value } : {}),
      ...(agentActiveTaskId.value ? { active_assist_task_id: agentActiveTaskId.value } : {}),
    }, conversationId ? agentConversationRevision.value : undefined, persistConversation && Boolean(conversationId))
    if (saved.conversation) applyConversationRevision(saved.conversation)
  } catch (error) {
      if (!conversationId || !markConversationConflict(conversationId, error)) {
      console.warn('保存 Agent 对话失败', error)
    }
  }
}

function saveDraft(options: { persistConversation?: boolean } = {}) {
  draftSavePending = true
  draftSavePersist = draftSavePersist || options.persistConversation !== false
  if (!draftSaveInFlight) {
    draftSaveInFlight = (async () => {
      try {
        while (draftSavePending) {
          draftSavePending = false
          const persistConversation = draftSavePersist
          draftSavePersist = false
          await persistDraft(persistConversation)
        }
      } finally {
        draftSaveInFlight = null
      }
    })()
  }
  return draftSaveInFlight
}

async function scrollToBottom(
  force = false,
  behavior: ScrollBehavior = 'auto',
) {
  await nextTick()
  const element = messagesEl.value
  if (!element) return
  if (force || followLatest.value) {
    followLatest.value = true
    showScrollToBottom.value = false
    scrollProgrammaticUntil = performance.now() + (behavior === 'smooth' ? 360 : 80)
    if (behavior === 'smooth') {
      element.scrollTo({ top: element.scrollHeight, behavior: 'smooth' })
    } else {
      element.scrollTop = element.scrollHeight
    }
  }
}

function onMessagesScroll() {
  const element = messagesEl.value
  if (!element) return
  if (performance.now() < scrollProgrammaticUntil) {
    lastScrollTop = element.scrollTop
    return
  }
  const distanceFromLatest = Math.max(
    0,
    element.scrollHeight - element.scrollTop - element.clientHeight,
  )
  const scrollingUp = element.scrollTop < lastScrollTop - 3
  if (distanceFromLatest <= 4) {
    followLatest.value = true
    showScrollToBottom.value = false
  } else if (scrollingUp && distanceFromLatest > 48) {
    followLatest.value = false
    showScrollToBottom.value = true
  } else if (!followLatest.value) {
    showScrollToBottom.value = true
  }
  lastScrollTop = element.scrollTop
}

function formatWaitingTime(seconds: number) {
  const total = Math.max(0, Math.floor(seconds))
  const minutes = Math.floor(total / 60)
  const remaining = total % 60
  if (minutes) return `${minutes}分${remaining ? `${remaining}秒` : ''}`
  return `${remaining}秒`
}

function startWaitingTimer(startedAtMs?: number) {
  if (waitingTimer !== null) window.clearInterval(waitingTimer)
  const now = Date.now()
  waitingStartedAt = startedAtMs && Number.isFinite(startedAtMs)
    ? Math.min(now, startedAtMs)
    : now
  waitingElapsed.value = Math.max(0, Math.floor((now - waitingStartedAt) / 1000))
  waitingStage.value = ''
  waitingConnection.value = 'connected'
  waitingTimer = window.setInterval(() => {
    waitingElapsed.value = Math.max(0, Math.floor((Date.now() - waitingStartedAt) / 1000))
  }, 1000)
}

function stopWaitingTimer() {
  if (waitingTimer !== null) {
    window.clearInterval(waitingTimer)
    waitingTimer = null
  }
  waitingStage.value = ''
}

function imageFromAsset(
  asset: {
    id?: string
    url: string
    thumbnail_url?: string
    mime?: string
    filename?: string
    width?: number | null
    height?: number | null
  },
  description: string,
  meta: {
    prompt?: string
    model?: string
    size?: string
    quality?: string
    outputFormat?: string
  } = {},
): AgentImage {
  return {
    id: asset.id,
    url: asset.url,
    thumbnail_url: asset.thumbnail_url,
    mime: asset.mime,
    filename: asset.filename || asset.id || 'image',
    description,
    width: asset.width ?? null,
    height: asset.height ?? null,
    ...(meta.prompt ? { prompt: meta.prompt } : {}),
    ...(meta.model ? { model: meta.model } : {}),
    ...(meta.size ? { size: meta.size } : {}),
    ...(meta.quality ? { quality: meta.quality } : {}),
    ...(meta.outputFormat ? { outputFormat: meta.outputFormat } : {}),
  }
}

function cloneValue<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T
}

function currentPlanPayload(
  referenceIds: string[],
  referenceAliases: Array<{ token: string; reference_id: string; filename: string }> = [],
) {
  const references = [...new Set([
    ...agentPlan.value.references,
    ...referenceIds.filter(Boolean),
  ])].slice(-8)
  return {
    product_context_id: agentProductContextId.value,
    title: agentPlan.value.title,
    package_key: agentPlan.value.package_key,
    product: cloneValue(agentPlan.value.product),
    style_lock: cloneValue(agentPlan.value.style_lock),
    conversion_driver: agentPlan.value.conversion_driver,
    reference_states: cloneValue(agentPlan.value.reference_states),
    slots: cloneValue(agentPlan.value.slots),
    references,
    platform: agentPlan.value.platform,
    category: agentPlan.value.category,
    copy_language: agentPlan.value.copy_language,
    allow_text_only: true,
    text_render_mode: agentPlan.value.text_render_mode,
    chat_mode: chatRouteMode.value,
    model: selectedImageModel.value,
    size: imageSize.value,
    quality: imageQuality.value,
    output_format: imageFormat.value,
    count: imageCount.value,
    ...(referenceAliases.length ? { reference_aliases: referenceAliases } : {}),
  }
}

function artifactFromProjectSlot(project: EcomProject, slot: EcomProject['slots'][number]): EcomAgentGeneratedResult {
  return {
    kind: 'slot',
    project_id: project.id,
    slot_key: slot.slot_key,
    job_id: slot.job_id || '',
    status: slot.status,
    assets: slot.assets || [],
    title: slot.title,
    template_id: slot.template_id,
    template_name: slot.template_name,
    variant: slot.variant,
    size: slot.size,
    prompt: slot.compiled_prompt || '',
    negative_prompt: slot.negative_prompt || '',
  }
}

function readableTaskEvents(task: EcomAssistTask) {
  const latest = new Map<string, { tool: string; label: string; slotKey?: string }>()
  for (const event of task.events || []) {
    if (!['tool', 'template'].includes(event.stage)) continue
    const tool = typeof event.detail?.tool === 'string' ? event.detail.tool : ''
    if (!tool || tool === 'ecom_agent' || INTERNAL_AGENT_TOOLS.has(tool)) continue
    const slotKey = typeof event.detail?.slot_key === 'string' ? event.detail.slot_key : undefined
    latest.set(`${event.stage}:${tool}:${slotKey || ''}`, { tool, label: event.label, slotKey })
  }
  return [...latest.values()]
}

function liveImagesFromTask(task: EcomAssistTask) {
  const images: AgentImage[] = []
  for (const event of task.events || []) {
    if (event.stage !== 'file_output' || !event.detail?.artifact) continue
    const artifact = event.detail.artifact as unknown as EcomAgentGeneratedResult
    for (const asset of artifact.assets || []) {
      images.push(imageFromAsset(
        asset,
        `${artifact.kind === 'slot' ? artifact.slot_key : '独立图片'} · ${artifact.status}`,
        {
          prompt: artifact.prompt,
          model: artifact.model || selectedImageModel.value,
          size: artifact.size,
          quality: artifact.quality,
          outputFormat: artifact.output_format,
        },
      ))
    }
  }
  return images
}

function ensureStreamingAssistantMessage(run: AgentConversationTaskRun, task: EcomAssistTask) {
  let message = messages.value.find((item) => item.id === run.assistantMessageId)
  if (!message) {
    message = currentContextMessage({
      id: run.assistantMessageId,
      role: 'assistant',
      content: task.stream_text || '',
      streaming: true,
      timestamp: Date.now(),
    })
    messages.value.push(message)
  }
  const streamed = task.stream_text
    || (task.status === 'succeeded' ? task.result?.reply || '' : '')
  if (streamed) message.content = streamed
  const terminal = ['succeeded', 'failed', 'cancelled'].includes(task.status)
  const organizingResult = task.status === 'succeeded'
    && !message.content.trim()
    && Boolean(task.result?.presentation || task.result?.generated_results?.length)
  message.streaming = !terminal || organizingResult
  return message
}

function finalizeStreamingPlaceholder(run: AgentConversationTaskRun, removeWhenEmpty = false) {
  const index = messages.value.findIndex((item) => item.id === run.assistantMessageId)
  if (index < 0) return
  const message = messages.value[index]
  message.streaming = false
  if (removeWhenEmpty && !message.content.trim()) {
    messages.value.splice(index, 1)
  }
}

function removeEmptyAssistantPlaceholder(messageId: string) {
  const index = messages.value.findIndex((item) => item.id === messageId)
  if (index < 0) return
  const message = messages.value[index]
  if (message.streaming && !message.content.trim()) messages.value.splice(index, 1)
  else message.streaming = false
}

function applyTaskUpdate(task: EcomAssistTask) {
  liveTools.value = readableTaskEvents(task)
  liveImages.value = liveImagesFromTask(task)
  streamText.value = task.stream_text || ''
  const run = conversationTaskRuns.get(agentConversationId.value)
  if (run?.taskId === task.id) ensureStreamingAssistantMessage(run, task)
  const stage = task.progress?.label?.trim()
  if (stage) waitingStage.value = stage
  if (task.status === 'running' || task.progress?.label) {
    void scrollToBottom()
  }
}

async function waitForTask(
  initial: EcomAssistTask,
  controller: AbortController,
  shouldUpdate: () => boolean = () => true,
) {
  let task = initial
  try {
    task = await streamEcommerceAssistTask(initial.id, (next) => {
      task = next
      if (shouldUpdate()) applyTaskUpdate(next)
    }, controller.signal, {
      afterSeq: initial.event_seq || 0,
      initialTask: initial,
      onConnection: (state) => {
        if (!shouldUpdate()) return
        waitingConnection.value = state
        if (state === 'reconnected') {
          window.setTimeout(() => {
            if (waitingConnection.value === 'reconnected') waitingConnection.value = 'connected'
          }, 2000)
        }
      },
    })
  } catch (error) {
    if (controller.signal.aborted) throw new Error('已停止生成')
    if (error instanceof Error && error.name === 'EcomAssistServerError') throw error
    if (shouldUpdate()) waitingConnection.value = 'reconnecting'
    let reconnected = false
    for (let attempt = 0; attempt < 300; attempt += 1) {
      await new Promise((resolve) => window.setTimeout(resolve, 800))
      if (controller.signal.aborted) throw new Error('已停止生成')
      task = await getEcommerceAssistTask(initial.id)
      if (!reconnected && shouldUpdate()) {
        reconnected = true
        waitingConnection.value = 'reconnected'
        window.setTimeout(() => {
          if (waitingConnection.value === 'reconnected') waitingConnection.value = 'connected'
        }, 2000)
      }
      if (shouldUpdate()) applyTaskUpdate(task)
      if (['succeeded', 'failed', 'cancelled'].includes(task.status)) break
    }
  }
  if (task.status === 'cancelled') throw new Error('已停止生成')
  if (task.status === 'failed') throw new Error(task.error_message || 'AI 处理失败，请稍后重试')
  if (task.status !== 'succeeded' || !task.result) throw new Error('AI 处理失败，请稍后重试')
  return task.result
}

function updatePlanSnapshot(
  plan: Record<string, unknown>,
  suggestion: EcomAssistSuggestion,
) {
  if (suggestion.title !== undefined) plan.title = suggestion.title || ''
  if (suggestion.package_key) plan.package_key = suggestion.package_key
  if (suggestion.product && Object.keys(suggestion.product).length) {
    plan.product = cloneValue(suggestion.product)
    const product = suggestion.product as Record<string, unknown>
    if (['en', 'zh', 'none'].includes(String(product.copy_language || ''))) {
      plan.copy_language = product.copy_language
    }
    if (['overlay', 'ai'].includes(String(product.text_render_mode || ''))) {
      plan.text_render_mode = product.text_render_mode
    }
  }
  if (suggestion.style_lock && Object.keys(suggestion.style_lock).length) {
    plan.style_lock = cloneValue(suggestion.style_lock)
  }
  if (suggestion.conversion_driver) {
    plan.conversion_driver = suggestion.conversion_driver
  }
  if (Array.isArray(suggestion.reference_states)) {
    plan.reference_states = cloneValue(suggestion.reference_states)
  }
  if (Array.isArray(suggestion.slots)) {
    plan.slots = cloneValue(suggestion.slots)
  }
}

function updateProjectSnapshotState(
  state: Record<string, unknown>,
  project: EcomProject,
  generatedSlotKey = '',
) {
  const plan = state.plan && typeof state.plan === 'object'
    ? state.plan as Record<string, unknown>
    : {}
  plan.title = project.title || plan.title || ''
  plan.package_key = project.package_key || plan.package_key || ''
  plan.product = cloneValue(project.product || plan.product || {})
  plan.style_lock = cloneValue(project.style_lock || plan.style_lock || {})
  plan.slots = cloneValue(project.slots || [])
  state.plan = plan
  state.active_project = {
    id: project.id,
    title: project.title,
    status: project.status,
    slots: project.slots.map((slot) => ({
      slot_key: slot.slot_key,
      title: slot.title,
      status: slot.status,
      has_assets: Boolean(slot.assets?.length),
    })),
  }
  const target = generatedSlotKey
    ? project.slots.find((slot) => slot.slot_key === generatedSlotKey)
    : project.slots.find((slot) => slot.assets?.length) || project.slots[0]
  if (target) {
    state.result_context = {
      project_id: project.id,
      slot_key: target.slot_key,
      title: target.title,
      status: target.status,
      quality: target.quality || null,
    }
  }
}

function planPayloadFromState(state: Record<string, unknown>, referenceId = '') {
  const plan = state.plan && typeof state.plan === 'object'
    ? state.plan as Record<string, unknown>
    : {}
  const rawReferences = Array.isArray(plan.references) ? plan.references : []
  const references = [
    ...new Set([
      ...rawReferences.filter((item): item is string => typeof item === 'string'),
      ...(referenceId ? [referenceId] : []),
    ]),
  ].slice(-8)
  return {
    product_context_id: typeof state.product_context_id === 'string'
      ? state.product_context_id
      : '',
    title: typeof plan.title === 'string' ? plan.title : '',
    package_key: typeof plan.package_key === 'string' ? plan.package_key : 'full',
    product: plan.product && typeof plan.product === 'object' ? cloneValue(plan.product) : {},
    style_lock: plan.style_lock && typeof plan.style_lock === 'object' ? cloneValue(plan.style_lock) : {},
    conversion_driver: typeof plan.conversion_driver === 'string' ? plan.conversion_driver : 'auto',
    reference_states: Array.isArray(plan.reference_states) ? cloneValue(plan.reference_states) : [],
    slots: Array.isArray(plan.slots) ? cloneValue(plan.slots) : [],
    references,
    platform: typeof plan.platform === 'string' ? plan.platform : 'Temu',
    category: typeof plan.category === 'string' ? plan.category : '',
    copy_language: typeof plan.copy_language === 'string' ? plan.copy_language : 'zh',
    allow_text_only: true,
    text_render_mode: plan.text_render_mode === 'overlay' ? 'overlay' : 'ai',
  }
}

async function resolveArtifactForSnapshot(artifact: EcomAgentGeneratedResult) {
  if (artifact.assets?.length) return cloneValue(artifact)
  const result = cloneValue(artifact)
  for (let attempt = 0; attempt < 80; attempt += 1) {
    if (result.kind === 'standalone' && result.job_id) {
      const job = await getImageJob(result.job_id)
      result.status = job.status
      if (job.assets?.length) {
        result.assets = cloneValue(job.assets)
        return result
      }
      if (['failed', 'cancelled', 'timed_out'].includes(job.status)) return result
    } else if (result.kind === 'slot' && result.project_id) {
      const project = await getEcommerceProject(result.project_id)
      const slot = project.slots.find((item) => item.slot_key === result.slot_key)
      if (slot) {
        result.status = slot.status
        if (slot.assets?.length) {
          result.assets = cloneValue(slot.assets)
          return result
        }
        if (['failed', 'cancelled', 'timed_out'].includes(slot.status)) return result
      }
    } else {
      return result
    }
    await new Promise((resolve) => window.setTimeout(resolve, 3000))
  }
  return result
}

function attachArtifactToSnapshotMessage(
  message: EcomChatMessage,
  artifact: EcomAgentGeneratedResult,
) {
  if (!message.presentation) return
  const presentation = cloneValue(message.presentation)
  const resultIndex = presentation.results.findIndex((item) => (
    item.kind === artifact.kind && item.slot_key === artifact.slot_key
  ))
  const existing = resultIndex >= 0 ? presentation.results[resultIndex] : null
  const result = {
    kind: artifact.kind,
    slot_key: artifact.slot_key,
    title: artifact.title || artifact.slot_key || '独立图片',
    template_id: artifact.template_id || '',
    template_name: artifact.template_name || '',
    variant: artifact.variant || '',
    model: artifact.model || '',
    size: artifact.size || '',
    quality: artifact.quality || '',
    output_format: artifact.output_format || '',
    status: artifact.status,
    prompt: artifact.prompt || existing?.prompt || '',
    negative_prompt: artifact.negative_prompt || existing?.negative_prompt || '',
    assets: cloneValue(artifact.assets || []),
  }
  if (resultIndex >= 0) presentation.results[resultIndex] = result
  else presentation.results.push(result)
  const planItem = artifact.slot_key
    ? presentation.plan.find((item) => item.slot_key === artifact.slot_key)
    : undefined
  if (planItem) {
    planItem.status = artifact.status
    if (artifact.prompt) {
      planItem.prompt = artifact.prompt
      planItem.prompt_ready = true
    }
    if (artifact.negative_prompt) planItem.negative_prompt = artifact.negative_prompt
    planItem.assets = cloneValue(artifact.assets || [])
  }
  message.presentation = presentation
}

async function persistSuggestionToConversation(
  conversationId: string,
  suggestion: EcomAssistSuggestion,
  messageText: string,
  referenceId: string,
) {
  const conversation = await getEcommerceAgentConversation(conversationId)
  const state = cloneValue(conversation.state || {})
  const messages = cloneValue(conversation.messages || [])
  const productContextId = typeof state.product_context_id === 'string'
    ? state.product_context_id
    : ''
  const plan = state.plan && typeof state.plan === 'object'
    ? state.plan as Record<string, unknown>
    : {}
  updatePlanSnapshot(plan, suggestion)
  state.plan = plan
  for (const item of suggestion.trace || []) {
    if (!item || INTERNAL_AGENT_TOOLS.has(item.name)) continue
    messages.push({
      role: 'tool',
      content: '',
      ...(productContextId ? { productContextId } : {}),
      toolName: item.name,
      toolStatus: item.status,
      toolDetail: item.detail,
      durationMs: item.duration_ms,
    })
  }
  const reply = suggestion.reply?.trim() || ''
  const generated = suggestion.generated_results || []
  let replyMessage: EcomChatMessage | null = null
  if (reply || suggestion.presentation || generated.length) {
    replyMessage = {
      role: 'assistant',
      content: reply || (generated.length ? '已生成图片' : ''),
      createdAt: Date.now(),
      ...(productContextId ? { productContextId } : {}),
      ...(suggestion.presentation ? { presentation: cloneValue(suggestion.presentation) } : {}),
      ...(suggestion.duration_ms ? { durationMs: suggestion.duration_ms } : {}),
      ...(suggestion.usage ? { usage: cloneValue(suggestion.usage) } : {}),
    }
    messages.push(replyMessage)
  }
  if (generated.length) {
    for (const rawArtifact of generated) {
      const artifact = await resolveArtifactForSnapshot(rawArtifact)
      if (replyMessage) attachArtifactToSnapshotMessage(replyMessage, artifact)
    }
    const projectId = generated.find((item) => item.project_id)?.project_id || ''
    const generatedSlotKey = generated.find((item) => item.slot_key)?.slot_key || ''
    if (projectId) {
      try {
        const project = await getEcommerceProject(projectId)
        updateProjectSnapshotState(state, project, generatedSlotKey)
      } catch (error) {
        console.warn('刷新后台会话项目失败', error)
      }
    }
  } else if (suggestion.generate_slot_key) {
    const active = state.active_project && typeof state.active_project === 'object'
      ? state.active_project as Record<string, unknown>
      : {}
    const project = await generateEcommerceChatSlot(
      planPayloadFromState(state, referenceId),
      suggestion.generate_slot_key,
      typeof active.id === 'string' ? active.id : '',
      messageText,
    )
    updateProjectSnapshotState(state, project, suggestion.generate_slot_key)
    const slot = project.slots.find((item) => item.slot_key === suggestion.generate_slot_key)
    if (slot && replyMessage) {
      attachArtifactToSnapshotMessage(replyMessage, artifactFromProjectSlot(project, slot))
    }
  }
  delete state.active_assist_task_id
  const saved = await saveEcommerceAgentConversation(
    conversationId,
    messages,
    state,
    conversation.revision,
  )
  applyConversationRevision(saved.conversation)
  return saved
}

async function persistConversationError(
  conversationId: string,
  detail: string,
  retryTaskId = '',
) {
  const conversation = await getEcommerceAgentConversation(conversationId)
  const state = cloneValue(conversation.state || {})
  const messages = cloneValue(conversation.messages || [])
  const productContextId = typeof state.product_context_id === 'string'
    ? state.product_context_id
    : ''
  messages.push({
    role: 'system',
    content: `错误：${detail}`,
    ...(productContextId ? { productContextId } : {}),
    ...(retryTaskId ? { retryTaskId } : {}),
  })
  delete state.active_assist_task_id
  const saved = await saveEcommerceAgentConversation(
    conversationId,
    messages,
    state,
    conversation.revision,
  )
  applyConversationRevision(saved.conversation)
  return saved
}

async function applySavedConversationIfCurrent(
  conversationId: string,
  saved: Awaited<ReturnType<typeof saveEcommerceAgentConversation>>,
) {
  if (agentConversationId.value !== conversationId) return
  agentConversationTitle.value = saved.conversation.title
  applyConversationSnapshot(saved.messages, saved.state, saved.conversation.revision)
  await scrollToBottom()
}

async function finalizeConversationTurn(
  run: AgentConversationTaskRun,
  saved: Awaited<ReturnType<typeof saveEcommerceAgentConversation>>,
) {
  if (
    agentConversationId.value !== run.conversationId
    || conversationTaskRuns.get(run.conversationId)?.taskId !== run.taskId
  ) return
  agentConversationRevision.value = saved.conversation.revision
  conversationConflict.value = false
  agentConversationTitle.value = saved.conversation.title
  const placeholderIndex = messages.value.findIndex((item) => item.id === run.assistantMessageId)
  const rawAssistant = [...(saved.messages || [])].reverse().find((item) => item.role === 'assistant')
  if (placeholderIndex < 0 || !rawAssistant) {
    applyConversationSnapshot(saved.messages || [], saved.state || {}, saved.conversation.revision)
    await scrollToBottom()
    return
  }
  const contextId = typeof saved.state?.product_context_id === 'string'
    ? saved.state.product_context_id
    : agentProductContextId.value
  const rawMessages = saved.messages || []
  let lastUserIndex = -1
  for (let index = rawMessages.length - 1; index >= 0; index -= 1) {
    if (rawMessages[index].role === 'user') {
      lastUserIndex = index
      break
    }
  }
  const turnTools = lastUserIndex >= 0
    ? rawMessages
      .slice(lastUserIndex + 1)
      .filter((item) => item.role === 'tool')
      .map((item) => fromChatMessage(item, contextId))
      .filter((item): item is AgentMessage => Boolean(item))
    : []
  if (turnTools.length) messages.value.splice(placeholderIndex, 0, ...turnTools)
  const targetIndex = messages.value.findIndex((item) => item.id === run.assistantMessageId)
  if (targetIndex < 0) {
    applyConversationPlanState(saved.state || {})
    await scrollToBottom()
    return
  }
  const converted = fromChatMessage(rawAssistant, contextId)
  const placeholder = messages.value[targetIndex]
  if (converted) {
    messages.value.splice(targetIndex, 1, {
      ...converted,
      id: placeholder.id,
      timestamp: placeholder.timestamp,
      productContextId: placeholder.productContextId || converted.productContextId,
      streaming: false,
    })
  } else {
    placeholder.streaming = false
    if (!placeholder.content.trim()) messages.value.splice(targetIndex, 1)
  }
  applyConversationPlanState(saved.state || {})
  liveTools.value = []
  liveImages.value = []
  await scrollToBottom()
}

async function persistTaskIdToConversation(conversationId: string, taskId: string) {
  const conversation = await getEcommerceAgentConversation(conversationId)
  const state = cloneValue(conversation.state || {})
  state.active_assist_task_id = taskId
  state.conversation_id = conversationId
  const saved = await saveEcommerceAgentConversation(
    conversationId,
    conversation.messages || [],
    state,
    conversation.revision,
  )
  applyConversationRevision(saved.conversation)
}

async function executeConversationTask(
  run: AgentConversationTaskRun,
  initialTask: EcomAssistTask,
) {
  conversationTaskRuns.set(run.conversationId, run)
  const isCurrent = () => (
    agentConversationId.value === run.conversationId
    && conversationTaskRuns.get(run.conversationId)?.taskId === run.taskId
  )
  let taskOutcome: 'succeeded' | 'failed' | 'cancelled' = 'failed'
  try {
    const suggestion = await waitForTask(initialTask, run.controller, isCurrent)
    if (deletedConversationIds.has(run.conversationId)) return
    const saved = await persistSuggestionToConversation(
      run.conversationId,
      suggestion,
      run.messageText,
      run.referenceId,
    )
    await finalizeConversationTurn(run, saved)
    taskOutcome = 'succeeded'
  } catch (error) {
    if (deletedConversationIds.has(run.conversationId)) return
    if (markConversationConflict(run.conversationId, error)) {
      if (isCurrent()) finalizeStreamingPlaceholder(run, true)
      return
    }
    const cancelled = run.controller.signal.aborted
      || (error instanceof Error && error.message === '已停止生成')
    if (cancelled) taskOutcome = 'cancelled'
    if (isCurrent()) finalizeStreamingPlaceholder(run, true)
    if (!cancelled) {
      if (isCurrent()) {
        messages.value.push(currentContextMessage({
          id: nextAgentMessageId('system'),
          role: 'system',
          content: `错误：${errorText(error)}`,
          retryTaskId: run.taskId,
          timestamp: Date.now(),
        }))
        notifyError(error)
        agentActiveTaskId.value = ''
        await saveDraft()
      } else {
        try {
          const saved = await persistConversationError(
            run.conversationId,
            errorText(error),
            run.taskId,
          )
          await applySavedConversationIfCurrent(run.conversationId, saved)
        } catch (persistError) {
          console.warn('保存后台会话错误失败', persistError)
        }
      }
    }
  } finally {
    const sameConversation = agentConversationId.value === run.conversationId
    const ownsConversationRun = conversationTaskRuns.get(run.conversationId)?.taskId === run.taskId
    if (ownsConversationRun) {
      conversationTaskRuns.delete(run.conversationId)
      setConversationRunning(run.conversationId, false)
      updateConversationLatestTask(run.conversationId, run.taskId, taskOutcome)
      if (sameConversation) markConversationTaskRead(run.taskId)
    }
    if (deletedConversationIds.has(run.conversationId)) return
    const hasNewerRun = conversationTaskRuns.has(run.conversationId)
    if (sameConversation && (ownsConversationRun || !hasNewerRun)) {
      finalizeStreamingPlaceholder(run, true)
      stopWaitingTimer()
      sending.value = false
      stopRequested.value = false
      streamText.value = ''
      liveTools.value = []
      liveImages.value = []
      agentActiveTaskId.value = ''
      agentActiveController.value = null
      await saveDraft()
      await scrollToBottom()
    }
  }
}

function retryUserMessageForError(errorId: string) {
  const errorIndex = messages.value.findIndex((message) => message.id === errorId)
  if (errorIndex < 0) return null
  for (let index = errorIndex - 1; index >= 0; index -= 1) {
    const candidate = messages.value[index]
    if (candidate.contextBreak) break
    if (
      candidate.role === 'user'
      && candidate.productContextId === agentProductContextId.value
    ) {
      return { index, message: candidate }
    }
  }
  return null
}

function canRetryMessage(message: AgentMessage) {
  if (message.role !== 'system' || message.toolName || message.contextBreak) return false
  return Boolean(message.retryTaskId || retryUserMessageForError(message.id))
}

async function retryFailedTaskInPlace(message: AgentMessage, taskId: string) {
  const conversationId = agentConversationId.value
  if (!conversationId || sending.value || uploading.value) return
  const errorIndex = messages.value.findIndex((item) => item.id === message.id)
  if (errorIndex < 0) return
  const previousUser = retryUserMessageForError(message.id)?.message
  const assistantMessageId = nextAgentMessageId('assistant')
  messages.value.splice(errorIndex, 1, currentContextMessage({
    id: assistantMessageId,
    role: 'assistant',
    content: '',
    streaming: true,
    timestamp: Date.now(),
  }))
  sending.value = true
  stopRequested.value = false
  startWaitingTimer()
  streamText.value = ''
  liveTools.value = []
  liveImages.value = []
  void scrollToBottom(true)
  const controller = new AbortController()
  agentActiveController.value = controller
  try {
    const task = await retryEcommerceAssistTask(taskId)
    setConversationRunning(conversationId, true)
    const run = {
      taskId: task.id,
      conversationId,
      controller,
      assistantMessageId,
      messageText: previousUser?.content || '',
      referenceId: previousUser?.attachments?.[0]?.id
        || previousUser?.attachment?.id
        || '',
    }
    conversationTaskRuns.set(conversationId, run)
    agentActiveTaskId.value = task.id
    await saveDraft()
    void executeConversationTask(run, task)
  } catch (error) {
    const placeholderIndex = messages.value.findIndex((item) => item.id === assistantMessageId)
    const failure = currentContextMessage({
      id: nextAgentMessageId('system'),
      role: 'system',
      content: `错误：${errorText(error)}`,
      retryTaskId: taskId,
      timestamp: Date.now(),
    })
    if (placeholderIndex >= 0) messages.value.splice(placeholderIndex, 1, failure)
    else messages.value.push(failure)
    sending.value = false
    stopRequested.value = false
    stopWaitingTimer()
    agentActiveController.value = null
    agentActiveTaskId.value = ''
    notifyError(error)
    await saveDraft()
  }
}

async function retryFailedMessage(errorId: string) {
  if (sending.value || uploading.value) return
  const errorMessage = messages.value.find((message) => message.id === errorId)
  if (errorMessage?.retryTaskId) {
    await retryFailedTaskInPlace(errorMessage, errorMessage.retryTaskId)
    return
  }
  const target = retryUserMessageForError(errorId)
  if (!target) return
  const text = target.message.content.trim()
  if (!text) return
  const restoredAttachments = cloneValue(
    target.message.attachments || (target.message.attachment ? [target.message.attachment] : []),
  )
  messages.value.splice(target.index, messages.value.length - target.index)
  hiddenMessageCount.value = Math.max(
    0,
    Math.min(hiddenMessageCount.value, Math.max(0, messages.value.length - MESSAGE_PAGE_SIZE)),
  )
  input.value = text
  attachments.value = restoredAttachments.map((item, index) => ({
    ...item,
    localKey: item.localKey || `retry-${Date.now()}-${index}`,
  }))
  await nextTick()
  await sendMessage()
}

async function sendMessage() {
  const text = input.value.trim()
  if (!text || sending.value || uploading.value || conversationConflict.value) return
  const conversationId = agentConversationId.value || await ensureConversation()
  if (!conversationId) return
  const pendingAttachments = attachments.value
    .filter((item) => !item.uploading && item.id)
    .map((item) => ({ ...item }))
  const referenceAliases = pendingAttachments
    .map((item, index) => ({
      token: `@图片${index + 1}`,
      reference_id: item.id || '',
      filename: item.filename,
    }))
    .filter((item) => (
      item.reference_id
      && new RegExp(`${item.token}(?!\\d)`).test(text)
    ))
  const currentContextId = agentProductContextId.value
  const history = messages.value
    .filter((message) => (
      message.productContextId === currentContextId
      && (message.role === 'user' || message.role === 'assistant')
      && message.content
      && message.content !== welcomeText
    ))
    .map((message) => ({ role: message.role, content: message.content })) as EcomChatMessage[]
  const userMessageId = nextAgentMessageId('user')
  messages.value.push(currentContextMessage({
    id: userMessageId,
    role: 'user',
    content: text,
    ...(pendingAttachments.length ? { attachments: pendingAttachments } : {}),
    timestamp: Date.now(),
  }))
  const assistantMessageId = nextAgentMessageId('assistant')
  messages.value.push(currentContextMessage({
    id: assistantMessageId,
    role: 'assistant',
    content: '',
    streaming: true,
    timestamp: Date.now(),
  }))
  input.value = ''
  attachments.value = []
  composerMentionMode.value = false
  sending.value = true
  stopRequested.value = false
  startWaitingTimer()
  streamText.value = ''
  liveTools.value = []
  liveImages.value = []
  void scrollToBottom(true)
  await saveDraft()
  if (conversationConflict.value) {
    messages.value = messages.value.filter(
      (item) => item.id !== userMessageId && item.id !== assistantMessageId,
    )
    input.value = text
    attachments.value = pendingAttachments.map((item) => ({ ...item }))
    sending.value = false
    stopRequested.value = false
    stopWaitingTimer()
    streamText.value = ''
    liveTools.value = []
    liveImages.value = []
    agentActiveController.value = null
    await scrollToBottom(true)
    return
  }
  if (pendingAttachments.length) {
    agentPlan.value.references = [...new Set([
      ...agentPlan.value.references,
      ...pendingAttachments.map((item) => item.id),
    ])].slice(-8)
  }
  const controller = new AbortController()
  agentActiveController.value = controller
  try {
    const task = await createEcommerceAssistTask({
      mode: 'chat',
      conversation_id: conversationId,
      session_id: agentSessionId.value,
      message: text,
      conversation: history,
      ...currentPlanPayload(
        pendingAttachments.map((item) => item.id),
        referenceAliases,
      ),
      ...(activeProject.value ? { active_project: activeProject.value } : {}),
      ...(Object.keys(lastResultContext.value).length ? { result_context: lastResultContext.value } : {}),
    })
    if (deletedConversationIds.has(conversationId) || controller.signal.aborted) {
      void cancelEcommerceAssistTask(task.id).catch(() => undefined)
      if (agentConversationId.value === conversationId) {
        removeEmptyAssistantPlaceholder(assistantMessageId)
        sending.value = false
        agentActiveTaskId.value = ''
        agentActiveController.value = null
        await saveDraft()
      }
      return
    }
    const run = {
      taskId: task.id,
      conversationId,
      controller,
      assistantMessageId,
      messageText: text,
      referenceId: pendingAttachments[0]?.id || '',
    }
    conversationTaskRuns.set(conversationId, run)
    setConversationRunning(conversationId, true)
    if (agentConversationId.value === conversationId) {
      agentActiveTaskId.value = task.id
      await saveDraft()
    } else {
      await persistTaskIdToConversation(conversationId, task.id)
    }
    void executeConversationTask(run, task)
  } catch (error) {
    if (deletedConversationIds.has(conversationId)) return
    if (markConversationConflict(conversationId, error)) {
      if (agentConversationId.value === conversationId) {
        removeEmptyAssistantPlaceholder(assistantMessageId)
        sending.value = false
        stopRequested.value = false
        stopWaitingTimer()
        agentActiveController.value = null
      }
      return
    }
    if (!stopRequested.value) {
      if (agentConversationId.value === conversationId) {
        removeEmptyAssistantPlaceholder(assistantMessageId)
        messages.value.push(currentContextMessage({
          id: nextAgentMessageId('system'),
          role: 'system',
          content: `错误：${errorText(error)}`,
          timestamp: Date.now(),
        }))
        notifyError(error)
        sending.value = false
        agentActiveTaskId.value = ''
        agentActiveController.value = null
        await saveDraft()
      } else {
        await persistConversationError(conversationId, errorText(error)).catch((persistError) => {
          console.warn('保存后台会话错误失败', persistError)
        })
      }
    }
  }
}

function stopMessage() {
  if (!sending.value || stopRequested.value) return
  stopRequested.value = true
  const activeRun = conversationTaskRuns.get(agentConversationId.value)
  activeRun?.controller.abort()
  agentActiveController.value?.abort()
  if (agentActiveTaskId.value) {
    void cancelEcommerceAssistTask(agentActiveTaskId.value).catch((error) => {
      console.warn('停止 Agent 任务失败', error)
    })
  }
}

function cancelConversationTask(conversationId: string) {
  const run = conversationTaskRuns.get(conversationId)
  if (!run) return
  run.controller.abort()
  void cancelEcommerceAssistTask(run.taskId).catch((error) => {
    console.warn('取消会话 Agent 任务失败', error)
  })
}

async function stopConversationRun(item: EcomAgentConversationSummary) {
  if (stoppingConversationIds.value.includes(item.id)) return
  const run = conversationTaskRuns.get(item.id)
  const taskId = run?.taskId || item.running_task_id || item.latest_task_id || ''
  if (!taskId) return
  if (item.id === agentConversationId.value && sending.value) {
    stopMessage()
    return
  }
  stoppingConversationIds.value = [...stoppingConversationIds.value, item.id]
  try {
    const task = await cancelEcommerceAssistTask(taskId)
    run?.controller.abort()
    conversationTaskRuns.delete(item.id)
    setConversationRunning(item.id, false)
    updateConversationLatestTask(
      item.id,
      task.id || taskId,
      task.status === 'cancelled' ? 'cancelled' : (task.status as EcomAgentConversationSummary['latest_task_status']),
    )
    markConversationTaskRead(task.id || taskId)
  } catch (error) {
    notifyError(error)
  } finally {
    stoppingConversationIds.value = stoppingConversationIds.value.filter((id) => id !== item.id)
  }
}

function onInputKeydown(event: KeyboardEvent) {
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return
  event.preventDefault()
  void sendMessage()
}

function replaceMentionToken(previous: string, next: string) {
  if (!previous || previous === next) return
  const escaped = previous.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  if (next) {
    input.value = input.value.replace(new RegExp(`${escaped}(?!\\d)`, 'g'), next)
    return
  }
  input.value = input.value
    .replace(new RegExp(`[ \\t]*${escaped}(?!\\d)[ \\t]*`, 'g'), ' ')
    .replace(/[ \t]{2,}/g, ' ')
    .trimEnd()
}

function attachMentionAlias(attachmentId: string) {
  const index = attachments.value.findIndex((item) => item.id === attachmentId)
  if (index < 0) return
  const attachment = attachments.value[index]
  const alias = `@图片${index + 1}`
  if (attachment.mentionAlias && attachment.mentionAlias !== alias) {
    replaceMentionToken(attachment.mentionAlias, alias)
  }
  attachment.mentionAlias = alias
  if (!new RegExp(`${alias}(?!\\d)`).test(input.value)) {
    const value = input.value
    const start = Math.max(0, Math.min(composerMentionStart, value.length))
    const end = Math.max(start, Math.min(composerMentionEnd, value.length))
    const before = value.slice(0, start)
    const after = value.slice(end)
    const prefix = before && !/\s$/.test(before) ? ' ' : ''
    const suffix = after && !/^\s/.test(after) ? ' ' : ''
    input.value = `${before}${prefix}${alias}${suffix}${after}`
    composerMentionStart = before.length + prefix.length + alias.length
    composerMentionEnd = composerMentionStart
  }
}

function synchronizeMentionAttachments() {
  const missing = attachments.value.filter((item) => (
    item.mentionAlias
    && !new RegExp(`${item.mentionAlias}(?!\\d)`).test(input.value)
  ))
  for (const item of missing) {
    removeAttachment(item.localKey || item.id)
  }
}

function startComposerMention() {
  if (sending.value || uploading.value) return
  const textarea = composerBoxRef.value?.querySelector('textarea')
  composerMentionStart = textarea?.selectionStart ?? input.value.length
  composerMentionEnd = textarea?.selectionEnd ?? composerMentionStart
  composerMentionMode.value = true
  openAssetPanel('conversation')
}

function removeAttachment(localKey: string) {
  const index = attachments.value.findIndex((item) => item.localKey === localKey)
  if (index < 0) return
  const [removed] = attachments.value.splice(index, 1)
  if (removed?.mentionAlias) replaceMentionToken(removed.mentionAlias, '')
  attachments.value.forEach((item, itemIndex) => {
    if (!item.mentionAlias) return
    const nextAlias = `@图片${itemIndex + 1}`
    replaceMentionToken(item.mentionAlias, nextAlias)
    item.mentionAlias = nextAlias
  })
  if (removed?.url.startsWith('blob:')) URL.revokeObjectURL(removed.url)
}

function clearAttachments() {
  for (const item of attachments.value) {
    if (item.url.startsWith('blob:')) URL.revokeObjectURL(item.url)
  }
  attachments.value = []
}

async function chooseAttachmentContext(): Promise<'new' | 'continue' | null> {
  if (!hasCurrentProductContext()) return 'continue'
  const action = await chooseDialogAction('这组图片用于哪个商品？', '商品上下文', '新商品', '当前商品')
  if (action === 'confirm') return 'new'
  return action === 'cancel' ? 'continue' : null
}

async function startNewProductContext() {
  const runningTaskId = agentActiveTaskId.value
  const currentConversationId = agentConversationId.value
  const activeRun = conversationTaskRuns.get(currentConversationId)
  clearAttachments()
  input.value = ''
  beginAgentProductContext(false)
  stopWaitingTimer()
  if (activeRun) {
    finalizeStreamingPlaceholder(activeRun, true)
    activeRun.controller.abort()
    conversationTaskRuns.delete(currentConversationId)
  }
  if (runningTaskId) {
    void cancelEcommerceAssistTask(runningTaskId).catch((error) => {
      console.warn('取消旧商品任务失败', error)
    })
  }
  sending.value = false
  stopRequested.value = false
  streamText.value = ''
  liveTools.value = []
  liveImages.value = []
  waitingStage.value = ''
  waitingConnection.value = 'connected'
  agentActiveController.value = null
  agentActiveTaskId.value = ''
  messages.value.push(currentContextMessage({
    id: nextAgentMessageId('context'),
    role: 'system',
    content: '新商品',
    contextBreak: true,
    timestamp: Date.now(),
  }))
  await saveDraft()
}

async function startNewConversation() {
  if (conversationBusy.value) return
  const currentHasContent = hasCurrentProductContext()
    || messages.value.some((message) => (
      message.id !== 'welcome'
      && !message.contextBreak
      && message.content !== welcomeText
    ))
  if (currentHasContent) {
    if (!await confirmAction('当前对话已保留在创作历史中，开始新的对话？', '新对话')) return
  }
  const reuseEmptyConversation = !currentHasContent
    && Boolean(agentConversationId.value)
    && agentConversationTitle.value === '新对话'
  clearAttachments()
  input.value = ''
  agentActiveController.value = null
  agentActiveTaskId.value = ''
  sending.value = false
  stopRequested.value = false
  streamText.value = ''
  liveTools.value = []
  liveImages.value = []
  beginAgentProductContext(true)
  stopWaitingTimer()
  if (!reuseEmptyConversation) agentConversationId.value = ''
  agentConversationTitle.value = '新对话'
  messages.value = [welcomeMessage()]
  hiddenMessageCount.value = 0
  selectedGalleryIndex.value = {}
  await saveDraft()
  if (window.matchMedia('(max-width: 980px)').matches) historyOpen.value = false
  await scrollToBottom(true)
}

async function prepareAttachmentContext() {
  const mode = await chooseAttachmentContext()
  if (!mode) return false
  if (mode === 'new') await startNewProductContext()
  return true
}

function imagePreviewUrls(images: AgentImage[]) {
  return images.map((image) => image.url)
}

function galleryIndex(galleryKey: string, count: number) {
  if (count <= 0) return 0
  return Math.max(0, Math.min(count - 1, selectedGalleryIndex.value[galleryKey] || 0))
}

function selectGalleryImage(galleryKey: string, index: number) {
  selectedGalleryIndex.value = {
    ...selectedGalleryIndex.value,
    [galleryKey]: index,
  }
}

function selectedGalleryImage(galleryKey: string, images: AgentImage[]) {
  return images[galleryIndex(galleryKey, images.length)]
}

function resultImageKey(galleryKey: string, image: AgentImage, index: number) {
  return `${galleryKey}:${image.id || image.url}:${index}`
}

function galleryPrimaryKey(galleryKey: string, images: AgentImage[]) {
  const index = galleryIndex(galleryKey, images.length)
  const image = images[index]
  return image ? resultImageKey(galleryKey, image, index) : ''
}

function resultImageStyle(image?: AgentImage) {
  if (image?.width && image?.height) {
    return { aspectRatio: `${image.width} / ${image.height}` }
  }
  return { aspectRatio: '1 / 1' }
}

function markResultImageLoaded(key: string) {
  loadedImageKeys.value = { ...loadedImageKeys.value, [key]: true }
}

function downloadGalleryImage(galleryKey: string, images: AgentImage[]) {
  const index = galleryIndex(galleryKey, images.length)
  const image = images[index]
  if (image) void downloadAgentImage(image, index)
}

async function downloadAllGalleryImages(images: AgentImage[]) {
  for (let index = 0; index < images.length; index += 1) {
    await downloadAgentImage(images[index], index)
    if (index < images.length - 1) {
      await new Promise((resolve) => window.setTimeout(resolve, 180))
    }
  }
}

function handleDownloadCommand(command: string, galleryKey: string, images: AgentImage[]) {
  if (command === 'all') void downloadAllGalleryImages(images)
  else downloadGalleryImage(galleryKey, images)
}

function setResultStripRef(galleryKey: string, element: unknown) {
  if (element instanceof HTMLElement) resultStripRefs.set(galleryKey, element)
  else resultStripRefs.delete(galleryKey)
}

function scrollResultStrip(galleryKey: string, direction: -1 | 1) {
  const strip = resultStripRefs.get(galleryKey)
  if (!strip) return
  const vertical = strip.scrollHeight > strip.clientHeight + 2
  strip.scrollBy(
    vertical
      ? { top: direction * Math.max(96, strip.clientHeight * .8), behavior: 'smooth' }
      : { left: direction * Math.max(96, strip.clientWidth * .8), behavior: 'smooth' },
  )
}

function formatMessageClock(timestamp: number) {
  const date = new Date(timestamp)
  if (Number.isNaN(date.getTime())) return ''
  const hour = String(date.getHours()).padStart(2, '0')
  const minute = String(date.getMinutes()).padStart(2, '0')
  const now = new Date()
  if (date.getFullYear() === now.getFullYear()) {
    return `${date.getMonth() + 1}月${date.getDate()}日 ${hour}:${minute}`
  }
  return `${date.getFullYear()}年${date.getMonth() + 1}月${date.getDate()}日 ${hour}:${minute}`
}

function selectedMessageImage(message: AgentMessage) {
  return selectedGalleryImage(message.id, message.images || [])
}

function resultModelLabel(message: AgentMessage) {
  return selectedMessageImage(message)?.model || ''
}

function resultSizeLabel(message: AgentMessage) {
  const image = selectedMessageImage(message)
  if (image?.size) return image.size
  if (image?.width && image?.height) return `${image.width}×${image.height}`
  return ''
}

function resultQualityLabel(message: AgentMessage) {
  const quality = selectedMessageImage(message)?.quality || ''
  return quality ? (resultQualityLabels[quality] || quality) : ''
}

function resultOutputLabel(message: AgentMessage) {
  return (selectedMessageImage(message)?.outputFormat || '').toUpperCase()
}

function resultPrompt(message: AgentMessage) {
  return selectedMessageImage(message)?.prompt || ''
}

function resultReferenceAsset(message: AgentMessage) {
  const image = selectedMessageImage(message)
  if (!image) return null
  return {
    ...image,
    key: image.id || image.url,
    ...(message.productContextId ? { contextId: message.productContextId } : {}),
  }
}

function isResultReferenced(message: AgentMessage) {
  const asset = resultReferenceAsset(message)
  return Boolean(asset && isConversationAssetAttached(asset))
}

async function copyAgentText(value: string, successMessage: string) {
  const text = value.trim()
  if (!text) {
    notifyError(new Error('没有可复制的内容'))
    return
  }
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
    } else {
      const textarea = document.createElement('textarea')
      textarea.value = text
      textarea.style.position = 'fixed'
      textarea.style.opacity = '0'
      document.body.appendChild(textarea)
      textarea.select()
      const copied = document.execCommand('copy')
      textarea.remove()
      if (!copied) throw new Error('浏览器不允许复制')
    }
    notifySuccess(successMessage)
  } catch (error) {
    notifyError(error)
  }
}

function copyUserMessage(message: AgentMessage) {
  void copyAgentText(message.content, '输入内容已复制')
}

function copyResultLink(message: AgentMessage) {
  const image = selectedMessageImage(message)
  if (!image) return
  try {
    const url = new URL(image.url, window.location.origin).href
    void copyAgentText(url, '链接已复制')
  } catch (error) {
    notifyError(error)
  }
}

async function toggleResultReference(message: AgentMessage) {
  const asset = resultReferenceAsset(message)
  if (!asset) return
  await useConversationAssetAsReference(asset)
}

function handleResultCommand(command: string, message: AgentMessage) {
  if (command === 'copy-prompt') {
    void copyAgentText(resultPrompt(message), '提示词已复制')
  } else if (command === 'copy-link') {
    copyResultLink(message)
  } else if (command === 'reference') {
    void toggleResultReference(message)
  }
}

function imageExtension(image: AgentImage) {
  const mimeExtension = ({
    'image/png': 'png',
    'image/jpeg': 'jpg',
    'image/webp': 'webp',
    'image/gif': 'gif',
  } as Record<string, string>)[image.mime || '']
  if (mimeExtension) return mimeExtension
  return image.url.split('?')[0].match(/\.([a-zA-Z0-9]{2,5})$/)?.[1]?.toLowerCase() || 'png'
}

async function downloadAgentImage(image: AgentImage, index = 0) {
  const title = (image.description.split('·')[0] || image.filename || 'agent-image')
    .replace(/[\\/:*?"<>|]+/g, '-')
    .trim() || 'agent-image'
  const filename = `${title}-${index + 1}.${imageExtension(image)}`
  try {
    const response = await fetch(image.url, { credentials: 'same-origin' })
    if (!response.ok) throw new Error(`图片下载失败：HTTP ${response.status}`)
    downloadBlob(await response.blob(), filename)
  } catch (error) {
    notifyError(error)
  }
}

async function loadMaterialLibrary() {
  materialLoading.value = true
  try {
    const data = await getImageMaterials(materialSort.value)
    materialItems.value = data.items
    materialTotal.value = data.total
  } catch (error) {
    notifyError(error)
  } finally {
    materialLoading.value = false
  }
}

function selectAssetPanelTab(tab: 'conversation' | 'media' | 'mine' | 'library') {
  assetPanelTab.value = tab
  if (tab === 'media') void loadMaterialLibrary()
  else if (tab === 'mine' || tab === 'library') void loadPromptLibrary()
}

function openAssetPanel(tab: 'conversation' | 'media' | 'mine' | 'library' = 'conversation') {
  if (tab !== 'conversation') composerMentionMode.value = false
  assetPanelOpen.value = true
  selectAssetPanelTab(tab)
}

function toggleAssetPanel() {
  if (assetPanelOpen.value) {
    closeAssetPanel()
    return
  }
  openAssetPanel(assetPanelTab.value)
}

function closeAssetPanel() {
  composerMentionMode.value = false
  assetPanelOpen.value = false
}

async function loadPromptLibrary(force = false) {
  if (promptLibraryLoading.value || (promptLibraryLoaded.value && !force)) return
  promptLibraryLoading.value = true
  try {
    const [presetsResult, librariesResult] = await Promise.allSettled([
      getImagePresets(),
      getEcommerceLibraries(),
    ])
    if (presetsResult.status === 'rejected') throw presetsResult.reason
    imagePresets.value = presetsResult.value
    if (librariesResult.status === 'fulfilled') {
      ecomStylePresets.value = librariesResult.value.styles || []
    } else {
      console.warn('加载品牌风格失败', librariesResult.reason)
    }
    promptLibraryLoaded.value = true
  } catch (error) {
    notifyError(error)
  } finally {
    promptLibraryLoading.value = false
  }
}

function insertPromptText(text: string) {
  const prompt = text.trim()
  if (!prompt) return
  const current = input.value.trim()
  if (!current) input.value = prompt
  else if (!current.includes(prompt)) input.value = `${current}\n${prompt}`
  notifySuccess('已填入输入框')
}

function useTemplatePrompt(template: EcomTemplate) {
  insertPromptText(`使用「${template.name}」模板生成，保持当前商品身份一致。`)
}

function templateSummary(template: EcomTemplate) {
  return [...(template.trigger_phrases || []), ...(template.keywords || [])]
    .filter(Boolean)
    .slice(0, 4)
    .join(' · ')
}

function applyStylePreset(preset: EcomStylePreset) {
  agentPlan.value.style_lock = {
    ...preset.style_lock,
    palette: [...preset.style_lock.palette],
  }
  void saveDraft()
  notifySuccess(`已应用风格：${preset.name}`)
}

async function saveCurrentPrompt() {
  const prompt = input.value.trim()
  if (!prompt) {
    notifyError(new Error('请先输入提示词'))
    return
  }
  const name = await promptText('提示词名称', '保存提示词', {
    initialValue: prompt.slice(0, 24),
    placeholder: '输入提示词名称',
    validate: (value) => value.length > 60 ? '名称不能超过 60 个字' : true,
  })
  if (!name) return
  assetPromptSaving.value = true
  try {
    await createImagePreset({
      name,
      prompt,
      negative_prompt: '',
      model: '',
      size: '1:1',
      quality: 'auto',
      output_format: 'png',
      count: 1,
    })
    await loadPromptLibrary(true)
    notifySuccess('已保存到我的提示词')
  } catch (error) {
    notifyError(error)
  } finally {
    assetPromptSaving.value = false
  }
}

async function deleteUserPrompt(preset: ImagePreset) {
  if (!await confirmAction(`删除提示词「${preset.name}」？`, '删除提示词')) return
  try {
    await deleteImagePreset(preset.id)
    imagePresets.value = imagePresets.value.filter((item) => item.id !== preset.id)
    notifySuccess('提示词已删除')
  } catch (error) {
    notifyError(error)
  }
}

function isMaterialAttached(material: ImageMaterial) {
  const id = `material:${material.id}`
  return attachments.value.some((item) => item.id === id)
}

function appendMaterialAttachment(material: ImageMaterial) {
  const id = `material:${material.id}`
  if (attachments.value.some((item) => item.id === id)) return false
  if (attachments.value.length >= 8) throw new Error('最多选择 8 张参考图')
  attachments.value.push({
    id,
    url: material.url,
    filename: material.filename,
    mime: material.mime,
    localKey: `material-${material.id}`,
  })
  return true
}

async function toggleMaterialAttachment(material: ImageMaterial) {
  if (sending.value) return
  const id = `material:${material.id}`
  const existing = attachments.value.find((item) => item.id === id)
  if (existing) {
    removeAttachment(existing.localKey || existing.id)
    return
  }
  if (attachments.value.length >= 8) {
    notifyError(new Error('最多选择 8 张参考图'))
    return
  }
  if (!attachments.value.length && !(await prepareAttachmentContext())) return
  if (!appendMaterialAttachment(material)) return
  void markImageMaterialsUsed([material.id]).catch((error) => {
    console.warn('记录素材使用失败', error)
  })
}

function isConversationAssetAttached(asset: AgentImage & { key: string; contextId?: string }) {
  const materialId = asset.id ? conversationAssetRefs.value[asset.id] : ''
  if (materialId && attachments.value.some((item) => item.id === materialId)) return true
  if (!asset.id) return false
  const existingMaterial = materialItems.value.find((item) => item.source_asset_id === asset.id)
  return Boolean(existingMaterial && isMaterialAttached(existingMaterial))
}

async function useConversationAssetAsReference(asset: AgentImage & { key: string; contextId?: string }) {
  if (sending.value) return
  if (!asset.id) {
    notifyError(new Error('该图片暂时无法作为参考图'))
    return
  }
  if (isConversationAssetAttached(asset)) {
    const mappedId = conversationAssetRefs.value[asset.id]
    const existingMaterial = materialItems.value.find((item) => item.source_asset_id === asset.id)
    const attachmentId = mappedId || (existingMaterial ? `material:${existingMaterial.id}` : '')
    const attachment = attachments.value.find((item) => item.id === attachmentId)
    if (attachment && composerMentionMode.value) {
      attachMentionAlias(attachment.id)
      return
    }
    if (attachment) removeAttachment(attachment.localKey || attachment.id)
    return
  }
  if (attachments.value.length >= 8) {
    notifyError(new Error('最多选择 8 张参考图'))
    return
  }
  if (asset.contextId && asset.contextId !== agentProductContextId.value) {
    if (!(await prepareAttachmentContext())) return
  }
  assetBusyKey.value = `conversation:${asset.id}`
  try {
    const result = await saveImageAssetsAsMaterials([asset.id])
    const material = result.items.find((item) => item.source_asset_id === asset.id) || result.items[0]
    if (!material) throw new Error('保存参考图失败')
    appendMaterialAttachment(material)
    if (composerMentionMode.value) attachMentionAlias(`material:${material.id}`)
    conversationAssetRefs.value = {
      ...conversationAssetRefs.value,
      [asset.id]: `material:${material.id}`,
    }
    void markImageMaterialsUsed([material.id]).catch((error) => {
      console.warn('记录素材使用失败', error)
    })
    void loadMaterialLibrary()
  } catch (error) {
    notifyError(error)
  } finally {
    assetBusyKey.value = ''
  }
}

async function uploadMaterialFiles(files: FileList | null) {
  if (!files?.length || materialUploading.value) return
  materialUploading.value = true
  try {
    for (const file of Array.from(files)) {
      if (!file.type.startsWith('image/') || file.size > 20 * 1024 * 1024) {
        notifyError(new Error(`素材 ${file.name} 仅支持 20 MB 以内的图片`))
        continue
      }
      await uploadImageMaterial(file)
    }
    await loadMaterialLibrary()
  } catch (error) {
    notifyError(error)
  } finally {
    materialUploading.value = false
    if (materialFileInput.value) materialFileInput.value.value = ''
  }
}

async function uploadReferenceFiles(files: File[]) {
  if (!files.length || sending.value) return
  const usable = files.filter((file) => {
    if (file.type.startsWith('image/') && file.size <= 20 * 1024 * 1024) return true
    notifyError(new Error(`${file.name || '参考图'} 仅支持 20 MB 以内的图片`))
    return false
  })
  if (!usable.length) return
  if (!(await prepareAttachmentContext())) return
  const remaining = Math.max(0, 8 - attachments.value.length)
  if (usable.length > remaining) {
    notifyError(new Error('最多选择 8 张参考图'))
  }
  const pending = usable.slice(0, remaining).map((file) => {
    const localKey = `local-${++uploadSequence}`
    const localUrl = URL.createObjectURL(file)
    attachments.value.push({
      id: '',
      url: localUrl,
      filename: file.name || 'reference',
      mime: file.type,
      uploading: true,
      localKey,
    })
    return { file, localKey, localUrl }
  })
  await Promise.all(pending.map(async ({ file, localKey, localUrl }) => {
    try {
      // 保留 GIF 动画，静态图片统一按原尺寸转换为 WebP 90。
      const converted = file.type === 'image/gif' ? file : await imageFileToWebp(file)
      const data = await uploadImageReference(converted)
      const index = attachments.value.findIndex((item) => item.localKey === localKey)
      URL.revokeObjectURL(localUrl)
      if (disposed || index < 0) {
        await deleteImageUpload(data.id).catch(() => undefined)
        return
      }
      attachments.value[index] = {
        id: data.id,
        url: data.url,
        filename: data.filename || converted.name || 'reference.webp',
        mime: data.mime || 'image/webp',
        localKey,
      }
    } catch (error) {
      URL.revokeObjectURL(localUrl)
      removeAttachment(localKey)
      notifyError(error)
    }
  }))
}

async function onFileChange(event: Event) {
  const target = event.target as HTMLInputElement
  const files = Array.from(target.files || [])
  target.value = ''
  await uploadReferenceFiles(files)
}

function onComposerDragLeave(event: DragEvent) {
  const current = event.currentTarget as HTMLElement | null
  const related = event.relatedTarget as Node | null
  if (!current || !related || !current.contains(related)) draggingFiles.value = false
}

function onComposerDrop(event: DragEvent) {
  draggingFiles.value = false
  const files = Array.from(event.dataTransfer?.files || [])
  void uploadReferenceFiles(files)
}

function onComposerPaste(event: ClipboardEvent) {
  const files = Array.from(event.clipboardData?.files || [])
    .filter((file) => file.type.startsWith('image/'))
  if (!files.length) return
  event.preventDefault()
  void uploadReferenceFiles(files)
}

async function resumeActiveTask(taskId: string) {
  const conversationId = agentConversationId.value
  if (!taskId || !conversationId) return
  const existingRun = conversationTaskRuns.get(conversationId)
  if (existingRun?.taskId === taskId) {
    agentActiveTaskId.value = taskId
    agentActiveController.value = existingRun.controller
    sending.value = true
    stopRequested.value = false
    setConversationRunning(conversationId, true)
    try {
      const task = await getEcommerceAssistTask(taskId)
      startWaitingTimer(task.created_at ? Date.parse(task.created_at) : undefined)
      if (agentConversationId.value === conversationId) applyTaskUpdate(task)
    } catch (error) {
      console.warn('读取后台 Agent 任务进度失败', error)
    }
    return
  }
  let task: EcomAssistTask
  try {
    task = await getEcommerceAssistTask(taskId)
  } catch (error) {
    if (agentConversationId.value !== conversationId) return
    agentActiveTaskId.value = ''
    await saveDraft()
    console.warn('恢复 Agent 任务失败', error)
    return
  }
  if (agentConversationId.value !== conversationId) return
  if (!['queued', 'running', 'succeeded', 'failed', 'cancelled'].includes(task.status)) return
  agentActiveTaskId.value = taskId
  const lastUserMessage = [...messages.value].reverse().find((message) => (
    message.role === 'user'
    && message.productContextId === agentProductContextId.value
  ))?.content || ''
  const lastUserAttachments = [...messages.value].reverse().find((message) => (
    message.role === 'user'
    && message.productContextId === agentProductContextId.value
  ))?.attachments || []
  if (task.status === 'succeeded' && task.result) {
    setConversationRunning(conversationId, false)
    updateConversationLatestTask(conversationId, taskId, 'succeeded')
    markConversationTaskRead(taskId)
    agentActiveTaskId.value = ''
    const current = await getEcommerceAgentConversation(conversationId)
    if (current.state.active_assist_task_id === taskId) {
      const saved = await persistSuggestionToConversation(
        conversationId,
        task.result,
        lastUserMessage,
        lastUserAttachments[0]?.id || '',
      )
      await applySavedConversationIfCurrent(conversationId, saved)
    } else if (agentConversationId.value === conversationId) {
      agentConversationTitle.value = current.title
      applyConversationSnapshot(current.messages || [], current.state || {}, current.revision)
      await saveDraft()
    }
    return
  }
  if (task.status === 'failed' || task.status === 'cancelled') {
    setConversationRunning(conversationId, false)
    updateConversationLatestTask(conversationId, taskId, task.status)
    markConversationTaskRead(taskId)
    agentActiveTaskId.value = ''
    if (task.status === 'failed') {
      messages.value.push(currentContextMessage({
        id: nextAgentMessageId('system'),
        role: 'system',
        content: `错误：${task.error_message || 'AI 处理失败，请重新发起'}`,
        retryTaskId: taskId,
        timestamp: Date.now(),
      }))
    }
    await saveDraft()
    return
  }
  const controller = new AbortController()
  const run: AgentConversationTaskRun = {
    taskId,
    conversationId,
    controller,
    assistantMessageId: nextAgentMessageId('assistant'),
    messageText: lastUserMessage,
    referenceId: lastUserAttachments[0]?.id || '',
  }
  agentActiveController.value = controller
  sending.value = true
  stopRequested.value = false
  setConversationRunning(conversationId, true)
  startWaitingTimer(task.created_at ? Date.parse(task.created_at) : undefined)
  conversationTaskRuns.set(conversationId, run)
  applyTaskUpdate(task)
  void scrollToBottom()
  void executeConversationTask(run, task)
}

function applyConversationPlanState(rawState: Record<string, unknown>) {
  restoreAgentSessionId(rawState.session_id)
  const rawPlan = rawState.plan
  if (rawPlan && typeof rawPlan === 'object') {
    const plan = rawPlan as Partial<AgentPlanState>
    agentPlan.value = {
      title: typeof plan.title === 'string' ? plan.title : agentPlan.value.title,
      package_key: typeof plan.package_key === 'string' ? plan.package_key : agentPlan.value.package_key,
      product: plan.product && typeof plan.product === 'object' ? cloneValue(plan.product) : {},
      style_lock: plan.style_lock && typeof plan.style_lock === 'object' ? cloneValue(plan.style_lock) : {},
      conversion_driver: ['visual', 'pain', 'emotion', 'auto'].includes(String(plan.conversion_driver))
        ? plan.conversion_driver as AgentPlanState['conversion_driver']
        : 'auto',
      reference_states: Array.isArray(plan.reference_states) ? cloneValue(plan.reference_states) : [],
      slots: Array.isArray(plan.slots) ? cloneValue(plan.slots) : [],
      platform: typeof plan.platform === 'string' ? plan.platform : 'Temu',
      category: typeof plan.category === 'string' ? plan.category : '',
      references: Array.isArray(plan.references)
        ? plan.references.filter((item): item is string => typeof item === 'string').slice(-8)
        : [],
      copy_language: ['en', 'zh', 'none'].includes(String(plan.copy_language))
        ? plan.copy_language as AgentPlanState['copy_language']
        : 'zh',
      text_render_mode: plan.text_render_mode === 'overlay' ? 'overlay' : 'ai',
    }
  }
  const rawActive = rawState.active_project
  if (rawActive && typeof rawActive === 'object' && typeof (rawActive as AgentActiveProject).id === 'string') {
    activeProject.value = cloneValue(rawActive as AgentActiveProject)
  }
  const rawResultContext = rawState.result_context
  if (rawResultContext && typeof rawResultContext === 'object') {
    lastResultContext.value = cloneValue(rawResultContext as Record<string, unknown>)
  }
}

function applyConversationSnapshot(
  rawMessages: EcomChatMessage[],
  rawState: Record<string, unknown>,
  revision?: number,
) {
  stopWaitingTimer()
  if (typeof revision === 'number' && revision > 0) {
    agentConversationRevision.value = revision
  }
  conversationConflict.value = false
  sending.value = false
  stopRequested.value = false
  streamText.value = ''
  liveTools.value = []
  liveImages.value = []
  waitingStage.value = ''
  waitingConnection.value = 'connected'
  beginAgentProductContext(true)
  const fallbackContextId = rawMessages.length ? 'legacy' : ''
  const contextId = restoreAgentProductContextId(
    rawState.product_context_id,
    fallbackContextId,
  )
  const restored = rawMessages
    .map((message) => fromChatMessage(message, contextId))
    .filter((message): message is AgentMessage => Boolean(message))
  messages.value = restored.length ? restored : [welcomeMessage()]
  hiddenMessageCount.value = Math.max(0, messages.value.length - MESSAGE_PAGE_SIZE)
  selectedGalleryIndex.value = {}
  followLatest.value = true
  showScrollToBottom.value = false
  lastScrollTop = 0
  applyConversationPlanState(rawState)
  applyConversationGenerationSettings(rawState)
  return typeof rawState.active_assist_task_id === 'string'
    ? rawState.active_assist_task_id
    : ''
}

async function loadConversationList(showError = false, append = false) {
  if (append && (conversationLoadingMore.value || !conversationHasMore.value)) return null
  if (append) conversationLoadingMore.value = true
  else conversationLoading.value = true
  try {
    const data = await getEcommerceAgentConversations({
      limit: CONVERSATION_PAGE_SIZE,
      offset: append ? conversations.value.length : 0,
    })
    if (append) {
      const merged = new Map(conversations.value.map((item) => [item.id, item]))
      for (const item of data.items) merged.set(item.id, item)
      conversations.value = [...merged.values()].sort(
        (left, right) => right.updated_at.localeCompare(left.updated_at),
      )
    } else {
      conversations.value = data.items
    }
    conversationHasMore.value = data.has_more
    conversationTotal.value = data.total
    const activeSummary = conversations.value.find((item) => item.id === agentConversationId.value)
    if (activeSummary?.latest_task_id && !isConversationRunning(activeSummary.id)) {
      markConversationTaskRead(activeSummary.latest_task_id)
    }
    return data
  } catch (error) {
    if (showError) notifyError(error)
    else console.warn('加载 Agent 对话历史失败', error)
    return null
  } finally {
    if (append) conversationLoadingMore.value = false
    else conversationLoading.value = false
  }
}

async function loadOlderMessages() {
  if (loadingOlderMessages.value || !hasOlderMessages.value) return
  loadingOlderMessages.value = true
  const element = messagesEl.value
  const previousHeight = element?.scrollHeight || 0
  hiddenMessageCount.value = Math.max(0, hiddenMessageCount.value - MESSAGE_PAGE_SIZE)
  await nextTick()
  if (element) {
    scrollProgrammaticUntil = performance.now() + 100
    element.scrollTop += Math.max(0, element.scrollHeight - previousHeight)
  }
  loadingOlderMessages.value = false
}

async function ensureConversation() {
  if (agentConversationId.value) return agentConversationId.value
  if (conversationBusy.value) return ''
  conversationBusy.value = true
  try {
    const conversation = await createEcommerceAgentConversation({})
    agentConversationId.value = conversation.id
    agentConversationTitle.value = conversation.title
    agentConversationRevision.value = conversation.revision || 1
    applyConversationRevision(conversation)
    return conversation.id
  } catch (error) {
    notifyError(error)
    return ''
  } finally {
    conversationBusy.value = false
  }
}

async function openConversation(conversationId: string) {
  if (!conversationId || conversationBusy.value) return
  if (conversationId === agentConversationId.value) {
    const summary = conversations.value.find((item) => item.id === conversationId)
    if (summary?.latest_task_id && !isConversationRunning(summary.id)) {
      markConversationTaskRead(summary.latest_task_id)
    }
    if (conversationConflict.value || (summary && summary.revision > agentConversationRevision.value)) {
      await refreshConflictedConversation()
    }
    if (historyOpen.value && window.matchMedia('(max-width: 980px)').matches) historyOpen.value = false
    return
  }
  conversationBusy.value = true
  switchingConversation.value = true
  try {
    const conversation = await getEcommerceAgentConversation(conversationId)
    clearAttachments()
    input.value = ''
    agentActiveController.value = null
    agentActiveTaskId.value = ''
    agentConversationId.value = conversation.id
    agentConversationTitle.value = conversation.title
    const openedSummary = conversations.value.find((item) => item.id === conversationId)
    if (openedSummary?.latest_task_id && !isConversationRunning(openedSummary.id)) {
      markConversationTaskRead(openedSummary.latest_task_id)
    }
    const activeTaskId = applyConversationSnapshot(
      conversation.messages,
      conversation.state,
      conversation.revision,
    )
    const existingRun = conversationTaskRuns.get(conversation.id)
    const taskIdToResume = activeTaskId || existingRun?.taskId || ''
    if (taskIdToResume) agentActiveTaskId.value = taskIdToResume
    await saveDraft({ persistConversation: false })
    if (historyOpen.value && window.matchMedia('(max-width: 980px)').matches) historyOpen.value = false
    if (taskIdToResume) await resumeActiveTask(taskIdToResume)
    await scrollToBottom(true)
  } catch (error) {
    notifyError(error)
  } finally {
    switchingConversation.value = false
    conversationBusy.value = false
  }
}

function formatConversationTime(value: string) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  const now = new Date()
  if (date.toDateString() === now.toDateString()) {
    return date.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
  }
  if (date.getFullYear() === now.getFullYear()) {
    return date.toLocaleDateString('zh-CN', { month: '2-digit', day: '2-digit' })
  }
  return date.toLocaleDateString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit' })
}

function toggleConversationManager() {
  conversationManaging.value = !conversationManaging.value
  selectedConversationIds.value = []
  renamingConversationId.value = ''
}

function toggleConversationSelection(conversationId: string) {
  const index = selectedConversationIds.value.indexOf(conversationId)
  if (index >= 0) selectedConversationIds.value.splice(index, 1)
  else selectedConversationIds.value.push(conversationId)
}

function toggleAllConversations() {
  selectedConversationIds.value = allConversationsSelected.value
    ? []
    : conversations.value.map((item) => item.id)
}

function handleConversationClick(item: EcomAgentConversationSummary) {
  if (conversationManaging.value) {
    toggleConversationSelection(item.id)
    return
  }
  void openConversation(item.id)
}

function beginRenameConversation(item: EcomAgentConversationSummary) {
  renamingConversationId.value = item.id
  renamingConversationTitle.value = item.title
}

function cancelRenameConversation() {
  renamingConversationId.value = ''
  renamingConversationTitle.value = ''
}

async function saveConversationRename() {
  const conversationId = renamingConversationId.value
  const title = renamingConversationTitle.value.trim()
  if (!conversationId || !title || conversationBusy.value) return
  conversationBusy.value = true
  try {
    const summary = await renameEcommerceAgentConversation(conversationId, title)
    applyConversationRevision(summary)
    if (conversationId === agentConversationId.value) {
      agentConversationTitle.value = summary.title
    }
    cancelRenameConversation()
  } catch (error) {
    notifyError(error)
  } finally {
    conversationBusy.value = false
  }
}

function handleConversationCommand(command: string, item: EcomAgentConversationSummary) {
  if (command === 'rename') {
    beginRenameConversation(item)
  } else if (command === 'delete') {
    void removeConversations([item.id])
  }
}

async function removeConversations(ids: string[]) {
  const targets = [...new Set(ids.filter(Boolean))]
  if (!targets.length || conversationBusy.value) return
  const message = targets.length > 1
    ? `删除选中的 ${targets.length} 条对话记录？生成图片和项目不会删除。`
    : '删除这条对话记录？生成图片和项目不会删除。'
  if (!await confirmAction(message, '删除对话')) return
  conversationBusy.value = true
  try {
    const deleted = await deleteEcommerceAgentConversations(targets)
    for (const conversationId of targets) {
      deletedConversationIds.add(conversationId)
      cancelConversationTask(conversationId)
    }
    broadcastAgentSync({ type: 'conversation-deleted', conversationIds: targets })
    conversationTotal.value = Math.max(0, conversationTotal.value - deleted.deleted)
    const targetSet = new Set(targets)
    conversations.value = conversations.value.filter((item) => !targetSet.has(item.id))
    selectedConversationIds.value = selectedConversationIds.value.filter(
      (id) => !targetSet.has(id),
    )
    if (targetSet.has(agentConversationId.value)) {
      conversationBusy.value = false
      clearAttachments()
      input.value = ''
      agentActiveController.value = null
      agentActiveTaskId.value = ''
      beginAgentProductContext(true)
      stopWaitingTimer()
      agentConversationId.value = ''
      agentConversationTitle.value = '新对话'
      agentConversationRevision.value = 0
      conversationConflict.value = false
      messages.value = [welcomeMessage()]
      hiddenMessageCount.value = 0
      selectedGalleryIndex.value = {}
      sending.value = false
      stopRequested.value = false
      streamText.value = ''
      liveTools.value = []
      liveImages.value = []
      waitingStage.value = ''
      waitingConnection.value = 'connected'
      await saveDraft()
    }
    if (conversationManaging.value) conversationManaging.value = false
    selectedConversationIds.value = []
  } catch (error) {
    notifyError(error)
  } finally {
    conversationBusy.value = false
  }
}

async function removeSelectedConversations() {
  await removeConversations(selectedConversationIds.value)
}

async function handleAgentSyncMessage(message: AgentTabSyncMessage) {
  if (message.type === 'conversation-deleted') {
    const targets = [...new Set(message.conversationIds || [])]
    if (!targets.length) return
    const targetSet = new Set(targets)
    const activeDeleted = targetSet.has(agentConversationId.value)
    const beforeCount = conversations.value.length
    conversations.value = conversations.value.filter((item) => !targetSet.has(item.id))
    conversationTotal.value = Math.max(
      0,
      conversationTotal.value - Math.max(
        beforeCount - conversations.value.length,
        activeDeleted ? 1 : 0,
      ),
    )
    selectedConversationIds.value = selectedConversationIds.value.filter((id) => !targetSet.has(id))
    for (const conversationId of targets) {
      deletedConversationIds.add(conversationId)
      cancelConversationTask(conversationId)
    }
    if (!activeDeleted) return
    clearAttachments()
    input.value = ''
    agentActiveController.value = null
    agentActiveTaskId.value = ''
    beginAgentProductContext(true)
    stopWaitingTimer()
    conversationConflict.value = false
    agentConversationId.value = ''
    agentConversationTitle.value = '新对话'
    agentConversationRevision.value = 0
    messages.value = [welcomeMessage()]
    hiddenMessageCount.value = 0
    selectedGalleryIndex.value = {}
    sending.value = false
    stopRequested.value = false
    streamText.value = ''
    liveTools.value = []
    liveImages.value = []
    waitingStage.value = ''
    waitingConnection.value = 'connected'
    conversationBusy.value = false
    return
  }
  const summary = message.summary
  if (!summary) return
  upsertConversationSummary(summary)
  if (
    summary.id !== agentConversationId.value
    || summary.revision <= agentConversationRevision.value
    || conversationBusy.value
    || sending.value
    || conversationTaskRuns.has(agentConversationId.value)
    || conversationConflict.value
  ) return
  conversationBusy.value = true
  try {
    const current = await getEcommerceAgentConversation(summary.id)
    if (agentConversationId.value !== summary.id || current.revision <= agentConversationRevision.value) return
    agentConversationTitle.value = current.title
    const activeTaskId = applyConversationSnapshot(
      current.messages || [],
      current.state || {},
      current.revision,
    )
    if (activeTaskId) await resumeActiveTask(activeTaskId)
    else await scrollToBottom()
  } catch (error) {
    console.warn('同步其他标签页的对话失败', error)
  } finally {
    conversationBusy.value = false
  }
}

async function loadPage() {
  if (window.matchMedia('(max-width: 980px)').matches) historyOpen.value = false
  try {
    const me = await getMe()
    if (agentSessionOwnerId.value !== null && agentSessionOwnerId.value !== me.id) {
      resetAgentImageSession(me.id)
      conversations.value = []
      if (!messages.value.length) messages.value = [welcomeMessage()]
    } else if (agentSessionOwnerId.value === null) {
      agentSessionOwnerId.value = me.id
    }
    loadReadConversationTasks(me.id)
  } catch (error) {
    console.warn('读取 Agent 会话归属失败', error)
  }
  const [catalogResult, availabilityResult] = await Promise.allSettled([
    getEcommerceCatalog(),
    getImageAvailability(),
  ])
  let assistantConfigured = false
  if (catalogResult.status === 'fulfilled') {
    assistantConfigured = Boolean(catalogResult.value.assistant?.configured)
    ecomTemplates.value = catalogResult.value.templates || []
  } else {
    console.warn('加载 Agent 配置失败', catalogResult.reason)
  }
  ecommerceAgentConfigured.value = assistantConfigured
  let imageAvailable = false
  if (availabilityResult.status === 'fulfilled') {
    imageAvailability.value = availabilityResult.value
    imageAvailable = Boolean((availabilityResult.value as { available?: boolean } | null)?.available)
    ensureAgentImageModel()
  } else {
    console.warn('加载生图渠道可用性失败', availabilityResult.reason)
  }
  configured.value = assistantConfigured || imageAvailable
  await loadConversationList(false)
  if (agentSessionHydrated.value) {
    const activeTaskId = agentActiveTaskId.value
      || conversationTaskRuns.get(agentConversationId.value)?.taskId
      || ''
    if (activeTaskId) await resumeActiveTask(activeTaskId)
    else void scrollToBottom()
    return
  }
  let activeTaskIdToResume = ''
  try {
    const draft = await getEcommerceChatDraft()
    const rawMessages = draft.messages || []
    const draftConversationId = typeof draft.state?.conversation_id === 'string'
      ? draft.state.conversation_id
      : ''
    if (draftConversationId) {
      const knownSummary = conversations.value.find(
        (item) => item.id === draftConversationId,
      )
      let draftTitle = draft.conversation?.title || knownSummary?.title || ''
      let draftRevision = draft.conversation?.revision || knownSummary?.revision || 0
      if (!draftTitle || !draftRevision) {
        try {
          const detail = await getEcommerceAgentConversation(draftConversationId)
          draftTitle = detail.title || '新对话'
          draftRevision = detail.revision || draftRevision
        } catch (error) {
          console.warn('读取当前 Agent 对话标题失败', error)
        }
      }
      agentConversationId.value = draftConversationId
      agentConversationTitle.value = draftTitle || '新对话'
      activeTaskIdToResume = applyConversationSnapshot(
        rawMessages,
        draft.state || {},
        draftRevision,
      )
    } else {
      beginAgentProductContext(true)
      messages.value = [welcomeMessage()]
      hiddenMessageCount.value = 0
      selectedGalleryIndex.value = {}
      agentConversationId.value = ''
      agentConversationTitle.value = '新对话'
      await saveDraft()
    }
    agentSessionHydrated.value = true
  } catch (error) {
    console.warn('加载 Agent 对话失败', error)
  }
  if (activeTaskIdToResume) await resumeActiveTask(activeTaskIdToResume)
  await scrollToBottom(true)
}

onMounted(() => {
  stopAgentSync = subscribeAgentSync((message) => {
    void handleAgentSyncMessage(message)
  })
  void loadPage()
})

watch(
  [
    () => messages.value.length,
    () => liveTools.value.length,
    () => liveImages.value.length,
    () => streamText.value.length,
  ],
  () => {
    if (!disposed) void scrollToBottom()
  },
)

onBeforeUnmount(() => {
  disposed = true
  stopAgentSync?.()
  stopAgentSync = null
  clearAttachments()
})
</script>

<template>
  <div class="agent-page">
    <ImageWorkbenchModes active="agent" />
    <div v-if="!configured" class="agent-notice">管理员尚未配置可用模型。</div>
    <div class="agent-shell">
      <aside v-if="historyOpen" class="agent-history">
        <header class="agent-history-head">
          <span><el-icon><Clock /></el-icon>创作历史</span>
          <button type="button" class="agent-icon-button" title="关闭创作历史" @click="historyOpen = false">
            <el-icon><Close /></el-icon>
          </button>
        </header>
        <button type="button" class="agent-history-new" @click="startNewConversation">
          <el-icon><Plus /></el-icon>
          新建对话
        </button>
        <div class="agent-history-bar">
          <template v-if="conversationManaging">
            <el-checkbox
              :model-value="allConversationsSelected"
              :indeterminate="selectedConversationIds.length > 0 && !allConversationsSelected"
              @change="toggleAllConversations"
            >全选</el-checkbox>
            <button type="button" class="agent-history-manage" @click="toggleConversationManager">
              <el-icon><Close /></el-icon>
              退出管理
            </button>
          </template>
          <template v-else>
            <span>{{ conversationTotal || conversations.length }} 条对话</span>
            <button type="button" class="agent-history-manage" @click="toggleConversationManager">
              <el-icon><Finished /></el-icon>
              批量管理
            </button>
          </template>
        </div>
        <div class="agent-history-list">
          <div v-if="conversationLoading" class="agent-history-empty">正在读取...</div>
          <div v-else-if="!conversations.length" class="agent-history-empty">暂无对话</div>
          <div
            v-for="item in conversations"
            :key="item.id"
            class="agent-history-item"
            :class="{ 'is-active': item.id === agentConversationId, 'is-managing': conversationManaging }"
          >
            <template v-if="renamingConversationId === item.id">
              <el-input
                v-model="renamingConversationTitle"
                size="small"
                maxlength="120"
                autofocus
                @keydown.enter.prevent="saveConversationRename"
                @keydown.esc.prevent="cancelRenameConversation"
              />
              <button
                type="button"
                class="agent-icon-button"
                title="保存标题"
                @click="saveConversationRename"
              >
                <el-icon><Check /></el-icon>
              </button>
              <button
                type="button"
                class="agent-icon-button"
                title="取消"
                @click="cancelRenameConversation"
              >
                <el-icon><Close /></el-icon>
              </button>
            </template>
            <template v-else>
              <el-checkbox
                v-if="conversationManaging"
                :model-value="selectedConversationIds.includes(item.id)"
                class="agent-history-check"
                @click.stop
                @change="toggleConversationSelection(item.id)"
              />
              <button
                type="button"
                class="agent-history-item-main"
                @click="handleConversationClick(item)"
              >
                <span class="agent-history-icon"><el-icon><ChatDotRound /></el-icon></span>
                <span class="agent-history-copy">
                  <strong>{{ item.title }}</strong>
                  <small
                    :class="conversationTaskState(item) ? `is-${conversationTaskState(item)}` : ''"
                  >
                    <i
                      v-if="conversationTaskState(item)"
                      class="agent-history-state-dot"
                    />
                    <span v-else><el-icon><Clock /></el-icon>{{ formatConversationTime(item.updated_at) }}</span>
                    <span v-if="conversationTaskState(item) === 'running'">生成中</span>
                    <span v-else-if="conversationTaskState(item) === 'succeeded'">已完成</span>
                    <span v-else-if="conversationTaskState(item) === 'failed'">生成失败</span>
                  </small>
                </span>
              </button>
              <button
                v-if="!conversationManaging && isConversationRunning(item.id)"
                type="button"
                class="agent-history-stop"
                title="停止生成"
                :disabled="stoppingConversationIds.includes(item.id)"
                @click.stop="stopConversationRun(item)"
              >
                <el-icon><VideoPause /></el-icon>
              </button>
              <span v-if="!conversationManaging" class="agent-history-menu-wrap" @click.stop>
                <el-dropdown
                  trigger="click"
                  @command="handleConversationCommand($event, item)"
                >
                  <button type="button" class="agent-icon-button" title="管理对话">
                    <el-icon><MoreFilled /></el-icon>
                  </button>
                  <template #dropdown>
                    <el-dropdown-menu>
                      <el-dropdown-item command="rename">
                        <el-icon><EditPen /></el-icon>重命名
                      </el-dropdown-item>
                      <el-dropdown-item divided command="delete">
                        <el-icon><Delete /></el-icon>删除
                      </el-dropdown-item>
                    </el-dropdown-menu>
                  </template>
                </el-dropdown>
              </span>
            </template>
          </div>
          <button
            v-if="conversationHasMore"
            type="button"
            class="agent-history-more"
            :disabled="conversationLoadingMore"
            @click="loadConversationList(true, true)"
          >{{ conversationLoadingMore ? '加载中...' : '加载更多对话' }}</button>
        </div>
        <div v-if="conversationManaging" class="agent-history-batch">
          <span>已选择 {{ selectedConversationIds.length }} 条</span>
          <el-button
            type="danger"
            size="small"
            :icon="Delete"
            :disabled="!selectedConversationIds.length"
            :loading="conversationBusy"
            @click="removeSelectedConversations"
          >批量删除</el-button>
        </div>
      </aside>
      <div class="agent-chat-column">
        <button
          v-if="!historyOpen"
          type="button"
          class="agent-history-open"
          title="打开创作历史"
          @click="historyOpen = true"
        >
          <el-icon><Menu /></el-icon>
        </button>
        <button
          type="button"
          class="agent-assets-toggle"
          :class="{ 'is-active': assetPanelOpen }"
          title="资产与提示词"
          @click="toggleAssetPanel"
        >
          <el-icon><Picture /></el-icon>
        </button>
        <div ref="messagesEl" class="agent-messages" @scroll="onMessagesScroll">
          <div v-if="switchingConversation" class="agent-conversation-loading" aria-live="polite">
            <i />
            <i />
            <i />
          </div>
          <template v-else>
            <button
              v-if="hasOlderMessages"
              type="button"
              class="agent-load-older"
              :disabled="loadingOlderMessages"
              @click="loadOlderMessages"
            >{{ loadingOlderMessages ? '加载中...' : '加载更早消息' }}</button>
            <template v-for="message in visibleMessages" :key="message.id">
            <div v-if="message.role === 'system' && message.toolName" class="agent-tool-card" :class="{ 'is-error': message.toolStatus === 'error' }">
              <div>
                <span class="agent-tool-dot" />
                <strong>{{ message.toolName }}</strong>
                <small v-if="message.durationMs">{{ (message.durationMs / 1000).toFixed(1) }}s</small>
              </div>
              <p v-if="message.toolDetail">{{ message.toolDetail }}</p>
            </div>
            <div v-else-if="message.role === 'system' && message.contextBreak" class="agent-context-break">
              <span>{{ message.content }}</span>
            </div>
            <div v-else-if="message.role === 'system'" class="agent-error-card">
              <span>{{ message.content }}</span>
              <el-button
                v-if="canRetryMessage(message)"
                size="small"
                link
                type="primary"
                :disabled="sending"
                @click="retryFailedMessage(message.id)"
              >重试</el-button>
            </div>
            <div v-else-if="message.role === 'user'" class="agent-user-row">
              <div class="agent-user-content">
                <div v-if="messageAttachments(message).length" class="agent-user-images">
                  <img
                    v-for="item in messageAttachments(message)"
                    :key="`${item.id}-${item.filename}`"
                    :src="item.url"
                    :alt="item.filename"
                    class="agent-user-image"
                  >
                </div>
                <div v-if="message.content" class="agent-user-bubble">{{ message.content }}</div>
                <div v-if="message.content" class="agent-user-meta">
                  <time>{{ formatMessageClock(message.timestamp) }}</time>
                  <button type="button" title="复制输入内容" @click="copyUserMessage(message)">
                    <el-icon><CopyDocument /></el-icon>
                  </button>
                </div>
              </div>
              <span class="agent-user-avatar" aria-label="用户"><el-icon><UserFilled /></el-icon></span>
            </div>
            <div v-else-if="message.streaming" class="agent-assistant-row">
              <template v-if="message.content">
                <div class="agent-assistant-card agent-assistant-card--streaming" v-html="renderChatMarkdown(message.content)" />
              </template>
              <template v-else>
                <div class="agent-thinking-bubble agent-thinking-inline"><i /><i /><i /><em>{{ waitingCopy }}</em></div>
                <small class="agent-waiting-meta">已等待 {{ formatWaitingTime(waitingElapsed) }}</small>
              </template>
            </div>
            <div v-else class="agent-assistant-row" :class="{ 'is-result': Boolean(message.images?.length) }">
              <template v-if="message.images?.length">
                <div class="agent-result-shell">
                  <div class="agent-result-heading">
                    <h2>已为你生成图片</h2>
                    <div class="agent-result-timing">
                      <el-icon><Clock /></el-icon>
                      <time>{{ formatMessageClock(message.timestamp) }}</time>
                      <template v-if="message.durationMs">
                        <span aria-hidden>·</span>
                        <span>{{ (message.durationMs / 1000).toFixed(1) }}s</span>
                      </template>
                    </div>
                  </div>
                  <div class="agent-result-chips">
                    <span v-if="resultModelLabel(message)" :title="resultModelLabel(message)">{{ resultModelLabel(message) }}</span>
                    <span v-if="resultSizeLabel(message)" :title="`画幅：${resultSizeLabel(message)}`">{{ resultSizeLabel(message) }}</span>
                    <span v-if="resultQualityLabel(message)" :title="`质量：${resultQualityLabel(message)}`">{{ resultQualityLabel(message) }}</span>
                    <el-popover
                      v-if="resultModelLabel(message) || resultSizeLabel(message) || resultQualityLabel(message) || resultOutputLabel(message)"
                      placement="bottom-start"
                      :width="270"
                      trigger="click"
                    >
                      <template #reference>
                        <button type="button" class="agent-result-info" title="查看生成详情">
                          <el-icon><InfoFilled /></el-icon>
                        </button>
                      </template>
                      <dl class="agent-result-detail">
                        <div v-if="resultModelLabel(message)"><dt>模型</dt><dd>{{ resultModelLabel(message) }}</dd></div>
                        <div v-if="resultSizeLabel(message)"><dt>画幅</dt><dd>{{ resultSizeLabel(message) }}</dd></div>
                        <div v-if="resultQualityLabel(message)"><dt>质量</dt><dd>{{ resultQualityLabel(message) }}</dd></div>
                        <div v-if="resultOutputLabel(message)"><dt>格式</dt><dd>{{ resultOutputLabel(message) }}</dd></div>
                        <div><dt>生成耗时</dt><dd>{{ message.durationMs ? `${(message.durationMs / 1000).toFixed(1)} 秒` : '未记录' }}</dd></div>
                      </dl>
                    </el-popover>
                  </div>
                  <div class="agent-result-work">
                    <div class="agent-result-main">
                      <div
                        class="agent-result-media"
                        :class="{ 'is-loaded': loadedImageKeys[galleryPrimaryKey(message.id, message.images || [])] }"
                        :style="resultImageStyle(selectedMessageImage(message))"
                      >
                        <el-image
                          class="agent-result-image"
                          :src="selectedMessageImage(message)?.url"
                          :alt="selectedMessageImage(message)?.filename"
                          :preview-src-list="imagePreviewUrls(message.images || [])"
                          :initial-index="galleryIndex(message.id, (message.images || []).length)"
                          fit="contain"
                          loading="lazy"
                          preview-teleported
                          hide-on-click-modal
                          @load="markResultImageLoaded(galleryPrimaryKey(message.id, message.images || []))"
                        />
                      </div>
                      <div class="agent-result-actions">
                        <el-dropdown
                          v-if="(message.images || []).length > 1"
                          trigger="click"
                          @command="handleDownloadCommand($event, message.id, message.images || [])"
                        >
                          <el-button class="agent-action-button" :icon="Download">下载</el-button>
                          <template #dropdown>
                            <el-dropdown-menu>
                              <el-dropdown-item command="current">下载当前结果</el-dropdown-item>
                              <el-dropdown-item command="all">下载全部结果（{{ (message.images || []).length }}）</el-dropdown-item>
                            </el-dropdown-menu>
                          </template>
                        </el-dropdown>
                        <el-button
                          v-else
                          class="agent-action-button"
                          :icon="Download"
                          @click="downloadGalleryImage(message.id, message.images || [])"
                        >下载</el-button>
                        <el-dropdown trigger="click" @command="handleResultCommand($event, message)">
                          <button type="button" class="agent-result-more" title="更多操作">
                            <el-icon><MoreFilled /></el-icon>
                          </button>
                          <template #dropdown>
                            <el-dropdown-menu>
                              <el-dropdown-item command="copy-prompt">
                                <el-icon><CopyDocument /></el-icon>复制提示词
                              </el-dropdown-item>
                              <el-dropdown-item command="copy-link">
                                <el-icon><Link /></el-icon>复制链接
                              </el-dropdown-item>
                              <el-dropdown-item divided command="reference">
                                <el-icon><Link /></el-icon>{{ isResultReferenced(message) ? '取消引用' : '引用结果' }}
                              </el-dropdown-item>
                            </el-dropdown-menu>
                          </template>
                        </el-dropdown>
                      </div>
                    </div>
                    <aside v-if="(message.images || []).length > 1" class="agent-result-switcher">
                      <div class="agent-result-switcher-head">
                        <div>
                          <strong>更多</strong>
                          <small>{{ galleryIndex(message.id, (message.images || []).length) + 1 }} / {{ (message.images || []).length }}</small>
                        </div>
                        <div class="agent-result-switcher-arrows">
                          <button type="button" title="查看上一张" @click="scrollResultStrip(message.id, -1)">
                            <el-icon><ArrowLeft /></el-icon>
                          </button>
                          <button type="button" title="查看下一张" @click="scrollResultStrip(message.id, 1)">
                            <el-icon><ArrowRight /></el-icon>
                          </button>
                        </div>
                      </div>
                      <div
                        :ref="(element) => setResultStripRef(message.id, element)"
                        class="agent-result-strip"
                      >
                        <button
                          v-for="(image, imageIndex) in message.images"
                          :key="`${message.id}-thumb-${imageIndex}`"
                          type="button"
                          class="agent-result-thumb"
                          :class="{ 'is-active': imageIndex === galleryIndex(message.id, (message.images || []).length) }"
                          :aria-label="`查看生成结果 ${imageIndex + 1}`"
                          :aria-pressed="imageIndex === galleryIndex(message.id, (message.images || []).length)"
                          @click="selectGalleryImage(message.id, imageIndex)"
                        >
                          <img :src="image.thumbnail_url || image.url" :alt="image.filename" loading="lazy">
                        </button>
                      </div>
                    </aside>
                  </div>
                </div>
              </template>
              <template v-else>
                <div v-if="message.content" class="agent-assistant-card" v-html="renderChatMarkdown(message.content)" />
                <div v-if="message.usage || message.durationMs" class="agent-usage">
                  <span v-if="message.durationMs">{{ (message.durationMs / 1000).toFixed(1) }}s</span>
                  <span v-if="message.usage?.total_tokens">{{ message.usage.total_tokens.toLocaleString() }} tokens</span>
                  <span v-if="(message.usage?.cost_usd || message.usage?.cost || 0) > 0">
                    ${{ (message.usage?.cost_usd || message.usage?.cost || 0).toFixed(4) }}
                  </span>
                </div>
              </template>
            </div>
          </template>
          <div v-if="sending && liveTools.length" class="agent-live-tools">
            <div v-for="(tool, index) in liveTools" :key="`${tool.tool}-${index}`" class="agent-tool-card">
              <div><span class="agent-tool-dot is-running" /><strong>{{ tool.tool }}</strong></div>
              <p>{{ tool.label }}</p>
            </div>
          </div>
          <div v-if="sending && liveImages.length" class="agent-assistant-row is-result">
            <div class="agent-result-shell">
              <div class="agent-result-heading">
                <h2>已为你生成图片</h2>
                <div class="agent-result-timing">生成中…</div>
              </div>
              <div v-if="liveModelLabel || liveSizeLabel || liveQualityLabel" class="agent-result-chips">
                <span v-if="liveModelLabel">{{ liveModelLabel }}</span>
                <span v-if="liveSizeLabel">{{ liveSizeLabel }}</span>
                <span v-if="liveQualityLabel">{{ liveQualityLabel }}</span>
              </div>
              <div class="agent-result-work">
                <div class="agent-result-main">
                  <div
                    class="agent-result-media"
                    :class="{ 'is-loaded': loadedImageKeys[galleryPrimaryKey('__live__', liveImages)] }"
                    :style="resultImageStyle(liveSelectedImage)"
                  >
                    <el-image
                      class="agent-result-image"
                      :src="liveSelectedImage?.url"
                      :alt="liveSelectedImage?.filename"
                      :preview-src-list="imagePreviewUrls(liveImages)"
                      :initial-index="galleryIndex('__live__', liveImages.length)"
                      fit="contain"
                      preview-teleported
                      hide-on-click-modal
                      @load="markResultImageLoaded(galleryPrimaryKey('__live__', liveImages))"
                    />
                  </div>
                  <div class="agent-result-actions">
                    <el-button class="agent-action-button" :icon="Download" @click="downloadGalleryImage('__live__', liveImages)">下载</el-button>
                  </div>
                </div>
                <aside v-if="liveImages.length > 1" class="agent-result-switcher">
                  <div class="agent-result-switcher-head">
                    <div>
                      <strong>更多</strong>
                      <small>{{ galleryIndex('__live__', liveImages.length) + 1 }} / {{ liveImages.length }}</small>
                    </div>
                    <div class="agent-result-switcher-arrows">
                      <button type="button" title="查看上一张" @click="scrollResultStrip('__live__', -1)">
                        <el-icon><ArrowLeft /></el-icon>
                      </button>
                      <button type="button" title="查看下一张" @click="scrollResultStrip('__live__', 1)">
                        <el-icon><ArrowRight /></el-icon>
                      </button>
                    </div>
                  </div>
                  <div :ref="(element) => setResultStripRef('__live__', element)" class="agent-result-strip">
                    <button
                      v-for="(image, imageIndex) in liveImages"
                      :key="`live-thumb-${imageIndex}`"
                      type="button"
                      class="agent-result-thumb"
                      :class="{ 'is-active': imageIndex === galleryIndex('__live__', liveImages.length) }"
                      @click="selectGalleryImage('__live__', imageIndex)"
                    >
                      <img :src="image.thumbnail_url || image.url" :alt="image.filename" loading="lazy">
                    </button>
                  </div>
                </aside>
              </div>
            </div>
          </div>
          <div v-if="sending && !hasStreamingAssistant" class="agent-assistant-row">
            <div class="agent-thinking-bubble agent-thinking-inline"><i /><i /><i /><em>{{ waitingCopy }}</em></div>
            <small class="agent-waiting-meta">已等待 {{ formatWaitingTime(waitingElapsed) }}</small>
          </div>
          </template>
        </div>
        <button
          v-if="showScrollToBottom"
          type="button"
          class="agent-scroll-bottom"
          @click="scrollToBottom(true, 'smooth')"
        >
          <el-icon><ArrowDown /></el-icon>
          回到底部
        </button>
        <div v-if="conversationConflict" class="agent-conflict">
          <span>对话已在其他窗口更新</span>
          <el-button
            size="small"
            link
            type="primary"
            :disabled="sending"
            @click="refreshConflictedConversation"
          >加载最新</el-button>
        </div>
        <div class="agent-composer">
          <div v-if="attachments.length" class="agent-attachments">
            <div v-for="item in attachments" :key="item.localKey || item.id" class="agent-attachment">
              <img :src="item.url" :alt="item.filename">
              <div>
                <strong>{{ item.filename }}</strong>
                <span>{{ item.uploading ? '上传中…' : (item.mentionAlias || '已附加') }}</span>
              </div>
              <el-button
                circle
                size="small"
                :icon="Close"
                :disabled="sending"
                @click="removeAttachment(item.localKey || item.id)"
              />
            </div>
          </div>
          <div
            ref="composerBoxRef"
            class="agent-composer-box"
            :class="{ 'is-dragging': draggingFiles }"
            @paste="onComposerPaste"
            @dragover.prevent
            @dragenter.prevent="draggingFiles = true"
            @dragleave="onComposerDragLeave"
            @drop.prevent="onComposerDrop"
          >
            <div class="agent-composer-top">
              <el-button
                class="agent-composer-upload"
                circle
                :icon="UploadFilled"
                :loading="uploading"
                :disabled="sending"
                @click="fileInput?.click()"
              />
              <el-input
                v-model="input"
                type="textarea"
                :autosize="{ minRows: 2, maxRows: 6 }"
                resize="none"
                :disabled="sending"
                placeholder="输入你的创作想法、脚本或画面要求"
                @input="synchronizeMentionAttachments"
                @keydown="onInputKeydown"
              />
            </div>
            <div class="agent-composer-toolbar">
              <div class="agent-composer-tools">
                <el-dropdown trigger="click" :disabled="sending" @command="handleComposerModeCommand">
                  <el-button class="agent-tool-button" :disabled="sending">
                    <span class="agent-tool-button__content">
                      {{ composerModeLabel }}
                      <el-icon><ArrowDown /></el-icon>
                    </span>
                  </el-button>
                  <template #dropdown>
                    <el-dropdown-menu>
                      <el-dropdown-item command="auto">自动识别</el-dropdown-item>
                      <el-dropdown-item command="image">普通生图</el-dropdown-item>
                      <el-dropdown-item command="ecommerce" :disabled="!ecommerceAgentConfigured">电商生图</el-dropdown-item>
                    </el-dropdown-menu>
                  </template>
                </el-dropdown>
                <el-dropdown trigger="click" :disabled="sending || !agentModelOptions.length" @command="handleComposerModelCommand">
                  <el-button
                    class="agent-tool-button agent-tool-button--model"
                    :disabled="sending || !agentModelOptions.length"
                    :title="composerModelFullLabel"
                  >
                    <span class="agent-tool-button__content">
                      <el-icon><Picture /></el-icon>
                      <span class="agent-tool-button__label">{{ composerModelLabel }}</span>
                      <el-icon><ArrowDown /></el-icon>
                    </span>
                  </el-button>
                  <template #dropdown>
                    <el-dropdown-menu class="agent-model-menu">
                      <el-dropdown-item
                        v-for="item in agentModelOptions"
                        :key="item.value"
                        :command="item.value"
                        :disabled="item.value === selectedImageModel"
                      >{{ item.label }}</el-dropdown-item>
                    </el-dropdown-menu>
                  </template>
                </el-dropdown>
                <el-popover placement="top-start" :width="286" trigger="click">
                  <template #reference>
                    <el-button class="agent-tool-button" :icon="Setting" :disabled="sending">智能参数</el-button>
                  </template>
                  <div class="agent-param-panel">
                    <label>
                      <span>画幅</span>
                      <el-select v-model="imageSize" size="small" @change="saveComposerSettings">
                        <el-option label="自动" value="" />
                        <el-option v-for="item in agentSizeOptions" :key="item" :label="item" :value="item" />
                      </el-select>
                    </label>
                    <label>
                      <span>质量</span>
                      <el-select v-model="imageQuality" size="small" @change="saveComposerSettings">
                        <el-option
                          v-for="item in agentQualityOptions"
                          :key="item"
                          :label="composerQualityLabels[item] || item"
                          :value="item"
                        />
                      </el-select>
                    </label>
                    <label>
                      <span>格式</span>
                      <el-select v-model="imageFormat" size="small" @change="saveComposerSettings">
                        <el-option v-for="item in agentFormatOptions" :key="item" :label="item.toUpperCase()" :value="item" />
                      </el-select>
                    </label>
                    <label>
                      <span>数量</span>
                      <el-input-number
                        v-model="imageCount"
                        size="small"
                        :min="1"
                        :max="agentMaxImageCount"
                        controls-position="right"
                        @change="saveComposerSettings"
                      />
                    </label>
                  </div>
                </el-popover>
                <el-button
                  class="agent-tool-button"
                  :disabled="sending || uploading"
                  @click="startComposerMention"
                ><span class="agent-tool-symbol">@</span>引用</el-button>
                <el-button
                  class="agent-tool-button"
                  :icon="CollectionTag"
                  :disabled="sending || uploading"
                  @click="openAssetPanel('library')"
                >使用 Skill</el-button>
                <el-button
                  class="agent-tool-button"
                  :icon="MagicStick"
                  :loading="promptOptimizing"
                  :disabled="sending || uploading || !input.trim()"
                  @click="optimizeAgentPrompt"
                >优化</el-button>
              </div>
              <el-button
                v-if="sending"
                class="agent-send-button"
                circle
                type="danger"
                :icon="VideoPause"
                title="停止"
                @click="stopMessage"
              />
              <el-button
                v-else
                class="agent-send-button"
                circle
                type="primary"
                :icon="Promotion"
                :disabled="!canSend"
                title="发送"
                @click="sendMessage"
              />
            </div>
          </div>
        </div>
      </div>
      <aside v-if="assetPanelOpen" class="agent-assets">
        <header class="agent-assets-head">
          <span>资产</span>
          <button type="button" class="agent-icon-button" title="关闭资产面板" @click="closeAssetPanel">
            <el-icon><Close /></el-icon>
          </button>
        </header>
        <nav class="agent-assets-tabs">
          <button
            type="button"
            :class="{ 'is-active': assetPanelTab === 'conversation' }"
            @click="selectAssetPanelTab('conversation')"
          >当前对话</button>
          <button
            type="button"
            :class="{ 'is-active': assetPanelTab === 'media' }"
            @click="selectAssetPanelTab('media')"
          >素材库<small>{{ materialTotal || '' }}</small></button>
          <button
            type="button"
            :class="{ 'is-active': assetPanelTab === 'mine' }"
            @click="selectAssetPanelTab('mine')"
          >我的提示词<small>{{ myPrompts.length + ecomStylePresets.length || '' }}</small></button>
          <button
            type="button"
            :class="{ 'is-active': assetPanelTab === 'library' }"
            @click="selectAssetPanelTab('library')"
          >提示词库</button>
        </nav>
        <div class="agent-assets-body">
          <template v-if="assetPanelTab === 'conversation'">
            <div v-if="conversationAssets.length" class="agent-assets-grid">
              <div v-for="asset in conversationAssets" :key="asset.key" class="agent-asset-card">
                <button
                  type="button"
                  class="agent-asset-thumb"
                  :class="{ 'is-active': isConversationAssetAttached(asset) }"
                  :disabled="sending || assetBusyKey === `conversation:${asset.id}`"
                  @click="useConversationAssetAsReference(asset)"
                >
                  <img :src="asset.thumbnail_url || asset.url" :alt="asset.filename" loading="lazy">
                  <span>{{ assetBusyKey === `conversation:${asset.id}` ? '处理中…' : (isConversationAssetAttached(asset) ? '已选参考' : '用作参考') }}</span>
                </button>
                <div class="agent-asset-caption">
                  <span>{{ asset.description }}</span>
                  <button type="button" title="下载" @click="downloadAgentImage(asset)">
                    <el-icon><Download /></el-icon>
                  </button>
                </div>
              </div>
            </div>
            <el-empty v-else description="当前对话暂无图片" />
          </template>
          <template v-else-if="assetPanelTab === 'media'">
            <div class="agent-asset-tools">
              <el-radio-group v-model="materialSort" size="small" @change="loadMaterialLibrary">
                <el-radio-button value="recent">最近</el-radio-button>
                <el-radio-button value="used">常用</el-radio-button>
              </el-radio-group>
              <el-button
                size="small"
                :icon="UploadFilled"
                :loading="materialUploading"
                @click="materialFileInput?.click()"
              >上传</el-button>
            </div>
            <div v-loading="materialLoading" class="agent-assets-grid">
              <button
                v-for="material in materialItems"
                :key="material.id"
                type="button"
                class="agent-asset-tile"
                :class="{ 'is-active': isMaterialAttached(material) }"
                :disabled="sending"
                @click="toggleMaterialAttachment(material)"
              >
                <img :src="material.url" :alt="material.filename" loading="lazy">
                <span>{{ isMaterialAttached(material) ? '已选参考' : '用作参考' }}</span>
              </button>
              <el-empty v-if="!materialLoading && !materialItems.length" description="素材库还是空的" />
            </div>
          </template>
          <template v-else>
            <div class="agent-asset-tools">
              <el-input
                v-model="assetPromptSearch"
                size="small"
                clearable
                placeholder="搜索"
                :prefix-icon="Search"
              />
              <el-button
                v-if="assetPanelTab === 'mine'"
                size="small"
                :loading="assetPromptSaving"
                @click="saveCurrentPrompt"
              >保存当前输入</el-button>
            </div>
            <div v-loading="promptLibraryLoading" class="agent-prompt-list">
              <template v-if="assetPanelTab === 'mine'">
                <section v-if="filteredStylePresets.length">
                  <h4>品牌风格</h4>
                  <div v-for="preset in filteredStylePresets" :key="preset.id" class="agent-prompt-card">
                    <div>
                      <strong>{{ preset.name }}</strong>
                      <p>{{ preset.style_lock.visual_direction }}</p>
                    </div>
                    <el-button size="small" link type="primary" @click="applyStylePreset(preset)">应用</el-button>
                  </div>
                </section>
                <section v-if="filteredMyPrompts.length">
                  <h4>我的提示词</h4>
                  <div v-for="preset in filteredMyPrompts" :key="preset.id" class="agent-prompt-card">
                    <div>
                      <strong>{{ preset.name }}</strong>
                      <p>{{ preset.prompt }}</p>
                    </div>
                    <div class="agent-prompt-actions">
                      <el-button size="small" link type="primary" @click="insertPromptText(preset.prompt)">使用</el-button>
                      <button type="button" class="agent-prompt-delete" title="删除" @click="deleteUserPrompt(preset)">
                        <el-icon><Delete /></el-icon>
                      </button>
                    </div>
                  </div>
                </section>
                <el-empty
                  v-if="!promptLibraryLoading && !filteredStylePresets.length && !filteredMyPrompts.length"
                  description="暂无提示词"
                />
              </template>
              <template v-else>
                <section v-if="filteredSystemPrompts.length">
                  <h4>系统提示词</h4>
                  <div v-for="preset in filteredSystemPrompts" :key="preset.id" class="agent-prompt-card">
                    <div>
                      <strong>{{ preset.name }}</strong>
                      <p>{{ preset.prompt }}</p>
                    </div>
                    <el-button size="small" link type="primary" @click="insertPromptText(preset.prompt)">使用</el-button>
                  </div>
                </section>
                <section v-if="filteredTemplates.length">
                  <h4>电商模板</h4>
                  <div v-for="template in filteredTemplates" :key="template.id" class="agent-prompt-card">
                    <div>
                      <strong>{{ template.name }}</strong>
                      <p>{{ templateSummary(template) }}</p>
                    </div>
                    <el-button size="small" link type="primary" @click="useTemplatePrompt(template)">使用</el-button>
                  </div>
                </section>
                <el-empty
                  v-if="!promptLibraryLoading && !filteredSystemPrompts.length && !filteredTemplates.length"
                  description="暂无提示词"
                />
              </template>
            </div>
          </template>
        </div>
      </aside>
    </div>
    <input ref="fileInput" class="agent-file-input" type="file" accept="image/png,image/jpeg,image/webp,image/gif" multiple @change="onFileChange">
    <input ref="materialFileInput" type="file" accept="image/png,image/jpeg,image/webp" multiple hidden @change="uploadMaterialFiles(($event.target as HTMLInputElement).files)">
  </div>
</template>

<style scoped>
.agent-page {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
  overflow: hidden;
  color: #0f172a;
}

.agent-page > :deep(.image-mode-bar) {
  flex: 0 0 auto;
}

.agent-notice {
  padding: 9px 12px;
  color: #92400e;
  background: #fffbeb;
  border: 1px solid #fde68a;
  border-radius: 9px;
  font-size: 12px;
}

.agent-shell {
  position: relative;
  min-height: 0;
  flex: 1;
  display: flex;
  overflow: hidden;
  background: #fff;
  border: 1px solid #e6edf7;
  border-radius: 18px;
  box-shadow: 0 10px 32px rgba(15, 23, 42, .06);
}

.agent-history {
  width: 292px;
  flex: 0 0 292px;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  background: #fff;
  border-right: 1px solid #e8edf3;
}

.agent-history-head {
  height: 52px;
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 12px 0 16px;
  border-bottom: 1px solid #eef2f6;
}

.agent-history-head > span {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  color: #111827;
  font-size: 14px;
  font-weight: 650;
}

.agent-history-head .el-icon {
  color: #4f46e5;
  font-size: 16px;
}

.agent-icon-button {
  width: 28px;
  height: 28px;
  display: inline-grid;
  place-items: center;
  flex: 0 0 auto;
  padding: 0;
  color: #64748b;
  background: transparent;
  border: 0;
  border-radius: 7px;
  cursor: pointer;
}

.agent-icon-button:hover {
  color: #111827;
  background: #f1f5f9;
}

.agent-history-new {
  height: 40px;
  margin: 12px 12px 8px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  color: #fff;
  background: #111827;
  border: 1px solid #111827;
  border-radius: 10px;
  font: inherit;
  font-size: 13px;
  font-weight: 650;
  cursor: pointer;
}

.agent-history-new:hover {
  background: #1f2937;
}

.agent-history-bar {
  min-height: 40px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 4px 12px 6px;
  color: #94a3b8;
  font-size: 11px;
}

.agent-history-manage {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 4px 6px;
  color: #64748b;
  background: transparent;
  border: 0;
  border-radius: 6px;
  font: inherit;
  font-size: 11px;
  cursor: pointer;
}

.agent-history-manage:hover {
  color: #111827;
  background: #f1f5f9;
}

.agent-history-list {
  min-height: 0;
  flex: 1;
  display: grid;
  align-content: start;
  gap: 5px;
  padding: 2px 8px 10px;
  overflow-y: auto;
  scrollbar-width: none;
}

.agent-history-list::-webkit-scrollbar {
  display: none;
}

.agent-history-empty {
  padding: 44px 10px;
  color: #94a3b8;
  font-size: 12px;
  text-align: center;
}

.agent-history-more {
  margin: 4px auto 2px;
  padding: 5px 10px;
  color: #64748b;
  background: transparent;
  border: 0;
  border-radius: 6px;
  font: inherit;
  font-size: 11px;
  cursor: pointer;
}

.agent-history-more:hover:not(:disabled) {
  color: #111827;
  background: #f1f5f9;
}

.agent-history-more:disabled {
  cursor: wait;
  opacity: .6;
}

.agent-history-item {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 2px;
  padding: 2px;
  border: 1px solid transparent;
  border-radius: 11px;
}

.agent-history-item:hover {
  background: #f7f9fb;
  border-color: #edf1f5;
}

.agent-history-item.is-active {
  background: #f1f5f9;
  border-color: #dbe3ec;
}

.agent-history-item.is-managing {
  padding-left: 6px;
}

.agent-history-check {
  flex: 0 0 auto;
}

.agent-history-item-main {
  min-width: 0;
  flex: 1;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 6px;
  color: inherit;
  text-align: left;
  background: transparent;
  border: 0;
  border-radius: 8px;
  font: inherit;
  cursor: pointer;
}

.agent-history-icon {
  width: 30px;
  height: 30px;
  display: grid;
  place-items: center;
  flex: 0 0 auto;
  color: #64748b;
  background: #eef2f6;
  border-radius: 8px;
  font-size: 15px;
}

.agent-history-copy {
  min-width: 0;
  flex: 1;
  display: grid;
  gap: 3px;
}

.agent-history-copy strong {
  overflow: hidden;
  color: #1e293b;
  font-size: 13px;
  font-weight: 560;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.agent-history-copy small {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: #94a3b8;
  font-size: 10px;
}

.agent-history-copy small .el-icon {
  font-size: 11px;
}

.agent-history-copy small.is-running {
  color: var(--tb-color-primary, #2563eb);
}

.agent-history-copy small.is-succeeded {
  color: #059669;
}

.agent-history-copy small.is-failed {
  color: #dc2626;
}

.agent-history-state-dot {
  width: 6px;
  height: 6px;
  display: inline-block;
  background: currentColor;
  border-radius: 50%;
}

.agent-history-copy small.is-running .agent-history-state-dot {
  animation: agent-pulse 1.1s ease-in-out infinite;
}

.agent-history-stop {
  width: 26px;
  height: 26px;
  flex: 0 0 auto;
  display: grid;
  place-items: center;
  padding: 0;
  color: #64748b;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 7px;
  cursor: pointer;
}

.agent-history-stop:hover {
  color: #dc2626;
  background: #fef2f2;
  border-color: #fecaca;
}

.agent-history-stop:disabled {
  opacity: .45;
  cursor: default;
}

.agent-history-menu-wrap {
  flex: 0 0 auto;
}

.agent-history-menu-wrap :deep(.el-dropdown) {
  display: block;
}

.agent-history-batch {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 12px;
  color: #64748b;
  background: #fff;
  border-top: 1px solid #e8edf3;
  font-size: 11px;
}

.agent-chat-column {
  position: relative;
  width: auto;
  min-width: 0;
  flex: 1;
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: #fff;
}

.agent-history-open {
  position: absolute;
  top: 14px;
  left: 14px;
  z-index: 3;
  width: 34px;
  height: 34px;
  display: grid;
  place-items: center;
  padding: 0;
  color: #475569;
  background: rgba(255, 255, 255, .92);
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  box-shadow: 0 4px 14px rgba(15, 23, 42, .08);
  cursor: pointer;
}

.agent-assets-toggle {
  position: absolute;
  top: 14px;
  right: 14px;
  z-index: 3;
  width: 34px;
  height: 34px;
  display: grid;
  place-items: center;
  padding: 0;
  color: #475569;
  background: rgba(255, 255, 255, .92);
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  box-shadow: 0 4px 14px rgba(15, 23, 42, .08);
  cursor: pointer;
}

.agent-assets-toggle.is-active {
  color: var(--tb-color-primary, #2563eb);
  background: #eff6ff;
  border-color: #bfdbfe;
}

.agent-messages {
  min-height: 0;
  flex: 1;
  display: grid;
  align-content: start;
  gap: 22px;
  overflow-y: auto;
  padding: 48px max(28px, calc((100% - 920px) / 2)) 32px;
  scrollbar-width: none;
}

.agent-messages::-webkit-scrollbar {
  display: none;
}

.agent-conversation-loading {
  display: grid;
  gap: 16px;
  padding: 18px 0;
}

.agent-conversation-loading i {
  display: block;
  height: 54px;
  border-radius: 14px;
  background: linear-gradient(90deg, #f1f5f9 20%, #e2e8f0 42%, #f1f5f9 64%);
  background-size: 220% 100%;
  animation: agent-shimmer 1.3s linear infinite;
}

.agent-conversation-loading i:nth-child(1) {
  width: min(52%, 420px);
  margin-left: auto;
}

.agent-conversation-loading i:nth-child(2) {
  width: min(78%, 680px);
  height: 86px;
}

.agent-conversation-loading i:nth-child(3) {
  width: min(42%, 340px);
  height: 180px;
}

.agent-load-older {
  justify-self: center;
  padding: 5px 11px;
  color: #64748b;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  font: inherit;
  font-size: 11px;
  cursor: pointer;
}

.agent-load-older:hover:not(:disabled) {
  color: #111827;
  background: #f1f5f9;
}

.agent-load-older:disabled {
  cursor: wait;
  opacity: .6;
}

.agent-tool-card {
  justify-self: start;
  max-width: min(88%, 720px);
  padding: 8px 11px;
  color: #64748b;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  font: 11px/1.55 inherit;
}

.agent-tool-card > div {
  display: flex;
  align-items: center;
  gap: 7px;
}

.agent-tool-card strong {
  font-weight: 650;
}

.agent-tool-card small {
  margin-left: auto;
  color: #94a3b8;
}

.agent-tool-card p {
  margin: 5px 0 0 14px;
}

.agent-tool-card.is-error {
  color: #991b1b;
  background: #fef2f2;
  border-color: #fecaca;
}

.agent-tool-dot {
  width: 7px;
  height: 7px;
  flex: 0 0 auto;
  background: #60a5fa;
  border-radius: 50%;
}

.agent-tool-dot.is-running {
  background: var(--tb-color-primary, #2563eb);
  animation: agent-pulse 1.1s ease-in-out infinite;
}

.agent-tool-card.is-error .agent-tool-dot {
  background: #dc2626;
}

.agent-context-break {
  display: flex;
  align-items: center;
  gap: 12px;
  color: #94a3b8;
  font-size: 11px;
}

.agent-context-break::before,
.agent-context-break::after {
  content: "";
  height: 1px;
  flex: 1;
  background: #e2e8f0;
}

.agent-error-card {
  justify-self: start;
  max-width: 92%;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 11px;
  color: #b91c1c;
  background: #fef2f2;
  border: 1px solid #fecaca;
  border-radius: 8px;
  font-size: 11px;
}

.agent-error-card > span {
  min-width: 0;
  flex: 1;
}

.agent-user-row {
  display: flex;
  justify-content: flex-end;
  align-items: flex-start;
  gap: 12px;
}

.agent-user-content {
  max-width: min(85%, 640px);
  display: grid;
  justify-items: stretch;
  gap: 6px;
}

.agent-user-image {
  max-width: 210px;
  max-height: 210px;
  object-fit: cover;
  border: 2px solid #bfdbfe;
  border-radius: 12px;
}

.agent-user-bubble {
  padding: 12px 18px;
  color: #111827;
  background: linear-gradient(135deg, #f3f1ff 0%, #ebeaff 100%);
  border-radius: 14px;
  font-size: 15px;
  line-height: 1.6;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.agent-user-meta {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 4px;
  min-height: 22px;
  color: #98a2b3;
  font-size: 11px;
}

.agent-user-meta button {
  width: 24px;
  height: 24px;
  display: grid;
  place-items: center;
  padding: 0;
  color: inherit;
  background: transparent;
  border: 0;
  border-radius: 6px;
  cursor: pointer;
}

.agent-user-meta button:hover {
  color: #475467;
  background: #f3f4f6;
}

.agent-user-avatar {
  width: 32px;
  height: 32px;
  flex: 0 0 auto;
  display: grid;
  place-items: center;
  margin-top: 4px;
  color: #fff;
  background: #66758e;
  border-radius: 50%;
  font-size: 15px;
}

.agent-assistant-row {
  display: grid;
  grid-template-columns: 40px minmax(0, 1fr);
  column-gap: 16px;
  row-gap: 9px;
  justify-items: start;
  align-items: start;
}

.agent-assistant-row::before {
  content: "AI";
  grid-column: 1;
  grid-row: 1;
  width: 40px;
  height: 40px;
  display: grid;
  place-items: center;
  color: #615cff;
  background: #fff;
  border: 1px solid #b9b5ff;
  border-radius: 50%;
  box-shadow: 0 4px 14px rgba(97, 92, 255, .08);
  font-size: 12px;
  font-weight: 800;
  letter-spacing: .02em;
}

.agent-assistant-row > * {
  grid-column: 2;
  min-width: 0;
}

.agent-assistant-row.is-result {
  row-gap: 0;
}

.agent-assistant-card {
  max-width: min(100%, 760px);
  padding: 14px 17px;
  color: #334155;
  background: #f8fafc;
  border: 1px solid #e8eef6;
  border-radius: 6px 18px 18px 18px;
  box-shadow: 0 2px 7px rgba(15, 23, 42, .035);
  font-size: 14px;
  line-height: 1.75;
}

.agent-assistant-card--streaming::after {
  content: "";
  display: inline-block;
  width: 2px;
  height: 1.05em;
  margin-left: 3px;
  vertical-align: -2px;
  background: #60a5fa;
  border-radius: 2px;
  animation: agent-caret-blink .9s steps(1) infinite;
}

.agent-assistant-card :deep(> div + div) {
  margin-top: 5px;
}

.agent-assistant-card :deep(.ecom-md-heading) {
  color: #0f172a;
  font-weight: 650;
}

.agent-assistant-card :deep(.ecom-md-item) {
  display: flex;
  gap: 6px;
}

.agent-assistant-card :deep(.ecom-md-gap) {
  height: 6px;
}

.agent-assistant-card :deep(code) {
  padding: 1px 4px;
  background: #f1f5f9;
  border-radius: 4px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.agent-assistant-card :deep(.ecom-md-code) {
  padding: 8px 10px;
  overflow-x: auto;
  background: #f8fafc;
  border-radius: 7px;
}

.agent-assistant-card :deep(.ecom-md-code code) {
  padding: 0;
  background: transparent;
  white-space: pre;
}

.agent-assistant-card :deep(.ecom-md-quote) {
  padding: 4px 8px;
  color: #64748b;
  border-left: 3px solid #cbd5e1;
}

.agent-assistant-card :deep(a) {
  color: var(--tb-color-primary, #2563eb);
}

.agent-assistant-card :deep(.ecom-md-table) {
  max-width: 100%;
  margin: 6px 0;
  overflow-x: auto;
  scrollbar-width: none;
}

.agent-assistant-card :deep(.ecom-md-table)::-webkit-scrollbar {
  display: none;
}

.agent-assistant-card :deep(table) {
  width: 100%;
  border-collapse: collapse;
  font-size: 11px;
}

.agent-assistant-card :deep(th),
.agent-assistant-card :deep(td) {
  padding: 5px 8px;
  text-align: left;
  border: 1px solid #e5e7eb;
}

.agent-assistant-card :deep(th) {
  background: #f8fafc;
}

.agent-result-shell {
  width: 100%;
  min-width: 0;
  display: grid;
  gap: 10px;
  justify-items: start;
}

.agent-result-heading {
  min-width: 0;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.agent-result-heading h2 {
  margin: 0;
  color: #1f2937;
  font-size: 17px;
  font-weight: 650;
  line-height: 28px;
}

.agent-result-timing {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: #98a2b3;
  font-size: 11px;
  line-height: 20px;
  white-space: nowrap;
}

.agent-result-chips {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  min-height: 24px;
}

.agent-result-chips > span {
  max-width: 180px;
  height: 24px;
  display: inline-flex;
  align-items: center;
  padding: 0 8px;
  overflow: hidden;
  color: #667085;
  background: #fff;
  border: 1px solid #e9ecf0;
  border-radius: 6px;
  font-size: 11px;
  line-height: 1;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.agent-result-info {
  width: 24px;
  height: 24px;
  display: grid;
  place-items: center;
  padding: 0;
  color: #98a2b3;
  background: transparent;
  border: 0;
  border-radius: 6px;
  cursor: pointer;
}

.agent-result-info:hover {
  color: #344054;
  background: #f4f5f7;
}

.agent-result-detail {
  display: grid;
  gap: 9px;
  margin: 0;
}

.agent-result-detail > div {
  display: grid;
  grid-template-columns: 62px minmax(0, 1fr);
  gap: 8px;
  font-size: 12px;
  line-height: 1.5;
}

.agent-result-detail dt {
  color: #8b949f;
}

.agent-result-detail dd {
  min-width: 0;
  margin: 0;
  color: #3c4652;
  overflow-wrap: anywhere;
}

.agent-result-work {
  min-width: 0;
  max-width: 100%;
  display: flex;
  align-items: flex-start;
  gap: 12px;
}

.agent-result-main {
  min-width: 0;
  display: grid;
  gap: 8px;
}

.agent-result-media {
  position: relative;
  width: min(340px, 100%);
  max-height: min(500px, 68vh);
  min-height: 120px;
  display: grid;
  place-items: center;
  overflow: hidden;
  background: #f8f9fb;
  border: 1px solid #e4e7ec;
  border-radius: 12px;
  box-shadow: 0 4px 18px rgba(15, 23, 42, .035);
}

.agent-result-image {
  display: block;
  width: 100%;
  height: 100%;
  cursor: zoom-in;
}

.agent-result-image :deep(img) {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: contain;
  background: #f8f9fb;
  opacity: 0;
  transform: scale(1.01);
  transition: opacity .26s ease, transform .26s ease;
}

.agent-result-media.is-loaded .agent-result-image :deep(img) {
  opacity: 1;
  transform: none;
}

.agent-result-actions {
  display: flex;
  align-items: center;
  gap: 6px;
}

.agent-action-button {
  height: 32px;
  margin: 0;
  padding: 0 10px;
  color: #667085;
  background: #fff;
  border-color: #e4e7ec;
  border-radius: 6px;
  font-size: 11px;
  font-weight: 500;
}

.agent-action-button:hover {
  color: #344054;
  background: #f8f9fb;
  border-color: #d0d5dd;
}

.agent-result-more {
  width: 32px;
  height: 32px;
  display: grid;
  place-items: center;
  padding: 0;
  color: #667085;
  background: #fff;
  border: 1px solid #e4e7ec;
  border-radius: 6px;
  cursor: pointer;
}

.agent-result-more:hover {
  color: #344054;
  background: #f8f9fb;
  border-color: #d0d5dd;
}

.agent-result-switcher {
  width: 76px;
  flex: 0 0 76px;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.agent-result-switcher-head {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 20px;
  align-items: start;
  gap: 4px;
}

.agent-result-switcher-head > div:first-child {
  display: grid;
  gap: 1px;
}

.agent-result-switcher-head strong {
  color: #7b8491;
  font-size: 11px;
  font-weight: 500;
  line-height: 18px;
}

.agent-result-switcher-head small {
  color: #98a2b3;
  font-size: 10px;
  line-height: 15px;
  font-variant-numeric: tabular-nums;
}

.agent-result-switcher-arrows {
  display: grid;
  gap: 3px;
}

.agent-result-switcher-arrows button {
  width: 20px;
  height: 20px;
  display: grid;
  place-items: center;
  padding: 0;
  color: #667085;
  background: #fff;
  border: 1px solid #e4e7ec;
  border-radius: 5px;
  cursor: pointer;
}

.agent-result-switcher-arrows button:hover {
  color: #344054;
  background: #f8f9fb;
  border-color: #cfd4dc;
}

.agent-result-strip {
  max-height: min(500px, 68vh);
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 1px 3px 1px 1px;
  overflow-x: hidden;
  overflow-y: auto;
  scrollbar-width: none;
}

.agent-result-strip::-webkit-scrollbar {
  display: none;
}

.agent-result-thumb {
  position: relative;
  width: 64px;
  height: 48px;
  flex: 0 0 auto;
  padding: 0;
  overflow: hidden;
  background: #f5f6f8;
  border: 1px solid #e4e7ec;
  border-radius: 8px;
  cursor: pointer;
  transition: border-color .16s ease, box-shadow .16s ease;
}

.agent-result-thumb:hover {
  border-color: #b8bdc7;
}

.agent-result-thumb.is-active {
  border-color: var(--tb-color-primary, #2563eb);
  box-shadow: inset 0 0 0 2px var(--tb-color-primary, #2563eb);
}

.agent-result-thumb img {
  width: 100%;
  height: 100%;
  display: block;
  object-fit: cover;
}

.agent-usage {
  display: flex;
  gap: 8px;
  margin-top: -4px;
  color: #94a3b8;
  font-size: 10px;
}

.agent-live-tools {
  display: grid;
  gap: 9px;
}

.agent-thinking-bubble {
  min-height: 42px;
  display: flex;
  align-items: center;
  gap: 5px;
  padding: 10px 14px;
  color: #64748b;
  background: #f8fafc;
  border: 1px solid #e8eef6;
  border-radius: 6px 18px 18px 18px;
}

.agent-thinking-inline {
  min-width: min(100%, 280px);
}

.agent-thinking-bubble i {
  width: 6px;
  height: 6px;
  background: #60a5fa;
  border-radius: 50%;
  animation: agent-pulse 1.1s ease-in-out infinite;
}

.agent-thinking-bubble i:nth-child(2) {
  animation-delay: .15s;
}

.agent-thinking-bubble i:nth-child(3) {
  animation-delay: .3s;
}

.agent-thinking-bubble em {
  margin-left: 5px;
  font-size: 13px;
  font-style: normal;
}

.agent-waiting-meta {
  grid-column: 2;
  margin-top: -6px;
  color: #94a3b8;
  font-size: 10px;
  font-variant-numeric: tabular-nums;
}

.agent-composer {
  position: relative;
  flex: 0 0 auto;
  display: grid;
  gap: 10px;
  padding: 10px max(24px, calc((100% - 920px) / 2)) 18px;
  background: #fff;
}

.agent-conflict {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin: 0 max(24px, calc((100% - 920px) / 2)) 8px;
  padding: 7px 10px 7px 12px;
  color: #92400e;
  font-size: 12px;
  background: #fffbeb;
  border: 1px solid #fde68a;
  border-radius: 9px;
}

.agent-attachments {
  display: flex;
  gap: 8px;
  overflow-x: auto;
  scrollbar-width: none;
}

.agent-attachments::-webkit-scrollbar {
  display: none;
}

.agent-attachment {
  flex: 0 0 240px;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 10px;
  background: #eff6ff;
  border: 1px solid #bfdbfe;
  border-radius: 9px;
}

.agent-user-images {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 6px;
  max-width: 440px;
}

.agent-user-images .agent-user-image + .agent-user-image {
  margin-left: 0;
}

.agent-attachment img {
  width: 46px;
  height: 46px;
  object-fit: cover;
  border-radius: 6px;
}

.agent-attachment > div {
  min-width: 0;
  flex: 1;
  display: grid;
  gap: 3px;
}

.agent-attachment strong {
  overflow: hidden;
  color: #1e3a8a;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.agent-attachment span {
  color: #2563eb;
  font-size: 11px;
}

.agent-composer-box {
  display: grid;
  gap: 8px;
  padding: 11px 13px 12px;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 20px;
  box-shadow: 0 6px 24px rgba(15, 23, 42, .08);
}

.agent-composer-box.is-dragging {
  background: #f8faff;
  border-color: var(--tb-color-primary, #2563eb);
  box-shadow: 0 0 0 3px rgba(37, 99, 235, .1);
}

.agent-composer-top {
  display: flex;
  align-items: flex-start;
  gap: 10px;
}

.agent-composer-upload {
  width: 36px;
  height: 36px;
  flex: 0 0 auto;
  margin-top: 2px;
  color: #64748b;
  background: #f4f6f9;
  border-color: #e2e8f0;
}

.agent-composer-top :deep(.el-textarea) {
  min-width: 0;
  flex: 1;
}

.agent-composer-top :deep(.el-textarea__inner) {
  min-height: 54px !important;
  padding: 7px 4px;
  color: #0f172a;
  background: transparent;
  border: 0;
  box-shadow: none;
  font-size: 14px;
  line-height: 1.6;
}

.agent-composer-top :deep(.el-textarea__inner::placeholder) {
  color: #b6c0ce;
}

.agent-composer-top :deep(.el-textarea__inner:focus) {
  background: transparent;
  box-shadow: none;
}

.agent-composer-toolbar {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 10px;
}

.agent-composer-tools {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 7px;
  min-width: 0;
  max-width: 100%;
}

.agent-composer-tools > :deep(.el-dropdown) {
  min-width: 0;
  max-width: 100%;
}

.agent-composer-tools :deep(.el-button + .el-button) {
  margin-left: 0;
}

.agent-tool-button {
  height: 32px;
  max-width: 100%;
  margin: 0;
  padding: 0 11px;
  color: #475569;
  background: #fff;
  border-color: #e5eaf1;
  border-radius: 10px;
  font-size: 12px;
}

.agent-tool-button--model {
  padding-right: 9px;
  padding-left: 10px;
}

.agent-tool-button:hover {
  color: #0f172a;
  background: #f8fafc;
  border-color: #cbd5e1;
}

.agent-tool-button__content {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  max-width: 100%;
  line-height: 20px;
}

.agent-tool-button__label {
  display: block;
  min-width: 0;
  max-width: min(280px, 34vw);
  padding: 1px 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  line-height: 20px;
}

.agent-tool-button__content > .el-icon {
  flex: 0 0 auto;
}

.agent-model-menu {
  min-width: 240px;
  max-width: min(440px, calc(100vw - 32px));
}

.agent-model-menu :deep(.el-dropdown-menu__item) {
  height: auto;
  min-height: 34px;
  padding-top: 7px;
  padding-bottom: 7px;
  line-height: 1.45;
  white-space: normal;
  overflow-wrap: anywhere;
}

.agent-tool-symbol {
  margin-right: 4px;
  font-size: 15px;
  font-weight: 600;
  line-height: 1;
}

.agent-send-button {
  width: 38px;
  height: 38px;
  flex: 0 0 auto;
  margin: 0;
}

.agent-param-panel {
  display: grid;
  gap: 10px;
}

.agent-param-panel label {
  display: grid;
  grid-template-columns: 52px minmax(0, 1fr);
  align-items: center;
  gap: 10px;
  color: #64748b;
  font-size: 12px;
}

.agent-param-panel :deep(.el-select),
.agent-param-panel :deep(.el-input-number) {
  width: 100%;
}

.agent-scroll-bottom {
  position: absolute;
  left: 50%;
  bottom: 136px;
  z-index: 3;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 7px 13px;
  color: #475569;
  background: rgba(255, 255, 255, .96);
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  box-shadow: 0 5px 18px rgba(15, 23, 42, .1);
  font: inherit;
  font-size: 12px;
  transform: translateX(-50%);
  cursor: pointer;
}

.agent-scroll-bottom:hover {
  color: #111827;
  border-color: #cbd5e1;
}

.agent-file-input {
  display: none;
}

.agent-assets {
  width: 336px;
  flex: 0 0 336px;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  background: #fff;
  border-left: 1px solid #e8edf3;
}

.agent-assets-head {
  height: 52px;
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 12px 0 16px;
  border-bottom: 1px solid #eef2f6;
}

.agent-assets-head > span {
  color: #111827;
  font-size: 14px;
  font-weight: 650;
}

.agent-assets-tabs {
  flex: 0 0 auto;
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 2px;
  padding: 8px;
  background: #f8fafc;
  border-bottom: 1px solid #eef2f6;
}

.agent-assets-tabs button {
  height: 32px;
  min-width: 0;
  padding: 0 3px;
  overflow: hidden;
  color: #64748b;
  font: inherit;
  font-size: 11px;
  white-space: nowrap;
  text-overflow: ellipsis;
  background: transparent;
  border: 0;
  border-radius: 7px;
  cursor: pointer;
}

.agent-assets-tabs button.is-active {
  color: var(--tb-color-primary, #2563eb);
  font-weight: 650;
  background: #fff;
  box-shadow: 0 1px 5px rgba(15, 23, 42, .08);
}

.agent-assets-tabs small {
  margin-left: 2px;
  font-size: 9px;
  opacity: .72;
}

.agent-assets-body {
  min-height: 0;
  flex: 1;
  overflow-y: auto;
  padding: 12px;
  overscroll-behavior: contain;
  scrollbar-width: thin;
}

.agent-assets-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  align-content: start;
}

.agent-asset-card {
  min-width: 0;
  display: grid;
  gap: 5px;
}

.agent-asset-thumb,
.agent-asset-tile {
  position: relative;
  display: block;
  width: 100%;
  padding: 0;
  overflow: hidden;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 11px;
  cursor: pointer;
}

.agent-asset-thumb.is-active,
.agent-asset-tile.is-active {
  border-color: var(--tb-color-primary, #2563eb);
  box-shadow: 0 0 0 2px rgba(37, 99, 235, .12);
}

.agent-asset-thumb:disabled {
  cursor: wait;
  opacity: .72;
}

.agent-asset-tile:disabled {
  cursor: not-allowed;
  opacity: .65;
}

.agent-asset-thumb img,
.agent-asset-tile img {
  display: block;
  width: 100%;
  aspect-ratio: 1;
  object-fit: cover;
  background: #f8fafc;
}

.agent-asset-thumb span,
.agent-asset-tile span {
  position: absolute;
  right: 6px;
  bottom: 6px;
  left: 6px;
  padding: 5px 6px;
  color: #fff;
  font-size: 10px;
  text-align: center;
  background: rgba(15, 23, 42, .72);
  border-radius: 6px;
  opacity: 0;
  pointer-events: none;
  transition: opacity .16s ease;
}

.agent-asset-thumb:hover span,
.agent-asset-thumb.is-active span,
.agent-asset-tile:hover span,
.agent-asset-tile.is-active span {
  opacity: 1;
}

.agent-asset-caption {
  min-width: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 4px;
  padding: 0 2px;
  color: #64748b;
  font-size: 11px;
}

.agent-asset-caption > span {
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.agent-asset-caption button,
.agent-prompt-delete {
  display: grid;
  flex: 0 0 auto;
  place-items: center;
  padding: 3px;
  color: #64748b;
  background: transparent;
  border: 0;
  border-radius: 5px;
  cursor: pointer;
}

.agent-asset-caption button:hover,
.agent-prompt-delete:hover {
  color: #111827;
  background: #f1f5f9;
}

.agent-asset-tools {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
}

.agent-asset-tools > .el-input {
  min-width: 0;
  flex: 1;
}

.agent-prompt-list {
  display: grid;
  gap: 16px;
}

.agent-prompt-list section {
  display: grid;
  gap: 8px;
}

.agent-prompt-list h4 {
  margin: 0;
  color: #64748b;
  font-size: 11px;
  font-weight: 650;
}

.agent-prompt-card {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 10px;
  background: #f8fafc;
  border: 1px solid #e8eef6;
  border-radius: 10px;
}

.agent-prompt-card > div:first-child {
  min-width: 0;
  flex: 1;
}

.agent-prompt-card strong {
  display: block;
  margin-bottom: 4px;
  color: #1e293b;
  font-size: 12px;
}

.agent-prompt-card p {
  display: -webkit-box;
  margin: 0;
  overflow: hidden;
  color: #64748b;
  font-size: 11px;
  line-height: 1.5;
  overflow-wrap: anywhere;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 3;
}

.agent-prompt-actions {
  display: flex;
  align-items: center;
  gap: 2px;
  flex: 0 0 auto;
}

.agent-assets-body :deep(.el-empty) {
  padding: 32px 0;
}

.agent-assets-grid :deep(.el-empty) {
  grid-column: 1 / -1;
}

@keyframes agent-pulse {
  50% {
    opacity: .45;
  }
}

@keyframes agent-shimmer {
  from {
    background-position: 180% 0;
  }
  to {
    background-position: -40% 0;
  }
}

@keyframes agent-caret-blink {
  50% {
    opacity: 0;
  }
}

@media (max-width: 980px) {
  .agent-history {
    position: absolute;
    inset: 0 auto 0 0;
    z-index: 6;
    width: min(86vw, 310px);
    flex-basis: auto;
    border-right: 1px solid #e2e8f0;
    box-shadow: 12px 0 30px rgba(15, 23, 42, .12);
  }
}

@media (max-width: 1180px) {
  .agent-assets {
    position: absolute;
    inset: 0 0 0 auto;
    z-index: 7;
    width: min(360px, calc(100% - 20px));
    flex-basis: auto;
    border-left: 1px solid #e2e8f0;
    box-shadow: -12px 0 30px rgba(15, 23, 42, .12);
  }
}

@media (max-width: 720px) {
  .agent-chat-column {
    min-height: 0;
    border-radius: 10px;
  }

  .agent-messages,
  .agent-composer {
    padding-right: 14px;
    padding-left: 14px;
  }

  .agent-result-work {
    flex-direction: column;
  }

  .agent-result-switcher {
    width: 100%;
    flex-basis: auto;
  }

  .agent-result-switcher-head {
    grid-template-columns: minmax(0, 1fr) auto;
  }

  .agent-result-switcher-arrows {
    grid-auto-flow: column;
  }

  .agent-result-strip {
    max-width: 100%;
    max-height: none;
    flex-direction: row;
    overflow-x: auto;
    overflow-y: hidden;
    padding-bottom: 3px;
  }

  .agent-assets {
    width: 100%;
  }

  .agent-assets-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}
</style>
