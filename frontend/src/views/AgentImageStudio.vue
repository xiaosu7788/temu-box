<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Close, Download, Picture, Refresh, UploadFilled } from '@element-plus/icons-vue'
import ImageWorkbenchModes from '../components/ImageWorkbenchModes.vue'
import { renderChatMarkdown } from '../chatMarkdown'
import { createImageGalleryZip, downloadBlob } from '../imageGalleryArchive'
import {
  cancelEcommerceAssistTask,
  createEcommerceAssistTask,
  generateEcommerceChatSlot,
  getEcommerceCatalog,
  getEcommerceChatDraft,
  getEcommerceAssistTask,
  getEcommerceProject,
  getImageJob,
  getImageMaterials,
  getMe,
  markImageMaterialsUsed,
  saveEcommerceChatDraft,
  streamEcommerceAssistTask,
  uploadImageMaterial,
  uploadImageReference,
} from '../api'
import type {
  EcomAgentPresentation,
  EcomAgentGeneratedResult,
  EcomAssistSuggestion,
  EcomAssistTask,
  EcomChatMessage,
  EcomProject,
  ImageMaterial,
} from '../api'
import { notifyError, notifySuccess } from '../feedback'
import {
  agentActiveController,
  agentActiveProject,
  agentActiveTaskId,
  agentLastResultContext,
  agentLiveImages,
  agentLiveTools,
  agentMessages,
  agentPlan,
  agentSending,
  agentSessionHydrated,
  agentSessionEpoch,
  agentSessionId,
  agentSessionOwnerId,
  agentStopRequested,
  agentStreamText,
  nextAgentMessageId,
  resetAgentImageSession,
  restoreAgentSessionId,
} from '../agentImageSession'
import type {
  AgentActiveProject,
  AgentAttachment,
  AgentImage,
  AgentMessage,
  AgentPlanState,
} from '../agentImageSession'

const welcomeText = [
  '想做什么图片？',
  '告诉我商品、用途、画面风格，或上传参考图，我会直接帮你生成。',
].join('\n')

const INTERNAL_AGENT_TOOLS = new Set(['get_template', 'generate_image', 'submit_result'])

let uploadSequence = 0
let disposed = false

const configured = ref(true)
const sending = agentSending
const stopRequested = agentStopRequested
const input = ref('')
const attachments = ref<AgentAttachment[]>([])
const uploading = computed(() => attachments.value.some((item) => item.uploading))
const fileInput = ref<HTMLInputElement | null>(null)
const materialDialogVisible = ref(false)
const materialLoading = ref(false)
const materialUploading = ref(false)
const materialSort = ref<'recent' | 'used'>('recent')
const materialItems = ref<ImageMaterial[]>([])
const materialTotal = ref(0)
const selectedMaterialIds = ref<string[]>([])
const materialFileInput = ref<HTMLInputElement | null>(null)
const messagesEl = ref<HTMLElement | null>(null)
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
  && !uploading.value)

function welcomeMessage(): AgentMessage {
  return {
    id: 'welcome',
    role: 'assistant',
    content: welcomeText,
    timestamp: Date.now(),
  }
}

function messageAttachments(message: AgentMessage) {
  if (message.attachments?.length) return message.attachments
  return message.attachment ? [message.attachment] : []
}

function errorText(error: unknown) {
  if (error instanceof Error) return error.message
  return String(error || '请求失败')
}

function toChatMessage(message: AgentMessage): EcomChatMessage | null {
  if (message.role === 'system') {
    if (!message.content && !message.toolName && !message.toolDetail) return null
    return {
      role: message.toolName ? 'tool' : 'system',
      content: message.toolName ? '' : message.content,
      ...(message.toolName ? { toolName: message.toolName } : {}),
      ...(message.toolStatus ? { toolStatus: message.toolStatus } : {}),
      ...(message.toolDetail ? { toolDetail: message.toolDetail } : {}),
      ...(message.durationMs ? { durationMs: message.durationMs } : {}),
    }
  }
  if (!message.content && !message.images?.length) return null
  const pendingAttachments = message.attachments?.length
    ? message.attachments
    : message.attachment
      ? [message.attachment]
      : []
  return {
    role: message.role,
    content: message.content,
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

function fromChatMessage(message: EcomChatMessage): AgentMessage | null {
  if (!message || !['user', 'assistant', 'tool', 'system'].includes(message.role)) return null
  if (message.role === 'tool') {
    if (INTERNAL_AGENT_TOOLS.has(message.toolName || '')) return null
    return {
      id: nextAgentMessageId('tool'),
      role: 'system',
      content: '',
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
      timestamp: Date.now(),
    }
  }
  const restoredImages = message.presentation?.results.flatMap((result) => (
    (result.assets || []).map((asset) => ({
      id: asset.id,
      url: asset.url,
      thumbnail_url: asset.thumbnail_url,
      mime: asset.mime,
      filename: asset.id || 'image',
      description: `${result.title || result.slot_key || '图片'} · ${result.status}`,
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
    ...(message.role === 'user' && restoredAttachments.length ? {
      attachments: cloneValue(restoredAttachments),
    } : {}),
    ...(restoredImages.length ? { images: restoredImages } : {}),
    ...(message.presentation ? { presentation: message.presentation } : {}),
    usage: message.usage,
    durationMs: message.durationMs,
    timestamp: Date.now(),
  }
}

async function saveDraft() {
  const payload = messages.value
    .map(toChatMessage)
    .filter((message): message is EcomChatMessage => Boolean(message))
  if (!payload.length) return
  try {
    await saveEcommerceChatDraft(payload, {
      plan: agentPlan.value,
      session_id: agentSessionId.value,
      ...(activeProject.value ? { active_project: activeProject.value } : {}),
      ...(Object.keys(lastResultContext.value).length ? { result_context: lastResultContext.value } : {}),
      ...(agentActiveTaskId.value ? { active_assist_task_id: agentActiveTaskId.value } : {}),
    })
  } catch (error) {
    console.warn('保存 Agent 对话失败', error)
  }
}

async function scrollToBottom() {
  await nextTick()
  if (messagesEl.value) {
    messagesEl.value.scrollTop = messagesEl.value.scrollHeight
  }
}

function imageFromAsset(
  asset: { id?: string; url: string; thumbnail_url?: string; mime?: string; filename?: string },
  description: string,
): AgentImage {
  return {
    id: asset.id,
    url: asset.url,
    thumbnail_url: asset.thumbnail_url,
    mime: asset.mime,
    filename: asset.filename || asset.id || 'image',
    description,
  }
}

function cloneValue<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T
}

function updatePlanFromSuggestion(suggestion: EcomAssistSuggestion) {
  if (suggestion.title !== undefined) agentPlan.value.title = suggestion.title || ''
  if (suggestion.package_key) agentPlan.value.package_key = suggestion.package_key
  if (suggestion.product && Object.keys(suggestion.product).length) {
    agentPlan.value.product = cloneValue(suggestion.product)
    if (['en', 'zh', 'none'].includes(String(suggestion.product.copy_language || ''))) {
      agentPlan.value.copy_language = suggestion.product.copy_language as 'en' | 'zh' | 'none'
    }
    const renderMode = String((suggestion.product as Record<string, unknown>).text_render_mode || '')
    if (renderMode === 'overlay' || renderMode === 'ai') agentPlan.value.text_render_mode = renderMode
  }
  if (suggestion.style_lock && Object.keys(suggestion.style_lock).length) {
    agentPlan.value.style_lock = cloneValue(suggestion.style_lock)
  }
  if (suggestion.conversion_driver) {
    agentPlan.value.conversion_driver = suggestion.conversion_driver
  }
  if (Array.isArray(suggestion.reference_states)) {
    agentPlan.value.reference_states = cloneValue(suggestion.reference_states)
  }
  if (Array.isArray(suggestion.slots)) {
    agentPlan.value.slots = cloneValue(suggestion.slots)
  }
}

function currentPlanPayload(...referenceIds: string[]) {
  const references = [...new Set([
    ...agentPlan.value.references,
    ...referenceIds.filter(Boolean),
  ])].slice(-8)
  return {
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

function updateProjectState(project: EcomProject, generatedSlotKey = '') {
  agentPlan.value.title = project.title || agentPlan.value.title
  agentPlan.value.package_key = project.package_key || agentPlan.value.package_key
  agentPlan.value.product = cloneValue(project.product || agentPlan.value.product)
  agentPlan.value.style_lock = cloneValue(project.style_lock || agentPlan.value.style_lock)
  agentPlan.value.slots = cloneValue(project.slots || [])
  activeProject.value = {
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
    lastResultContext.value = {
      project_id: project.id,
      slot_key: target.slot_key,
      title: target.title,
      status: target.status,
      quality: target.quality || null,
    }
  }
}

async function refreshProjectState(projectId: string, slotKey = '') {
  if (!projectId) return null
  try {
    const project = await getEcommerceProject(projectId)
    updateProjectState(project, slotKey)
    return project
  } catch (error) {
    console.warn('刷新 Agent 套图项目失败', error)
    return null
  }
}

function attachResultToPresentation(messageId: string, artifact: EcomAgentGeneratedResult) {
  const target = messages.value.find((message) => message.id === messageId)
  if (!target?.presentation) return
  const presentation = cloneValue(target.presentation)
  const resultIndex = presentation.results.findIndex((item) => (
    item.kind === artifact.kind && item.slot_key === artifact.slot_key
  ))
  const existingResult = resultIndex >= 0 ? presentation.results[resultIndex] : null
  const result = {
    kind: artifact.kind,
    slot_key: artifact.slot_key,
    title: artifact.title || artifact.slot_key || '独立图片',
    template_id: artifact.template_id || '',
    template_name: artifact.template_name || '',
    variant: artifact.variant || '',
    size: artifact.size || '',
    status: artifact.status,
    prompt: artifact.prompt || existingResult?.prompt || '',
    negative_prompt: artifact.negative_prompt || existingResult?.negative_prompt || '',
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
  } else if (artifact.kind === 'slot') {
    presentation.plan.push({
      slot_key: artifact.slot_key,
      title: artifact.title || artifact.slot_key,
      template_id: artifact.template_id || '',
      template_name: artifact.template_name || '',
      variant: artifact.variant || '',
      size: artifact.size || '',
      status: artifact.status,
      prompt: artifact.prompt || '',
      negative_prompt: artifact.negative_prompt || '',
      prompt_ready: Boolean(artifact.prompt),
      assets: cloneValue(artifact.assets || []),
    })
  }
  target.presentation = presentation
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
      images.push(imageFromAsset(asset, `${artifact.kind === 'slot' ? artifact.slot_key : '独立图片'} · ${artifact.status}`))
    }
  }
  return images
}

function applyTaskUpdate(task: EcomAssistTask) {
  liveTools.value = readableTaskEvents(task)
  liveImages.value = liveImagesFromTask(task)
  streamText.value = task.stream_text || ''
  if (task.status === 'running' || task.progress?.label) {
    void scrollToBottom()
  }
}

async function waitForTask(initial: EcomAssistTask, controller: AbortController) {
  let task = initial
  try {
    task = await streamEcommerceAssistTask(initial.id, (next) => {
      task = next
      applyTaskUpdate(next)
    }, controller.signal)
  } catch (error) {
    if (controller.signal.aborted) throw new Error('已停止生成')
    for (let attempt = 0; attempt < 300; attempt += 1) {
      await new Promise((resolve) => window.setTimeout(resolve, 800))
      if (controller.signal.aborted) throw new Error('已停止生成')
      task = await getEcommerceAssistTask(initial.id)
      applyTaskUpdate(task)
      if (['succeeded', 'failed', 'cancelled'].includes(task.status)) break
    }
  }
  if (task.status === 'cancelled') throw new Error('已停止生成')
  if (task.status === 'failed') throw new Error(task.error_message || 'AI 处理失败，请稍后重试')
  if (task.status !== 'succeeded' || !task.result) throw new Error('AI 处理失败，请稍后重试')
  return task.result
}

async function pollArtifact(artifact: EcomAgentGeneratedResult) {
  let attempts = 0
  while (attempts < 100) {
    if (artifact.kind === 'standalone') {
      const job = await getImageJob(artifact.job_id)
      if (job.assets?.length) return job.assets.map((asset) => imageFromAsset(asset, `独立图片 · ${job.status}`))
      if (['failed', 'cancelled', 'timed_out'].includes(job.status)) return []
    } else {
      const project = await getEcommerceProject(artifact.project_id)
      const slot = project.slots.find((item) => item.slot_key === artifact.slot_key)
      if (slot?.assets?.length) return slot.assets.map((asset) => imageFromAsset(asset, `${slot.title} · ${slot.status}`))
      if (slot && ['failed', 'cancelled', 'timed_out'].includes(slot.status)) return []
    }
    attempts += 1
    await new Promise((resolve) => window.setTimeout(resolve, 3000))
  }
  return []
}

function pushToolMessages(trace: EcomAssistSuggestion['trace']) {
  for (const item of trace || []) {
    if (!item || INTERNAL_AGENT_TOOLS.has(item.name)) continue
    messages.value.push({
      id: nextAgentMessageId('tool'),
      role: 'system',
      content: '',
      toolName: item.name,
      toolStatus: item.status,
      toolDetail: item.detail,
      durationMs: item.duration_ms,
      timestamp: Date.now(),
    })
  }
}

async function pushGeneratedArtifacts(artifacts: EcomAgentGeneratedResult[]) {
  for (const artifact of artifacts) {
    const description = `${artifact.kind === 'slot' ? artifact.slot_key : '独立图片'} · ${artifact.status}`
    let images = (artifact.assets || []).map((asset) => imageFromAsset(asset, description))
    if (!images.length && artifact.job_id) {
      images = await pollArtifact(artifact)
    }
    if (images.length) {
      messages.value.push({
        id: nextAgentMessageId('image'),
        role: 'assistant',
        content: '',
        images,
        timestamp: Date.now(),
      })
    }
  }
}

async function applySuggestion(suggestion: EcomAssistSuggestion, messageText: string, referenceId?: string) {
  pushToolMessages(suggestion.trace)
  updatePlanFromSuggestion(suggestion)
  const reply = suggestion.reply?.trim() || ''
  const replyMessageId = nextAgentMessageId('assistant')
  if (reply || suggestion.presentation) {
    messages.value.push({
      id: replyMessageId,
      role: 'assistant',
      content: reply,
      ...(suggestion.presentation ? { presentation: cloneValue(suggestion.presentation) } : {}),
      ...(suggestion.duration_ms ? { durationMs: suggestion.duration_ms } : {}),
      ...(suggestion.usage ? { usage: suggestion.usage } : {}),
      timestamp: Date.now(),
    })
  }
  const generated = suggestion.generated_results || []
  if (generated.length) {
    for (const artifact of generated) attachResultToPresentation(replyMessageId, artifact)
    await pushGeneratedArtifacts(generated)
    const projectId = generated.find((item) => item.project_id)?.project_id || ''
    const generatedSlotKey = generated.find((item) => item.slot_key)?.slot_key || ''
    if (projectId) await refreshProjectState(projectId, generatedSlotKey)
  } else if (suggestion.generate_slot_key) {
    const project = await generateEcommerceChatSlot(
      currentPlanPayload(referenceId || ''),
      suggestion.generate_slot_key,
      activeProject.value?.id || '',
      messageText,
    )
    updateProjectState(project, suggestion.generate_slot_key)
    const slot = project.slots.find((item) => item.slot_key === suggestion.generate_slot_key)
    if (slot) {
      const artifact = artifactFromProjectSlot(project, slot)
      attachResultToPresentation(replyMessageId, artifact)
      await pushGeneratedArtifacts([artifact])
      const latest = await refreshProjectState(project.id, suggestion.generate_slot_key)
      const latestSlot = latest?.slots.find((candidate) => candidate.slot_key === suggestion.generate_slot_key)
      if (latest && latestSlot) {
        attachResultToPresentation(
          replyMessageId,
          artifactFromProjectSlot(latest, latestSlot),
        )
      }
    }
  }
}

async function generateSlotFromPlan(
  item: EcomAgentPresentation['plan'][number],
  presentationMessageId: string,
) {
  if (sending.value || uploading.value || !item.slot_key) return
  const sessionEpoch = agentSessionEpoch.value
  const index = agentPlan.value.slots.findIndex((slot) => slot.slot_key === item.slot_key)
  const messageText = `${item.status && item.status !== 'pending' ? '重做' : '生成'}第 ${index + 1} 张：${item.title}`
  messages.value.push({
    id: nextAgentMessageId('user'),
    role: 'user',
    content: messageText,
    timestamp: Date.now(),
  })
  sending.value = true
  stopRequested.value = false
  liveTools.value = []
  liveImages.value = []
  void scrollToBottom()
  try {
    const project = await generateEcommerceChatSlot(
      currentPlanPayload(),
      item.slot_key,
      activeProject.value?.id || '',
      messageText,
    )
    if (agentSessionEpoch.value !== sessionEpoch) return
    updateProjectState(project, item.slot_key)
    const slot = project.slots.find((candidate) => candidate.slot_key === item.slot_key)
    if (!slot) throw new Error('套图槽位不存在')
    const artifact = artifactFromProjectSlot(project, slot)
    attachResultToPresentation(presentationMessageId, artifact)
    await pushGeneratedArtifacts([artifact])
    const latest = await refreshProjectState(project.id, item.slot_key)
    if (agentSessionEpoch.value !== sessionEpoch) return
    const latestSlot = latest?.slots.find((candidate) => candidate.slot_key === item.slot_key)
    if (latest && latestSlot) {
      attachResultToPresentation(
        presentationMessageId,
        artifactFromProjectSlot(latest, latestSlot),
      )
    }
    await saveDraft()
  } catch (error) {
    messages.value.push({
      id: nextAgentMessageId('system'),
      role: 'system',
      content: `错误：${errorText(error)}`,
      timestamp: Date.now(),
    })
    notifyError(error)
  } finally {
    if (agentSessionEpoch.value !== sessionEpoch) return
    sending.value = false
    stopRequested.value = false
    liveTools.value = []
    liveImages.value = []
    agentActiveTaskId.value = ''
    agentActiveController.value = null
    void scrollToBottom()
  }
}

async function downloadPromptPackage(presentation: EcomAgentPresentation) {
  const productName = presentation.visual_brief.product_name || 'agent-image'
  const files: Array<{ name: string; blob: Blob }> = []
  const resultSlotKeys = new Set(presentation.results.map((item) => item.slot_key).filter(Boolean))
  const promptItems = [
    ...presentation.results,
    ...presentation.plan
      .filter((item) => item.prompt && !resultSlotKeys.has(item.slot_key))
      .map((item) => ({
        title: item.title,
        slot_key: item.slot_key,
        template_id: item.template_id,
        template_name: item.template_name,
        variant: item.variant,
        size: item.size,
        prompt: item.prompt || '',
        negative_prompt: item.negative_prompt || '',
      })),
  ]
  promptItems.forEach((item, index) => {
    if (!item.prompt) return
    const order = String(index + 1).padStart(2, '0')
    const safeTitle = (item.title || item.slot_key || 'image')
      .replace(/[\\/:*?"<>|]+/g, '-')
      .trim() || 'image'
    files.push({
      name: `prompts/${order}-${safeTitle}.md`,
      blob: new Blob([
        `# ${order} ${item.title || item.slot_key}\n\n`,
        `- 模板：${item.template_name || item.template_id || ''}\n`,
        `- 变体：${item.variant || '默认'}\n`,
        `- 尺寸：${item.size || ''}\n\n`,
        '## Final Prompt\n\n',
        item.prompt,
        '\n\n## Negative Prompt\n\n',
        item.negative_prompt || '',
        '\n',
      ], { type: 'text/markdown;charset=utf-8' }),
    })
  })
  files.push({
    name: 'manifest.json',
    blob: new Blob([JSON.stringify({
      format: 'temu-box/agent-prompt-pack/v1',
      exported_at: new Date().toISOString(),
      product: presentation.visual_brief,
      conversion_driver: presentation.conversion_driver,
      conversion_driver_reason: presentation.conversion_driver_reason,
      assumptions: presentation.assumptions,
      image_plan: presentation.plan,
      results: presentation.results.map((item) => ({
        kind: item.kind,
        slot_key: item.slot_key,
        title: item.title,
        template_id: item.template_id,
        template_name: item.template_name,
        variant: item.variant,
        size: item.size,
        status: item.status,
        final_prompt: item.prompt,
        negative_prompt: item.negative_prompt,
        assets: item.assets.map((asset) => ({ id: asset.id, url: asset.url })),
      })),
    }, null, 2)], { type: 'application/json;charset=utf-8' }),
  })
  try {
    const archive = await createImageGalleryZip(files)
    const safeName = productName.replace(/[\\/:*?"<>|]+/g, '-').trim() || 'agent-image'
    downloadBlob(archive, `${safeName}-prompt-pack.zip`)
  } catch (error) {
    notifyError(error)
  }
}

async function copyPrompt(text: string) {
  if (!text) return
  try {
    await navigator.clipboard.writeText(text)
    notifySuccess('Prompt 已复制')
  } catch (error) {
    notifyError(error)
  }
}

function presentationStatusLabel(status?: string) {
  return ({
    pending: '待生成',
    queued: '排队中',
    running: '生成中',
    completed: '已完成',
    succeeded: '已完成',
    failed: '失败',
    cancelled: '已取消',
    timed_out: '超时',
  } as Record<string, string>)[status || ''] || status || '待生成'
}

function driverLabel(driver?: string) {
  return ({
    visual: '视觉驱动',
    pain: '痛点驱动',
    emotion: '情感价值',
  } as Record<string, string>)[driver || ''] || driver || ''
}

async function sendMessage() {
  const text = input.value.trim()
  if (!text || sending.value || uploading.value) return
  const sessionEpoch = agentSessionEpoch.value
  const pendingAttachments = attachments.value
    .filter((item) => !item.uploading && item.id)
    .map((item) => ({ ...item }))
  const history = messages.value
    .filter((message) => (message.role === 'user' || message.role === 'assistant') && message.content)
    .map((message) => ({ role: message.role, content: message.content })) as EcomChatMessage[]
  messages.value.push({
    id: nextAgentMessageId('user'),
    role: 'user',
    content: text,
    ...(pendingAttachments.length ? { attachments: pendingAttachments } : {}),
    timestamp: Date.now(),
  })
  input.value = ''
  attachments.value = []
  if (pendingAttachments.length) {
    agentPlan.value.references = [...new Set([
      ...agentPlan.value.references,
      ...pendingAttachments.map((item) => item.id),
    ])].slice(-8)
  }
  sending.value = true
  stopRequested.value = false
  streamText.value = ''
  liveTools.value = []
  liveImages.value = []
  void scrollToBottom()
  await saveDraft()
  if (agentSessionEpoch.value !== sessionEpoch) return
  const controller = new AbortController()
  agentActiveController.value = controller
  try {
    const task = await createEcommerceAssistTask({
      mode: 'chat',
      session_id: agentSessionId.value,
      message: text,
      conversation: history,
      ...currentPlanPayload(...pendingAttachments.map((item) => item.id)),
      ...(activeProject.value ? { active_project: activeProject.value } : {}),
      ...(Object.keys(lastResultContext.value).length ? { result_context: lastResultContext.value } : {}),
    })
    if (agentSessionEpoch.value !== sessionEpoch) {
      void cancelEcommerceAssistTask(task.id).catch(() => undefined)
      return
    }
    agentActiveTaskId.value = task.id
    await saveDraft()
    const suggestion = await waitForTask(task, controller)
    if (agentSessionEpoch.value !== sessionEpoch) return
    agentActiveTaskId.value = ''
    await applySuggestion(suggestion, text, pendingAttachments[0]?.id || '')
    await saveDraft()
  } catch (error) {
    if (!stopRequested.value && !(error instanceof Error && error.message === '已停止生成')) {
      messages.value.push({
        id: nextAgentMessageId('system'),
        role: 'system',
        content: `错误：${errorText(error)}`,
        timestamp: Date.now(),
      })
      notifyError(error)
    }
  } finally {
    if (agentSessionEpoch.value !== sessionEpoch) return
    sending.value = false
    stopRequested.value = false
    streamText.value = ''
    liveTools.value = []
    liveImages.value = []
    agentActiveTaskId.value = ''
    agentActiveController.value = null
    await saveDraft()
    void scrollToBottom()
  }
}

function stopMessage() {
  if (!sending.value || stopRequested.value) return
  stopRequested.value = true
  agentActiveController.value?.abort()
  if (agentActiveTaskId.value) {
    void cancelEcommerceAssistTask(agentActiveTaskId.value).catch((error) => {
      console.warn('停止 Agent 任务失败', error)
    })
  }
}

function onInputKeydown(event: KeyboardEvent) {
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return
  event.preventDefault()
  void sendMessage()
}

function removeAttachment(localKey: string) {
  const index = attachments.value.findIndex((item) => item.localKey === localKey)
  if (index < 0) return
  const [removed] = attachments.value.splice(index, 1)
  if (removed?.url.startsWith('blob:')) URL.revokeObjectURL(removed.url)
}

function clearAttachments() {
  for (const item of attachments.value) {
    if (item.url.startsWith('blob:')) URL.revokeObjectURL(item.url)
  }
  attachments.value = []
}

function imagePreviewUrls(images: AgentImage[]) {
  return images.map((image) => image.url)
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

function openMaterialLibrary() {
  if (sending.value || uploading.value) return
  selectedMaterialIds.value = []
  materialDialogVisible.value = true
  void loadMaterialLibrary()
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

function selectMaterial(materialId: string) {
  const selectedIndex = selectedMaterialIds.value.indexOf(materialId)
  if (selectedIndex >= 0) {
    selectedMaterialIds.value.splice(selectedIndex, 1)
    return
  }
  if (attachments.value.length + selectedMaterialIds.value.length >= 8) {
    notifyError(new Error('最多选择 8 张参考图'))
    return
  }
  selectedMaterialIds.value.push(materialId)
}

async function useSelectedMaterial() {
  const selected = materialItems.value.filter((item) => selectedMaterialIds.value.includes(item.id))
  if (!selected.length) return
  const existing = new Set(attachments.value.map((item) => item.id))
  let added = 0
  for (const item of selected) {
    const id = `material:${item.id}`
    if (existing.has(id) || attachments.value.length >= 8) continue
    attachments.value.push({
      id,
      url: item.url,
      filename: item.filename,
      mime: item.mime,
      localKey: `material-${item.id}`,
    })
    existing.add(id)
    added += 1
  }
  materialDialogVisible.value = false
  if (!added) return
  void markImageMaterialsUsed(selected.map((item) => item.id)).catch((error) => {
    console.warn('记录素材使用失败', error)
  })
}

async function onFileChange(event: Event) {
  const target = event.target as HTMLInputElement
  const files = Array.from(target.files || [])
  target.value = ''
  if (!files.length) return
  const usable = files.filter((file) => {
    if (file.type.startsWith('image/') && file.size <= 20 * 1024 * 1024) return true
    notifyError(new Error(`${file.name || '参考图'} 仅支持 20 MB 以内的图片`))
    return false
  })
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
      const data = await uploadImageReference(file)
      const index = attachments.value.findIndex((item) => item.localKey === localKey)
      URL.revokeObjectURL(localUrl)
      if (disposed || index < 0) return
      attachments.value[index] = {
        id: data.id,
        url: data.url,
        filename: data.filename || file.name || 'reference',
        mime: file.type,
        localKey,
      }
    } catch (error) {
      URL.revokeObjectURL(localUrl)
      removeAttachment(localKey)
      notifyError(error)
    }
  }))
}

async function resumeActiveTask(taskId: string) {
  if (!taskId || sending.value) return
  const sessionEpoch = agentSessionEpoch.value
  let task: EcomAssistTask
  try {
    task = await getEcommerceAssistTask(taskId)
  } catch (error) {
    if (agentSessionEpoch.value !== sessionEpoch) return
    agentActiveTaskId.value = ''
    await saveDraft()
    console.warn('恢复 Agent 任务失败', error)
    return
  }
  if (agentSessionEpoch.value !== sessionEpoch) return
  if (!['queued', 'running', 'succeeded', 'failed', 'cancelled'].includes(task.status)) return
  agentActiveTaskId.value = taskId
  const lastUserMessage = [...messages.value].reverse().find((message) => message.role === 'user')?.content || ''
  if (task.status === 'succeeded' && task.result) {
    agentActiveTaskId.value = ''
    await applySuggestion(task.result, lastUserMessage)
    await saveDraft()
    return
  }
  if (task.status === 'failed' || task.status === 'cancelled') {
    agentActiveTaskId.value = ''
    if (task.status === 'failed') {
      messages.value.push({
        id: nextAgentMessageId('system'),
        role: 'system',
        content: `错误：${task.error_message || 'AI 处理失败，请重新发起'}`,
        timestamp: Date.now(),
      })
    }
    await saveDraft()
    return
  }
  const controller = new AbortController()
  agentActiveController.value = controller
  sending.value = true
  stopRequested.value = false
  streamText.value = task.stream_text || ''
  liveTools.value = readableTaskEvents(task)
  liveImages.value = liveImagesFromTask(task)
  void scrollToBottom()
  try {
    const suggestion = await waitForTask(task, controller)
    if (agentSessionEpoch.value !== sessionEpoch) return
    agentActiveTaskId.value = ''
    await applySuggestion(suggestion, lastUserMessage)
    await saveDraft()
  } catch (error) {
    if (!stopRequested.value && !(error instanceof Error && error.message === '已停止生成')) {
      messages.value.push({
        id: nextAgentMessageId('system'),
        role: 'system',
        content: `错误：${errorText(error)}`,
        timestamp: Date.now(),
      })
      notifyError(error)
    }
  } finally {
    if (agentSessionEpoch.value !== sessionEpoch) return
    sending.value = false
    stopRequested.value = false
    streamText.value = ''
    liveTools.value = []
    liveImages.value = []
    agentActiveTaskId.value = ''
    agentActiveController.value = null
    await saveDraft()
    void scrollToBottom()
  }
}

async function loadPage() {
  try {
    const me = await getMe()
    if (agentSessionOwnerId.value !== null && agentSessionOwnerId.value !== me.id) {
      resetAgentImageSession(me.id)
      if (!messages.value.length) messages.value = [welcomeMessage()]
    } else if (agentSessionOwnerId.value === null) {
      agentSessionOwnerId.value = me.id
    }
  } catch (error) {
    console.warn('读取 Agent 会话归属失败', error)
  }
  try {
    const catalog = await getEcommerceCatalog()
    configured.value = Boolean(catalog.assistant?.configured)
  } catch (error) {
    configured.value = false
    console.warn('加载 Agent 配置失败', error)
  }
  if (agentSessionHydrated.value) {
    void scrollToBottom()
    return
  }
  let activeTaskIdToResume = ''
  try {
    const draft = await getEcommerceChatDraft()
    const restored = (draft.messages || [])
      .map(fromChatMessage)
      .filter((message): message is AgentMessage => Boolean(message))
    if (restored.length) messages.value = restored
    const rawPlan = draft.state?.plan
    restoreAgentSessionId(draft.state?.session_id)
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
    const rawActive = draft.state?.active_project
    if (rawActive && typeof rawActive === 'object' && typeof (rawActive as AgentActiveProject).id === 'string') {
      activeProject.value = cloneValue(rawActive as AgentActiveProject)
    }
    const rawResultContext = draft.state?.result_context
    if (rawResultContext && typeof rawResultContext === 'object') {
      lastResultContext.value = cloneValue(rawResultContext as Record<string, unknown>)
    }
    if (typeof draft.state?.active_assist_task_id === 'string') {
      activeTaskIdToResume = draft.state.active_assist_task_id
    }
    agentSessionHydrated.value = true
  } catch (error) {
    console.warn('加载 Agent 对话失败', error)
  }
  if (activeTaskIdToResume) await resumeActiveTask(activeTaskIdToResume)
  void scrollToBottom()
}

onMounted(() => {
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
  clearAttachments()
})
</script>

<template>
  <div class="agent-page">
    <ImageWorkbenchModes active="agent" />
    <div v-if="!configured" class="agent-notice">管理员尚未配置电商策划模型。</div>
    <div class="agent-shell">
      <div class="agent-chat-column">
        <div ref="messagesEl" class="agent-messages">
          <template v-for="message in messages" :key="message.id">
            <div v-if="message.role === 'system' && message.toolName" class="agent-tool-card" :class="{ 'is-error': message.toolStatus === 'error' }">
              <div>
                <span class="agent-tool-dot" />
                <strong>{{ message.toolName }}</strong>
                <small v-if="message.durationMs">{{ (message.durationMs / 1000).toFixed(1) }}s</small>
              </div>
              <p v-if="message.toolDetail">{{ message.toolDetail }}</p>
            </div>
            <div v-else-if="message.role === 'system'" class="agent-error-card">{{ message.content }}</div>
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
              </div>
            </div>
            <div v-else class="agent-assistant-row">
              <div v-if="message.content" class="agent-assistant-card" v-html="renderChatMarkdown(message.content)" />
              <div v-if="message.usage || message.durationMs" class="agent-usage">
                <span v-if="message.durationMs">{{ (message.durationMs / 1000).toFixed(1) }}s</span>
                <span v-if="message.usage?.total_tokens">{{ message.usage.total_tokens.toLocaleString() }} tokens</span>
                <span v-if="(message.usage?.cost_usd || message.usage?.cost || 0) > 0">
                  ${{ (message.usage?.cost_usd || message.usage?.cost || 0).toFixed(4) }}
                </span>
              </div>
              <div v-for="(image, imageIndex) in message.images || []" :key="`${message.id}-${imageIndex}`" class="agent-result-card">
                <el-image
                  class="agent-result-image"
                  :src="image.thumbnail_url || image.url"
                  :alt="image.filename"
                  :preview-src-list="imagePreviewUrls(message.images || [])"
                  :initial-index="imageIndex"
                  fit="cover"
                  loading="lazy"
                  preview-teleported
                  hide-on-click-modal
                />
                <div class="agent-result-meta">
                  <span>{{ image.description }}</span>
                  <el-button
                    size="small"
                    link
                    type="primary"
                    :icon="Download"
                    @click="downloadAgentImage(image, imageIndex)"
                  >下载</el-button>
                </div>
              </div>
              <details v-if="message.presentation && (message.presentation.plan.length || message.presentation.results.length)" class="agent-presentation">
                <summary>
                  图片计划与 Prompt
                  <span v-if="message.presentation.results.length">· {{ message.presentation.results.length }} 张结果</span>
                </summary>
                <div class="agent-presentation-body">
                  <div class="agent-presentation-tools">
                    <el-button size="small" plain @click="downloadPromptPackage(message.presentation)">下载 Prompt 包</el-button>
                  </div>
                  <dl v-if="message.presentation.visual_brief.product_name || message.presentation.visual_brief.visual_direction" class="agent-brief-grid">
                    <div v-if="message.presentation.visual_brief.product_name">
                      <dt>商品</dt>
                      <dd>{{ message.presentation.visual_brief.product_name }}</dd>
                    </div>
                    <div v-if="message.presentation.visual_brief.visual_direction">
                      <dt>视觉方向</dt>
                      <dd>{{ message.presentation.visual_brief.visual_direction }}</dd>
                    </div>
                    <div v-if="message.presentation.visual_brief.palette.length">
                      <dt>色板</dt>
                      <dd>{{ message.presentation.visual_brief.palette.join(' · ') }}</dd>
                    </div>
                    <div v-if="message.presentation.visual_brief.lighting">
                      <dt>光线</dt>
                      <dd>{{ message.presentation.visual_brief.lighting }}</dd>
                    </div>
                    <div v-if="message.presentation.visual_brief.background">
                      <dt>背景</dt>
                      <dd>{{ message.presentation.visual_brief.background }}</dd>
                    </div>
                    <div v-if="message.presentation.conversion_driver">
                      <dt>转化驱动力</dt>
                      <dd>{{ driverLabel(message.presentation.conversion_driver) }} · {{ message.presentation.conversion_driver_reason }}</dd>
                    </div>
                  </dl>
                  <div v-if="message.presentation.plan.length" class="agent-plan-list">
                    <div v-for="(item, itemIndex) in message.presentation.plan" :key="item.slot_key || itemIndex" class="agent-plan-row">
                      <div>
                        <strong>{{ String(itemIndex + 1).padStart(2, '0') }} {{ item.title }}</strong>
                        <span>{{ item.template_name || item.template_id }}<template v-if="item.variant"> · {{ item.variant }}</template><template v-if="item.size"> · {{ item.size }}</template></span>
                      </div>
                      <small :class="`is-${item.status || 'pending'}`">{{ presentationStatusLabel(item.status) }}</small>
                      <el-button
                        size="small"
                        plain
                        :disabled="sending"
                        @click="generateSlotFromPlan(item, message.id)"
                      >{{ item.status === 'completed' ? '重做' : '生成' }}</el-button>
                    </div>
                  </div>
                  <div v-for="(result, resultIndex) in message.presentation.results" :key="`${result.kind}-${result.slot_key}-${resultIndex}`" class="agent-prompt-result">
                    <header>
                      <div>
                        <strong>{{ result.title || result.slot_key || '独立图片' }}</strong>
                        <span>{{ result.template_name || result.template_id }}<template v-if="result.variant"> · {{ result.variant }}</template><template v-if="result.size"> · {{ result.size }}</template></span>
                      </div>
                      <el-button v-if="result.prompt" size="small" link type="primary" @click="copyPrompt(result.prompt)">复制 Prompt</el-button>
                    </header>
                    <pre v-if="result.prompt">{{ result.prompt }}</pre>
                    <p v-if="result.negative_prompt"><strong>负面约束</strong>{{ result.negative_prompt }}</p>
                  </div>
                  <ul v-if="message.presentation.assumptions.length" class="agent-assumptions">
                    <li v-for="(item, index) in message.presentation.assumptions" :key="index">{{ item }}</li>
                  </ul>
                </div>
              </details>
            </div>
          </template>
          <div v-if="sending && liveTools.length" class="agent-live-tools">
            <div v-for="(tool, index) in liveTools" :key="`${tool.tool}-${index}`" class="agent-tool-card">
              <div><span class="agent-tool-dot is-running" /><strong>{{ tool.tool }}</strong></div>
              <p>{{ tool.label }}</p>
            </div>
          </div>
          <div v-if="sending && liveImages.length" class="agent-assistant-row">
            <div v-for="(image, index) in liveImages" :key="`live-${index}`" class="agent-result-card">
              <el-image
                class="agent-result-image"
                :src="image.thumbnail_url || image.url"
                :alt="image.filename"
                :preview-src-list="imagePreviewUrls(liveImages)"
                :initial-index="index"
                fit="cover"
                preview-teleported
                hide-on-click-modal
              />
              <div class="agent-result-meta">
                <span>{{ image.description }}</span>
                <el-button
                  size="small"
                  link
                  type="primary"
                  :icon="Download"
                  @click="downloadAgentImage(image, index)"
                >下载</el-button>
              </div>
            </div>
          </div>
          <div v-if="sending && streamText" class="agent-assistant-row">
            <div class="agent-assistant-card" v-html="renderChatMarkdown(streamText)" />
          </div>
          <div v-if="sending && !streamText && !liveTools.length && !liveImages.length" class="agent-thinking">
            <span class="agent-thinking-avatar">AI</span>
            <div class="agent-thinking-bubble"><i /><i /><i /><em>正在处理...</em></div>
          </div>
        </div>
        <div class="agent-composer">
          <div v-if="attachments.length" class="agent-attachments">
            <div v-for="item in attachments" :key="item.localKey || item.id" class="agent-attachment">
              <img :src="item.url" :alt="item.filename">
              <div>
                <strong>{{ item.filename }}</strong>
                <span>{{ item.uploading ? '上传中…' : '已附加' }}</span>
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
          <div class="agent-composer-row">
            <el-button circle :icon="UploadFilled" :loading="uploading" :disabled="sending" @click="fileInput?.click()" />
            <el-button :icon="Picture" :disabled="sending || uploading" @click="openMaterialLibrary">素材库</el-button>
            <el-input
              v-model="input"
              type="textarea"
              :rows="2"
              resize="none"
              :disabled="sending"
              placeholder="描述商品、用途和画面风格，或直接说：帮我生成一张白底主图"
              @keydown="onInputKeydown"
            />
            <el-button v-if="sending" type="danger" @click="stopMessage">停止</el-button>
            <el-button v-else type="primary" :disabled="!canSend" @click="sendMessage">发送</el-button>
          </div>
        </div>
      </div>
    </div>
    <input ref="fileInput" class="agent-file-input" type="file" accept="image/png,image/jpeg,image/webp,image/gif" multiple @change="onFileChange">
    <el-dialog
      v-model="materialDialogVisible"
      title="我的素材库"
      width="min(1040px, 94vw)"
      class="agent-material-dialog"
      @closed="selectedMaterialIds = []"
    >
      <div class="agent-material-toolbar">
        <el-radio-group v-model="materialSort" size="small" @change="loadMaterialLibrary">
          <el-radio-button value="recent">最近上传</el-radio-button>
          <el-radio-button value="used">最近使用</el-radio-button>
        </el-radio-group>
        <span>{{ materialTotal }} 张</span>
        <el-button :icon="UploadFilled" :loading="materialUploading" @click="materialFileInput?.click()">上传素材</el-button>
        <input ref="materialFileInput" type="file" accept="image/png,image/jpeg,image/webp" multiple hidden @change="uploadMaterialFiles(($event.target as HTMLInputElement).files)">
      </div>
      <div v-loading="materialLoading" class="agent-material-grid">
        <button
          v-for="material in materialItems"
          :key="material.id"
          type="button"
          class="agent-material-card"
          :class="{ 'is-selected': selectedMaterialIds.includes(material.id) }"
          @click="selectMaterial(material.id)"
        >
          <img :src="material.url" :alt="material.filename">
          <span>{{ selectedMaterialIds.includes(material.id) ? '已选择' : material.filename }}</span>
          <i v-if="selectedMaterialIds.includes(material.id)">✓</i>
        </button>
        <el-empty v-if="!materialLoading && !materialItems.length" description="素材库还是空的" />
      </div>
      <template #footer>
        <el-button :icon="Refresh" text @click="loadMaterialLibrary">刷新</el-button>
        <el-button @click="materialDialogVisible = false">取消</el-button>
        <el-button type="primary" :disabled="!selectedMaterialIds.length" @click="useSelectedMaterial">确认选择</el-button>
      </template>
    </el-dialog>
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
  min-height: 0;
  flex: 1;
  display: flex;
  justify-content: center;
  overflow: hidden;
}

.agent-chat-column {
  width: 100%;
  max-width: 1040px;
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: #fff;
  border: 1px solid #e6edf7;
  border-radius: 18px;
  box-shadow: 0 10px 32px rgba(15, 23, 42, .06);
}

.agent-messages {
  min-height: 0;
  flex: 1;
  display: grid;
  align-content: start;
  gap: 22px;
  overflow-y: auto;
  padding: 28px 28px 32px;
  scrollbar-width: none;
}

.agent-messages::-webkit-scrollbar {
  display: none;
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

.agent-error-card {
  justify-self: start;
  max-width: 92%;
  padding: 8px 11px;
  color: #b91c1c;
  background: #fef2f2;
  border: 1px solid #fecaca;
  border-radius: 8px;
  font-size: 11px;
}

.agent-user-row {
  display: flex;
  justify-content: flex-end;
}

.agent-user-content {
  max-width: 85%;
  display: grid;
  justify-items: end;
  gap: 8px;
}

.agent-user-image {
  max-width: 210px;
  max-height: 210px;
  object-fit: cover;
  border: 2px solid #bfdbfe;
  border-radius: 12px;
}

.agent-user-bubble {
  padding: 11px 16px;
  color: #fff;
  background: linear-gradient(135deg, var(--tb-color-primary, #2563eb), #1d4ed8);
  border-radius: 18px 18px 6px 18px;
  box-shadow: 0 4px 12px rgba(37, 99, 235, .18);
  font-size: 14px;
  line-height: 1.65;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.agent-assistant-row {
  display: grid;
  grid-template-columns: 30px minmax(0, 1fr);
  column-gap: 10px;
  row-gap: 9px;
  justify-items: start;
  align-items: start;
}

.agent-assistant-row::before {
  content: "AI";
  grid-column: 1;
  grid-row: 1;
  width: 30px;
  height: 30px;
  display: grid;
  place-items: center;
  color: var(--tb-color-primary, #2563eb);
  background: #eff6ff;
  border: 1px solid #dbeafe;
  border-radius: 10px;
  font-size: 10px;
  font-weight: 750;
  letter-spacing: .03em;
}

.agent-assistant-row > * {
  grid-column: 2;
  min-width: 0;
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

.agent-presentation {
  width: min(92%, 760px);
  overflow: hidden;
  background: #fff;
  border: 1px solid #e5e7eb;
  border-radius: 12px;
}

.agent-presentation > summary {
  padding: 10px 13px;
  color: #334155;
  cursor: pointer;
  font-size: 12px;
  font-weight: 650;
  user-select: none;
}

.agent-presentation > summary span {
  margin-left: 4px;
  color: #64748b;
  font-weight: 500;
}

.agent-presentation[open] > summary {
  border-bottom: 1px solid #eef2f7;
}

.agent-presentation-body {
  display: grid;
  gap: 13px;
  padding: 12px 13px 14px;
}

.agent-presentation-tools {
  display: flex;
  justify-content: flex-end;
}

.agent-brief-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 9px 14px;
  margin: 0;
}

.agent-brief-grid > div {
  min-width: 0;
}

.agent-brief-grid dt {
  margin-bottom: 2px;
  color: #94a3b8;
  font-size: 10px;
}

.agent-brief-grid dd {
  margin: 0;
  color: #475569;
  font-size: 12px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}

.agent-plan-list {
  display: grid;
  gap: 6px;
}

.agent-plan-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 9px;
  padding: 8px 9px;
  background: #f8fafc;
  border-radius: 8px;
}

.agent-plan-row > div {
  min-width: 0;
  display: grid;
  gap: 2px;
}

.agent-plan-row strong {
  overflow: hidden;
  color: #334155;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.agent-plan-row span,
.agent-prompt-result header span {
  color: #94a3b8;
  font-size: 10px;
}

.agent-plan-row small {
  color: #64748b;
  font-size: 10px;
}

.agent-plan-row small.is-completed,
.agent-plan-row small.is-succeeded {
  color: #15803d;
}

.agent-plan-row small.is-failed,
.agent-plan-row small.is-timed_out {
  color: #b91c1c;
}

.agent-prompt-result {
  display: grid;
  gap: 7px;
  padding-top: 10px;
  border-top: 1px solid #eef2f7;
}

.agent-prompt-result header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.agent-prompt-result header > div {
  min-width: 0;
  display: grid;
  gap: 2px;
}

.agent-prompt-result header strong {
  color: #334155;
  font-size: 12px;
}

.agent-prompt-result pre {
  max-height: 220px;
  margin: 0;
  padding: 9px 10px;
  overflow: auto;
  color: #475569;
  background: #f8fafc;
  border-radius: 8px;
  font: 10px/1.6 ui-monospace, SFMono-Regular, Menlo, monospace;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  scrollbar-width: none;
}

.agent-prompt-result pre::-webkit-scrollbar {
  display: none;
}

.agent-prompt-result p {
  margin: 0;
  color: #64748b;
  font-size: 10px;
  line-height: 1.55;
}

.agent-prompt-result p strong {
  margin-right: 7px;
  color: #475569;
}

.agent-assumptions {
  display: grid;
  gap: 3px;
  margin: 0;
  padding-left: 17px;
  color: #64748b;
  font-size: 11px;
}

.agent-result-card {
  width: min(100%, 460px);
  overflow: hidden;
  background: #fff;
  border: 1px solid #e6edf7;
  border-radius: 16px;
  box-shadow: 0 5px 18px rgba(15, 23, 42, .06);
}

.agent-result-image {
  display: block;
  width: 100%;
  max-width: 460px;
  cursor: zoom-in;
}

.agent-result-image :deep(img) {
  display: block;
  width: 100%;
  height: auto;
  max-height: 520px;
  object-fit: contain;
  background: #f8fafc;
}

.agent-result-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 7px 11px;
  color: #64748b;
  border-top: 1px solid #f1f5f9;
  font-size: 11px;
  line-height: 1.5;
}

.agent-result-meta span {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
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

.agent-thinking {
  display: grid;
  grid-template-columns: 30px auto;
  align-items: start;
  gap: 10px;
}

.agent-thinking-avatar {
  width: 30px;
  height: 30px;
  display: grid;
  place-items: center;
  color: var(--tb-color-primary, #2563eb);
  background: #eff6ff;
  border: 1px solid #dbeafe;
  border-radius: 10px;
  font-size: 10px;
  font-weight: 750;
  letter-spacing: .03em;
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

.agent-composer {
  flex: 0 0 auto;
  display: grid;
  gap: 10px;
  padding: 16px 24px 18px;
  background: linear-gradient(180deg, rgba(248, 250, 252, .3), #fff);
  border-top: 1px solid #eef2f7;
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

.agent-composer-row {
  display: flex;
  align-items: flex-end;
  gap: 8px;
}

.agent-composer-row :deep(.el-textarea) {
  flex: 1;
}

.agent-composer-row :deep(.el-textarea__inner) {
  min-height: 52px !important;
  padding: 12px 14px;
  background: #f8fafc;
  border-radius: 14px;
  box-shadow: 0 0 0 1px #e2e8f0 inset;
  font-size: 14px;
  line-height: 1.6;
  transition: background-color .18s ease, box-shadow .18s ease;
}

.agent-composer-row :deep(.el-textarea__inner:focus) {
  background: #fff;
  box-shadow: 0 0 0 2px color-mix(in srgb, var(--tb-color-primary, #2563eb) 28%, transparent) inset;
}

.agent-composer-row > .el-button {
  flex: 0 0 auto;
}

.agent-file-input {
  display: none;
}

.agent-material-toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  padding-bottom: 12px;
}

.agent-material-toolbar > span {
  margin-right: auto;
  color: #64748b;
  font-size: 12px;
}

.agent-material-grid {
  min-height: 240px;
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 10px;
  align-content: start;
}

.agent-material-card {
  position: relative;
  display: grid;
  gap: 6px;
  padding: 0 0 7px;
  overflow: hidden;
  color: #475569;
  font: inherit;
  font-size: 11px;
  text-align: left;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  cursor: pointer;
}

.agent-material-card.is-selected {
  border-color: var(--tb-color-primary, #2563eb);
  box-shadow: 0 0 0 2px rgba(37, 99, 235, .12);
}

.agent-material-card img {
  display: block;
  width: 100%;
  aspect-ratio: 1;
  object-fit: cover;
  background: #f8fafc;
}

.agent-material-card span {
  padding: 0 8px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.agent-material-card i {
  position: absolute;
  top: 7px;
  right: 7px;
  width: 20px;
  height: 20px;
  display: grid;
  place-items: center;
  color: #fff;
  font-style: normal;
  background: var(--tb-color-primary, #2563eb);
  border-radius: 50%;
}

.agent-material-grid :deep(.el-empty) {
  grid-column: 1 / -1;
}

@keyframes agent-pulse {
  50% {
    opacity: .45;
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

  .agent-brief-grid {
    grid-template-columns: 1fr;
  }

  .agent-material-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}
</style>
