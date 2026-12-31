<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { Check, Close, Collection, CopyDocument, Delete, Download, EditPen, FolderAdd, MagicStick, Picture, Refresh, Search, UploadFilled, VideoPlay, View } from '@element-plus/icons-vue'
import ImageWorkbenchModes from '../components/ImageWorkbenchModes.vue'
import { createImageGalleryZip, downloadBlob } from '../imageGalleryArchive'
import { storeImageStudioEditHandoff } from '../imageStudioHandoff'
import {
  cancelEcommerceAssistTask,
  controlEcommerceProject,
  createImageJob,
  createAdminEcommerceTemplate,
  createEcommerceProject,
  createEcommerceAssistTask,
  decideEcommerceWorkflow,
  deleteEcommerceProductArchive,
  deleteEcommerceProject,
  deleteEcommerceStylePreset,
  deleteImageBrandAsset,
  deleteImageUpload,
  saveEcommerceProjectConversation,
  getEcommerceCatalog,
  getEcommerceChatDraft,
  getEcommerceAssistTask,
  getEcommerceLibraries,
  getEcommerceProject,
  getEcommerceProjects,
  getImageJob,
  generateEcommerceChatSlot,
  getImageBrandAssets,
  getImageAvailability,
  getImageMaterials,
  getImageUsage,
  markImageMaterialsUsed,
  previewEcommerceProject,
  retryEcommerceSlot,
  saveEcommerceChatDraft,
  saveEcommerceProductArchive,
  saveEcommerceStylePreset,
  saveImageAssetsAsMaterials,
  selectEcommerceSlotAsset,
  streamEcommerceAssistTask,
  streamEcommerceSlotGeneration,
  streamImageJob,
  uploadImageReference,
  uploadImageBrandAsset,
} from '../api'
import type { EcomAgentGeneratedResult, EcomAssistSuggestion, EcomAssistTask, EcomCatalog, EcomChatMessage, EcomLibraries, EcomMissingInfo, EcomPackageSlot, EcomPlatformRule, EcomProject, EcomProjectSlot, EcomReferenceState, EcomSlotCopy, EcomStandalonePlan, EcomStructureSpec, EcomTemplate, EcomVisualPlan, EcomWorkflowMode, EcomWorkflowReview, ImageBrandAsset, ImageJob, ImageJobAsset, ImageMaterial, ImageUsage } from '../api'
import { confirmAction, notifyError, notifySuccess, notifyWarning, promptText } from '../feedback'
import { canAdminModule } from '../permissions'

const DEFAULT_STYLE = {
  visual_direction: '高级商业电商视觉系统',
  palette: ['#FFFFFF', '#2D2D2D', '#E5E7EB'],
  color_temperature: '中性棚拍色温，整套保持冷暖一致',
  lighting: '柔和商业棚拍光，保留自然阴影',
  background: '干净、有层次的商业产品场景',
  typography: '清晰现代的字体，高可读性',
  layout_system: '圆角信息面板、清晰层级和充足留白',
  icon_system: '统一细线图标和强调色，不需要图标时省略',
  product_presentation: '保持商品比例、位置、轮廓、材质和颜色稳定',
  camera: '专业商业产品摄影，主体清晰、留白充足',
  negative: '水印、假 Logo、商品变形、重复商品、乱码文字',
}
const SECTION_LABELS: Record<string, string> = { hero: '主图', detail: '详情页', marketing: '营销图' }
const CAMERA_ANGLE_OPTIONS = [
  { value: '', label: '保持当前' },
  { value: 'front', label: '正面' },
  { value: 'side', label: '侧面' },
  { value: 'top', label: '俯视' },
  { value: 'rear', label: '背面' },
  { value: 'low', label: '低角度' },
  { value: 'macro', label: '微距' },
  { value: 'scene', label: '场景' },
  { value: 'model', label: '模特' },
]
const FRAMING_OPTIONS = [
  { value: '', label: '保持当前' },
  { value: 'full', label: '全景' },
  { value: 'mid', label: '中景' },
  { value: 'close', label: '近景' },
  { value: 'macro', label: '特写' },
]
const PRESENTATION_OPTIONS = [
  { value: 'none', label: '无文字' },
  { value: 'poster', label: '海报' },
  { value: 'comparison', label: '对比' },
  { value: 'pain-points', label: '痛点' },
  { value: 'infographic', label: '信息图' },
  { value: 'callouts', label: '标注' },
  { value: 'steps', label: '步骤' },
  { value: 'social', label: '社媒' },
  { value: 'benefits', label: '利益点' },
  { value: 'badges', label: '徽标' },
  { value: 'coverage', label: '场景覆盖' },
  { value: 'dimensions', label: '尺寸' },
  { value: 'closing', label: '收尾' },
]
const IDENTITY_MODE_OPTIONS = [
  { value: 'same_product', label: '同一商品' },
  { value: 'comparison_competitor', label: '对比商品' },
  { value: 'multi_component', label: '多部件' },
]
const WORKFLOW_MODE_LABELS: Record<EcomWorkflowMode, string> = {
  batch: '整组批量',
  step: '逐张确认',
  auto: '自动迭代',
}
const CHAT_DRAFT_STORAGE_KEY = 'temu-box:ecom-chat-draft-v1'
const CHAT_HISTORY_STORAGE_LIMIT = 300
const STATUS_LABELS: Record<string, string> = {
  creating: '创建中',
  running: '生成中',
  active: '生成中',
  paused: '已暂停',
  completed: '已完成',
  partial: '部分完成',
  failed: '执行失败',
  cancelled: '已取消',
  pending: '等待生成',
  queued: '排队中',
  succeeded: '已完成',
  timed_out: '已超时',
  needs_review: '待人工核对',
  awaiting_confirmation: '待确认当前图',
  reviewing: 'AI 审片中',
}
const QUALITY_LABELS: Record<string, string> = {
  checking: '质检中',
  passed: '质检通过',
  warning: '质检提醒',
  failed: '质检未通过',
  skipped: '未完成质检',
}
const IDENTITY_LABELS: Record<string, string> = {
  passed: '商品一致',
  failed: '商品不一致',
  uncertain: '身份待复核',
  unverified: '未核验',
}

const router = useRouter()
const loading = ref(true)
const submitting = ref(false)
const previewing = ref(false)
const assistantBusy = ref<'' | 'analyze' | 'plan' | 'chat'>('')
const assistantProgress = ref('')
const assistantStreamText = ref('')
const assistantToolEvents = ref<Array<{ stage: string; label: string; tool: string }>>([])
const assistantLiveResults = ref<EcomAgentGeneratedResult[]>([])
let assistantAbortController: AbortController | null = null
let assistantTaskId = ''
let assistantStopRequested = false
const assistantSessionId = typeof crypto.randomUUID === 'function'
  ? crypto.randomUUID()
  : `ecom-${Date.now()}-${Math.random().toString(36).slice(2)}`
const workspaceMode = ref<'chat' | 'form'>('form')
const agentMessagesEl = ref<HTMLElement | null>(null)
const assistantChatInput = ref('')
const assistantChatMessages = ref<EcomChatMessage[]>(readChatDraft())
const standaloneJobs = ref<Record<string, ImageJob>>({})
const chatSlotMonitors = new Set<string>()
const standaloneJobMonitors = new Set<string>()
let chatDraftSaveTimer: number | undefined
const missingInfoDialogVisible = ref(false)
const missingInfoFields = ref<EcomMissingInfo[]>([])
const missingInfoKeys = computed(() => new Set(missingInfoFields.value.map((item) => item.field)))
const slotsManuallyEdited = ref(false)
const workflowMode = ref<EcomWorkflowMode>('batch')
const workflowNote = ref('')
const workflowActing = ref(false)
const reusingProject = ref(false)
const editingAssetId = ref('')
const referenceUploading = ref(false)
const catalog = ref<EcomCatalog | null>(null)
const availability = ref<any>(null)
const availabilityLoaded = ref(false)
const usage = ref<ImageUsage | null>(null)
const projects = ref<EcomProject[]>([])
const libraries = ref<EcomLibraries>({ styles: [], products: [] })
const brandAssets = ref<ImageBrandAsset[]>([])
const brandAssetDialogVisible = ref(false)
const brandAssetUploading = ref<'' | 'logo' | 'font' | 'icon'>('')
const brandLogoInput = ref<HTMLInputElement | null>(null)
const brandFontInput = ref<HTMLInputElement | null>(null)
const brandIconInput = ref<HTMLInputElement | null>(null)
const selectedStylePresetId = ref('')
const selectedProductArchiveId = ref('')
const libraryDialogVisible = ref(false)
const libraryDialogType = ref<'style' | 'product'>('style')
const libraryName = ref('')
const savingLibrary = ref(false)
const activeProjectId = ref('')
const activeProject = ref<EcomProject | null>(null)
const templateDialogVisible = ref(false)
const templateGroup = ref<'all' | 'hero' | 'detail' | 'marketing'>('all')
const templateKeyword = ref('')
const promptDialogVisible = ref(false)
const promptPreviewSlots = ref<Array<EcomPackageSlot & { compiled_prompt?: string }>>([])
const promptPreviewWarnings = ref<string[]>([])
const detailDialogVisible = ref(false)
const detailSlotId = ref('')
const savingDetailAsset = ref(false)
const detailPromptExpanded = ref(false)
const slotCopyDialogVisible = ref(false)
const slotCopyIndex = ref(-1)
const visualPlanDialogVisible = ref(false)
const visualPlanIndex = ref(-1)
const visualPlanHasStructure = ref(false)
const savingStructureTemplate = ref(false)
const slotCopyForm = reactive({
  headline: '',
  subtitle: '',
  sellingPointsText: '',
  usageStepsText: '',
  dimensions: '',
  labels: '',
  cta: '',
  price: '',
})
const visualPlanForm = reactive({
  scene: '',
  pose: '',
  composition: '',
  background: '',
  lighting: '',
  props: '',
  focus: '',
  copy_space: '',
  creative_direction: '',
  category_direction: '',
  creative_prompt: '',
  final_prompt: '',
  prompt_mode: 'compiled' as 'compiled' | 'direct',
  camera_angle: '',
  framing: '',
  subject_ratio_pct: undefined as number | undefined,
  whitespace_pct: undefined as number | undefined,
})
const structurePlanForm = reactive({
  name: '',
  purpose: '',
  required_elements: '',
  information_elements: '',
  quality_rubric: '',
  layout: '',
  allowed_camera_angles: [] as string[],
  default_framing: 'full',
  presentation: 'none',
  identity_mode: 'same_product',
  subject_ratio_pct: undefined as number | undefined,
  whitespace_pct: undefined as number | undefined,
})
const referenceInput = ref<HTMLInputElement | null>(null)
const references = ref<Array<{ id: string; url: string; filename: string; mime: string; readonly?: boolean }>>([])
const referenceViews = ref<string[]>([])
const referenceStates = ref<EcomReferenceState[]>([])
const submitConfirmVisible = ref(false)
const creatorPanel = ref<HTMLElement | null>(null)
const materialDialogVisible = ref(false)
const materialLoading = ref(false)
const materialItems = ref<ImageMaterial[]>([])
const selectedMaterialIds = ref(new Set<string>())
const slots = ref<EcomPackageSlot[]>([])
let pollTimer: number | undefined

const form = reactive({
  title: '',
  platform: 'Temu',
  category: '',
  copyLanguage: 'auto',
  conversionDriver: 'auto' as 'auto' | 'visual' | 'pain' | 'emotion',
  productName: '',
  description: '',
  material: '',
  sellingPointsText: '',
  brandColorsText: DEFAULT_STYLE.palette.join(', '),
  dimensions: '',
  headline: '',
  subtitle: '',
  cta: '',
  price: '',
  usageStepsText: '',
  targetAudience: '',
  usageScenario: '',
  brandRestrictions: '',
  beforeState: '',
  afterState: '',
  packageKey: 'full',
  visualDirection: DEFAULT_STYLE.visual_direction,
  paletteText: DEFAULT_STYLE.palette.join(', '),
  colorTemperature: DEFAULT_STYLE.color_temperature,
  lighting: DEFAULT_STYLE.lighting,
  background: DEFAULT_STYLE.background,
  typography: DEFAULT_STYLE.typography,
  layoutSystem: DEFAULT_STYLE.layout_system,
  iconSystem: DEFAULT_STYLE.icon_system,
  productPresentation: DEFAULT_STYLE.product_presentation,
  camera: DEFAULT_STYLE.camera,
  negative: DEFAULT_STYLE.negative,
  brandLogoId: '',
  brandFontId: '',
  brandIconIds: [] as string[],
  textRenderMode: 'ai',
  model: '',
  quality: 'auto',
  outputFormat: 'png',
})

const configured = computed(() => availability.value?.configured === true)
const usable = computed(() => configured.value && availability.value?.available !== false)
const assistantConfigured = computed(() => catalog.value?.assistant?.configured === true)
const currentPlatformRule = computed<EcomPlatformRule>(() => {
  const fallback: EcomPlatformRule = {
    hero_size: '1:1',
    detail_size: '3:4',
    safe_margin_pct: 4,
    whitespace_pct: 20,
    reserved_canvas: [1000, 1000],
    reserved_zones: [],
  }
  return catalog.value?.platform_rules?.[form.platform]
    || catalog.value?.platform_rules?.['通用电商']
    || fallback
})
const logoAssets = computed(() => brandAssets.value.filter((item) => item.kind === 'logo'))
const fontAssets = computed(() => brandAssets.value.filter((item) => item.kind === 'font'))
const iconAssets = computed(() => brandAssets.value.filter((item) => item.kind === 'icon'))
const brandAssetGroups = computed(() => [
  { kind: 'logo' as const, title: 'Logo', accept: 'image/png,image/jpeg,image/webp', assets: logoAssets.value },
  { kind: 'font' as const, title: '字体', accept: '.ttf,.otf', assets: fontAssets.value },
  { kind: 'icon' as const, title: '图标', accept: 'image/png,image/jpeg,image/webp', assets: iconAssets.value },
])
const needsReferenceConfirmation = computed(() => !references.value.length)
const conversionDriverLabel = computed(() => (
  catalog.value?.conversion_drivers.find((item) => item.key === form.conversionDriver)?.label
  || ({ auto: '自动判断', visual: '视觉驱动', pain: '痛点驱动', emotion: '情感价值' } as Record<string, string>)[form.conversionDriver]
  || form.conversionDriver
))
const policy = computed(() => availability.value?.policy || { reference_max_count: 8 })
const modelOptions = computed(() => {
  const models = availability.value?.logical_models || []
  return models.map((item: any) => {
    const learning = catalog.value?.quality_learning?.models?.[item.id]
    const suffix = learning?.learning_status === 'recommended'
      ? ' · 推荐'
      : learning?.learning_status === 'watch' ? ' · 观察' : ''
    return {
      value: item.id,
      label: (item.nickname && item.nickname !== item.id ? `${item.nickname} · ${item.id}` : item.id) + suffix,
      model: item,
    }
  })
})
const selectedModelOption = computed(() => modelOptions.value.find((item: { value: string }) => item.value === form.model) || null)
const selectedModel = computed(() => selectedModelOption.value?.model || null)
const maxCandidateCount = computed(() => Math.min(4, Number(selectedModel.value?.capabilities?.max_images_per_job || 4)))
const supportsReference = computed(() => selectedModel.value?.capabilities?.supports_reference_image !== false)
const supportedSizes = computed(() => selectedModel.value?.capabilities?.sizes?.length ? selectedModel.value.capabilities.sizes : null)
const qualityOptions = computed(() => selectedModel.value?.capabilities?.qualities?.length ? selectedModel.value.capabilities.qualities : ['auto', 'low', 'medium', 'high'])
const formatOptions = computed(() => selectedModel.value?.capabilities?.output_formats?.length ? selectedModel.value.capabilities.output_formats : ['png', 'jpeg', 'webp'])
const enabledSlots = computed(() => slots.value.filter((item) => item.enabled !== false))
const adaptiveWorkflow = computed(() => workflowMode.value !== 'batch')
const angleWarnings = computed(() => {
  if (!referenceViews.value.length) return []
  const available = new Set(referenceViews.value)
  const missing = new Set<string>()
  for (const slot of enabledSlots.value) {
    let required = ''
    if (['flat-lay', 'exploded-view', 'multi-angle-grid'].includes(slot.template_id) || ['detail-03', 'detail-04'].includes(slot.slot_key)) required = 'top'
    else if (['luxury-atmospherics', 'sports-campaign'].includes(slot.template_id) || slot.slot_key === 'detail-05') required = 'low'
    if (required && !available.has(required)) missing.add(({ top: '俯视', low: '低角度' } as Record<string, string>)[required])
  }
  return missing.size ? [`参考图未确认${[...missing].join('、')}视角，请补充对应角度参考图`] : []
})
const unsupportedSlotSizes = computed(() => supportedSizes.value ? enabledSlots.value.filter((item) => !supportedSizes.value?.includes(item.size)) : [])
const totalImages = computed(() => adaptiveWorkflow.value
  ? enabledSlots.value.length
  : enabledSlots.value.reduce((total, item) => total + Math.max(1, Number(item.candidate_count || 1)), 0))
const pointsRule = computed(() => availability.value?.points || { enabled: false, default_base_points: 0, quality_multipliers: {} })
function pointsForImages(imageCount: number, quality = form.quality) {
  if (!pointsRule.value.enabled) return 0
  const base = Number(selectedModel.value?.base_points || pointsRule.value.default_base_points || 0)
  const multiplier = Number(pointsRule.value.quality_multipliers?.[quality] ?? 100)
  return Math.ceil(base * multiplier * Math.max(1, imageCount) / 100)
}
const estimatedPoints = computed(() => pointsForImages(totalImages.value))
const insufficientPoints = computed(() => pointsRule.value.enabled && estimatedPoints.value > Number(usage.value?.points_balance || 0))
const visibleTemplates = computed(() => {
  const keyword = templateKeyword.value.trim().toLowerCase()
  return (catalog.value?.templates || []).filter((item) => {
    if (templateGroup.value !== 'all' && !item.groups.includes(templateGroup.value)) return false
    if (!keyword) return true
    return `${item.name} ${item.keywords.join(' ')} ${(item.trigger_phrases || []).join(' ')}`.toLowerCase().includes(keyword)
  })
})
const projectSections = computed(() => {
  const project = activeProject.value
  if (!project) return []
  const order = ['hero', 'detail', 'marketing']
  return order.map((section) => ({
    section,
    label: SECTION_LABELS[section] || section,
    slots: project.slots.filter((slot) => slot.section === section),
  })).filter((group) => group.slots.length)
})
const detailSlot = computed(() => activeProject.value?.slots.find((slot) => slot.id === detailSlotId.value) || null)
const detailAsset = computed(() => detailSlot.value ? selectedAsset(detailSlot.value) : null)
const detailAssetIndex = computed(() => {
  const slot = detailSlot.value
  const asset = detailAsset.value
  if (!slot || !asset) return 0
  return Math.max(0, slot.assets.findIndex((item) => item.id === asset.id))
})
const canSubmit = computed(() => Boolean(
  usable.value
  && form.productName.trim()
  && form.model
  && !needsReferenceConfirmation.value
  && enabledSlots.value.length
  && !unsupportedSlotSizes.value.length
  && !insufficientPoints.value
))
const qualityPending = computed(() => Boolean(
  activeProject.value?.slots.some((slot) => slot.quality?.status === 'checking'),
))
const projectPolling = computed(() => Boolean(
  activeProject.value
  && (['creating', 'running', 'active', 'paused'].includes(activeProject.value.status) || qualityPending.value),
))
const activeWorkflow = computed(() => activeProject.value?.workflow || null)
const activeIsAdaptive = computed(() => Boolean(activeWorkflow.value && activeWorkflow.value.mode !== 'batch'))
const activeWorkflowReview = computed<EcomWorkflowReview | null>(() => activeWorkflow.value?.review || null)
const activeWorkflowModeLabel = computed(() => activeWorkflow.value ? WORKFLOW_MODE_LABELS[activeWorkflow.value.mode] || activeWorkflow.value.mode : '')
const activeWorkflowStatusText = computed(() => {
  const project = activeProject.value
  const workflow = project?.workflow
  if (!project || !workflow) return ''
  if (workflow.mode === 'batch') {
    return `已完成 ${project.slot_completed} / ${project.slot_total} 个槽位 · ${STATUS_LABELS[project.status] || project.status}`
  }
  const index = typeof workflow.current_order_index === 'number' ? workflow.current_order_index + 1 : 0
  const state = project.status === 'needs_review'
    ? 'needs_review'
    : workflow.pause_requested ? 'paused' : workflow.state
  const stateText: Record<string, string> = {
    ready: '准备下一张',
    generating: index ? `正在生成第 ${index} 张` : '生成中',
    reviewing: index ? `正在审片第 ${index} 张` : 'AI 审片中',
    awaiting_confirmation: index ? `第 ${index} 张等待确认` : '等待确认',
    paused: '已暂停',
    failed: '执行失败',
    completed: '已完成',
    cancelled: '已取消',
    needs_review: '等待人工核对',
  }
  return `${WORKFLOW_MODE_LABELS[workflow.mode] || workflow.mode} · 已完成 ${project.slot_completed} / ${project.slot_total} 张 · ${stateText[state] || state}`
})
const workflowCanResume = computed(() => Boolean(
  activeIsAdaptive.value
  && activeWorkflow.value
  && (
    activeWorkflow.value.state === 'paused'
    || (activeWorkflow.value.pause_requested && ['generating', 'reviewing'].includes(activeWorkflow.value.state))
  ),
))
const workflowCanCancel = computed(() => Boolean(
  activeProject.value?.batch_id
  && !['completed', 'cancelled'].includes(activeProject.value.status),
))
const workflowIsLastSlot = computed(() => Boolean(
  activeProject.value
  && typeof activeWorkflow.value?.current_order_index === 'number'
  && activeWorkflow.value.current_order_index + 1 >= activeProject.value.slot_total,
))
const slotCopyTitle = computed(() => slots.value[slotCopyIndex.value]?.title || '槽位文案')
const visualPlanTitle = computed(() => slots.value[visualPlanIndex.value]?.title || '视觉方案')
const canManageImageTemplates = computed(() => canAdminModule('image'))

function splitList(value: string) {
  return value.split(/[\n,，、]+/).map((item) => item.trim()).filter(Boolean)
}

function variantsFor(templateId: string) {
  return catalog.value?.templates.find((item) => item.id === templateId)?.variants || []
}

function projectPayload() {
  return {
    title: form.title.trim(),
    platform: form.platform,
    category: form.category.trim(),
    copy_language: form.copyLanguage,
    conversion_driver: form.conversionDriver,
    product_name: form.productName.trim(),
    product: {
      name: form.productName.trim(),
      description: form.description.trim(),
      material: form.material.trim(),
      selling_points: splitList(form.sellingPointsText),
      brand_colors: splitList(form.brandColorsText),
      dimensions: form.dimensions.trim(),
      headline: form.headline.trim(),
      subtitle: form.subtitle.trim(),
      cta: form.cta.trim(),
      price: form.price.trim(),
      usage_steps: form.usageStepsText.trim(),
      target_audience: form.targetAudience.trim(),
      usage_scenario: form.usageScenario.trim(),
      brand_restrictions: form.brandRestrictions.trim(),
      before_state: form.beforeState.trim(),
      after_state: form.afterState.trim(),
    },
    style_lock: {
      visual_direction: form.visualDirection.trim(),
      palette: splitList(form.paletteText),
      color_temperature: form.colorTemperature.trim(),
      lighting: form.lighting.trim(),
      background: form.background.trim(),
      typography: form.typography.trim(),
      layout_system: form.layoutSystem.trim(),
      icon_system: form.iconSystem.trim(),
      product_presentation: form.productPresentation.trim(),
      camera: form.camera.trim(),
      negative: form.negative.trim(),
    },
    brand_assets: {
      logo_id: form.brandLogoId,
      font_id: form.brandFontId,
      icon_ids: [...form.brandIconIds],
    },
    package_key: form.packageKey,
    workflow_mode: workflowMode.value,
    slots: slots.value.map((item) => ({
      ...item,
      use_reference: references.value.length > 0,
    })),
    references: references.value.map((item) => item.id),
    reference_views: referenceViews.value,
    reference_states: referenceStates.value,
    model: form.model,
    quality: form.quality,
    output_format: form.outputFormat,
    text_render_mode: form.textRenderMode,
  }
}

function applyPackage(packageKey: string, markManual = true) {
  const packageValue = catalog.value?.packages.find((item) => item.key === packageKey)
  form.packageKey = packageKey
  slots.value = (packageValue?.slots || []).map((slot) => ({
    ...slot,
    size: slot.section === 'detail' ? currentPlatformRule.value.detail_size : currentPlatformRule.value.hero_size,
    enabled: true,
    candidate_count: Math.min(
      maxCandidateCount.value,
      Math.max(1, Number(catalog.value?.default_candidate_count || slot.candidate_count || 1)),
    ),
  }))
  if (markManual) {
    slotsManuallyEdited.value = true
    assistantChatMessages.value = []
  }
}

function addTemplate(template: EcomTemplate, section?: 'hero' | 'detail' | 'marketing') {
  slotsManuallyEdited.value = true
  const targetSection = section || template.groups[0] || 'hero'
  const suffix = Date.now().toString(36) + Math.random().toString(36).slice(2, 5)
  slots.value.push({
    slot_key: `${targetSection}-custom-${suffix}`,
    section: targetSection,
    title: template.name,
    template_id: template.id,
    template_name: template.name,
    variant: '',
    size: targetSection === 'detail' ? currentPlatformRule.value.detail_size : currentPlatformRule.value.hero_size,
    candidate_count: Math.min(
      maxCandidateCount.value,
      Math.max(1, Number(catalog.value?.default_candidate_count || 1)),
    ),
    enabled: true,
    use_reference: true,
    structure_spec: template.structure_spec && Object.keys(template.structure_spec).length
      ? { ...template.structure_spec }
      : undefined,
  })
  templateDialogVisible.value = false
}

function removeSlot(index: number) {
  slotsManuallyEdited.value = true
  slots.value.splice(index, 1)
}

function changeSlotVariant(slot: EcomPackageSlot) {
  slotsManuallyEdited.value = true
  slot.visual_plan = undefined
}

function setSlotCandidateCount(slot: EcomPackageSlot, value: number | undefined) {
  slot.candidate_count = Math.min(maxCandidateCount.value, Math.max(1, Number(value || 1)))
}

function openSlotCopyDialog(index: number) {
  const slot = slots.value[index]
  if (!slot) return
  slotCopyIndex.value = index
  const copy = slot.copy || {}
  slotCopyForm.headline = copy.headline || ''
  slotCopyForm.subtitle = copy.subtitle || ''
  slotCopyForm.sellingPointsText = (copy.selling_points || []).join('\n')
  slotCopyForm.usageStepsText = copy.usage_steps || ''
  slotCopyForm.dimensions = copy.dimensions || ''
  slotCopyForm.labels = (copy.labels || []).join(', ')
  slotCopyForm.cta = copy.cta || ''
  slotCopyForm.price = copy.price || ''
  slotCopyDialogVisible.value = true
}

function saveSlotCopy() {
  const index = slotCopyIndex.value
  const slot = slots.value[index]
  if (!slot) return
  const copy: EcomSlotCopy = {}
  if (slotCopyForm.headline.trim()) copy.headline = slotCopyForm.headline.trim()
  if (slotCopyForm.subtitle.trim()) copy.subtitle = slotCopyForm.subtitle.trim()
  const points = splitList(slotCopyForm.sellingPointsText)
  if (points.length) copy.selling_points = points
  if (slotCopyForm.usageStepsText.trim()) copy.usage_steps = slotCopyForm.usageStepsText.trim()
  if (slotCopyForm.dimensions.trim()) copy.dimensions = slotCopyForm.dimensions.trim()
  const labels = splitList(slotCopyForm.labels)
  if (labels.length) copy.labels = labels.slice(0, 3)
  if (slotCopyForm.cta.trim()) copy.cta = slotCopyForm.cta.trim()
  if (slotCopyForm.price.trim()) copy.price = slotCopyForm.price.trim()
  if (Object.keys(copy).length) {
    slots.value[index] = { ...slot, copy }
  } else {
    const nextSlot = { ...slot }
    delete nextSlot.copy
    slots.value[index] = nextSlot
  }
  slotCopyDialogVisible.value = false
}

function clearSlotCopy() {
  slotCopyForm.headline = ''
  slotCopyForm.subtitle = ''
  slotCopyForm.sellingPointsText = ''
  slotCopyForm.usageStepsText = ''
  slotCopyForm.dimensions = ''
  slotCopyForm.labels = ''
  slotCopyForm.cta = ''
  slotCopyForm.price = ''
}

function openVisualPlanDialog(index: number) {
  const slot = slots.value[index]
  if (!slot) return
  visualPlanIndex.value = index
  const plan = slot.visual_plan || {}
  visualPlanForm.scene = plan.scene || ''
  visualPlanForm.pose = plan.pose || ''
  visualPlanForm.composition = plan.composition || ''
  visualPlanForm.background = plan.background || ''
  visualPlanForm.lighting = plan.lighting || ''
  visualPlanForm.props = plan.props || ''
  visualPlanForm.focus = plan.focus || ''
  visualPlanForm.copy_space = plan.copy_space || ''
  visualPlanForm.creative_direction = plan.creative_direction || ''
  visualPlanForm.category_direction = plan.category_direction || ''
  visualPlanForm.creative_prompt = plan.creative_prompt || ''
  visualPlanForm.final_prompt = plan.final_prompt || ''
  visualPlanForm.prompt_mode = plan.prompt_mode === 'direct' ? 'direct' : 'compiled'
  visualPlanForm.camera_angle = plan.camera_angle || ''
  visualPlanForm.framing = plan.framing || ''
  visualPlanForm.subject_ratio_pct = plan.subject_ratio_pct
  visualPlanForm.whitespace_pct = plan.whitespace_pct
  const structure = slot.structure_spec
  visualPlanHasStructure.value = slot.template_id === 'ai-dynamic'
    || Boolean(structure && Object.keys(structure).length)
  structurePlanForm.name = structure?.name || ''
  structurePlanForm.purpose = structure?.purpose || ''
  structurePlanForm.required_elements = (structure?.required_elements || []).join('\n')
  structurePlanForm.information_elements = (structure?.information_elements || []).join('\n')
  structurePlanForm.quality_rubric = (structure?.quality_rubric || []).join('\n')
  structurePlanForm.layout = structure?.layout || ''
  structurePlanForm.allowed_camera_angles = [...(structure?.allowed_camera_angles || [])]
  structurePlanForm.default_framing = structure?.default_framing || 'full'
  structurePlanForm.presentation = structure?.presentation || 'none'
  structurePlanForm.identity_mode = structure?.identity_mode || 'same_product'
  structurePlanForm.subject_ratio_pct = structure?.subject_ratio_pct
  structurePlanForm.whitespace_pct = structure?.whitespace_pct
  visualPlanDialogVisible.value = true
}

function structureFromForm(existing?: EcomStructureSpec): EcomStructureSpec {
  const next: EcomStructureSpec = {
    ...(existing || {}),
    version: 1,
    name: structurePlanForm.name.trim(),
    purpose: structurePlanForm.purpose.trim(),
    required_elements: structurePlanForm.required_elements.split(/\n+/).map((item) => item.trim()).filter(Boolean),
    information_elements: structurePlanForm.information_elements.split(/\n+/).map((item) => item.trim()).filter(Boolean),
    quality_rubric: structurePlanForm.quality_rubric.split(/\n+/).map((item) => item.trim()).filter(Boolean),
    layout: structurePlanForm.layout.trim(),
    allowed_camera_angles: [...structurePlanForm.allowed_camera_angles],
    default_framing: structurePlanForm.default_framing,
    presentation: structurePlanForm.presentation,
    identity_mode: structurePlanForm.identity_mode as EcomStructureSpec['identity_mode'],
  }
  for (const key of ['subject_ratio_pct', 'whitespace_pct'] as const) {
    const value = structurePlanForm[key]
    if (typeof value === 'number' && Number.isFinite(value)) next[key] = value
    else delete next[key]
  }
  return next
}

function saveVisualPlanDialog() {
  const index = visualPlanIndex.value
  const slot = slots.value[index]
  if (!slot) return
  const originalPlan = slot.visual_plan || {}
  const original = JSON.stringify(originalPlan)
  const originalStructure = JSON.stringify(slot.structure_spec || {})
  const nextPlan: Record<string, unknown> = { ...originalPlan }
  const nextStructure = visualPlanHasStructure.value
    ? structureFromForm(slot.structure_spec)
    : undefined
  const textValues: Record<string, string> = {
    scene: visualPlanForm.scene.trim(),
    pose: visualPlanForm.pose.trim(),
    composition: visualPlanForm.composition.trim(),
    background: visualPlanForm.background.trim(),
    lighting: visualPlanForm.lighting.trim(),
    props: visualPlanForm.props.trim(),
    focus: visualPlanForm.focus.trim(),
    copy_space: visualPlanForm.copy_space.trim(),
    creative_direction: visualPlanForm.creative_direction.trim(),
    category_direction: visualPlanForm.category_direction.trim(),
    creative_prompt: visualPlanForm.creative_prompt.trim(),
    final_prompt: visualPlanForm.final_prompt.trim(),
    camera_angle: visualPlanForm.camera_angle,
    framing: visualPlanForm.framing,
  }
  const visualFieldsChanged = Object.entries(textValues).some(([key, value]) => (
    key !== 'final_prompt' && value !== String(originalPlan[key as keyof EcomVisualPlan] || '').trim()
  )) || ['subject_ratio_pct', 'whitespace_pct'].some((key) => {
    const formValue = visualPlanForm[key as 'subject_ratio_pct' | 'whitespace_pct']
    const originalValue = originalPlan[key as 'subject_ratio_pct' | 'whitespace_pct']
    return (typeof formValue === 'number' ? formValue : undefined)
      !== (typeof originalValue === 'number' ? originalValue : undefined)
  }) || Boolean(
    nextStructure && JSON.stringify(nextStructure) !== originalStructure,
  )
  for (const [key, value] of Object.entries(textValues)) {
    if (value) nextPlan[key] = value
    else delete nextPlan[key]
  }
  for (const key of ['subject_ratio_pct', 'whitespace_pct'] as const) {
    const value = visualPlanForm[key]
    if (typeof value === 'number' && Number.isFinite(value)) nextPlan[key] = value
    else delete nextPlan[key]
  }
  const originalFinalPrompt = String(originalPlan.final_prompt || '').trim()
  const finalPromptValue = visualPlanForm.final_prompt.trim()
  if (finalPromptValue) {
    if (visualPlanForm.prompt_mode === 'direct' || finalPromptValue !== originalFinalPrompt) {
      nextPlan.prompt_mode = 'direct'
    } else {
      nextPlan.prompt_mode = 'compiled'
    }
  } else {
    delete nextPlan.prompt_mode
  }
  if (visualFieldsChanged && String(nextPlan.final_prompt || '').trim() === originalFinalPrompt) {
    delete nextPlan.final_prompt
    delete nextPlan.prompt_mode
  }
  if (JSON.stringify(nextPlan) !== original || (nextStructure && JSON.stringify(nextStructure) !== originalStructure)) {
    const nextSlot = { ...slot }
    if (Object.keys(nextPlan).length) {
      nextPlan.origin = 'ai'
      nextSlot.visual_plan = nextPlan as EcomVisualPlan
    } else {
      delete nextSlot.visual_plan
    }
    if (nextStructure) nextSlot.structure_spec = nextStructure
    slots.value[index] = nextSlot
    slotsManuallyEdited.value = true
  }
  visualPlanDialogVisible.value = false
}

async function saveStructureAsTemplate() {
  const index = visualPlanIndex.value
  const slot = slots.value[index]
  if (!slot || savingStructureTemplate.value) return
  const name = await promptText('模板名称', '保存为模板', {
    initialValue: structurePlanForm.name || slot.title,
  })
  if (!name) return
  const structure = structureFromForm(slot.structure_spec)
  const suffix = Date.now().toString(36) + Math.random().toString(36).slice(2, 5)
  savingStructureTemplate.value = true
  try {
    await createAdminEcommerceTemplate({
      id: `ai-${suffix}`,
      name,
      groups: [slot.section],
      keywords: [slot.title, structure.image_type || ''].filter(Boolean),
      prompt_template: {
        type: structure.image_type || name,
        composition: structure.composition || structure.layout || name,
      },
      structure_spec: structure,
      supports_image_reference: true,
    })
    catalog.value = await getEcommerceCatalog()
    notifySuccess(`已保存模板「${name}」`)
  } catch (error) {
    notifyError(error)
  } finally {
    savingStructureTemplate.value = false
  }
}

async function onReferenceFiles(files: FileList | null) {
  if (!files?.length || referenceUploading.value) return
  referenceUploading.value = true
  try {
    for (const file of Array.from(files)) {
      const remaining = Number(policy.value.reference_max_count || 8) - references.value.length
      if (remaining <= 0) {
        notifyError(new Error(`商品参考图最多 ${policy.value.reference_max_count || 8} 张`))
        break
      }
      const uploaded = await uploadImageReference(file)
      references.value.push({ id: uploaded.id, url: uploaded.url, filename: uploaded.filename, mime: uploaded.mime })
    }
    referenceViews.value = []
    referenceStates.value = []
  } catch (error) {
    notifyError(error)
  } finally {
    referenceUploading.value = false
    if (referenceInput.value) referenceInput.value.value = ''
  }
}

async function removeReference(id: string) {
  const target = references.value.find((item) => item.id === id)
  references.value = references.value.filter((item) => item.id !== id)
  referenceViews.value = []
  referenceStates.value = []
  if (id.startsWith('material:') || target?.readonly) return
  try {
    await deleteImageUpload(id)
  } catch (error) {
    notifyError(error)
  }
}

async function onBrandAssetFiles(kind: 'logo' | 'font' | 'icon', files: FileList | null) {
  const file = files?.[0]
  if (!file || brandAssetUploading.value) return
  brandAssetUploading.value = kind
  try {
    const name = file.name.replace(/\.[^.]+$/, '')
    const asset = await uploadImageBrandAsset(kind, name, file)
    brandAssets.value = [asset, ...brandAssets.value]
    if (kind === 'logo') form.brandLogoId = asset.id
    if (kind === 'font') form.brandFontId = asset.id
    if (kind === 'icon' && !form.brandIconIds.includes(asset.id)) {
      form.brandIconIds = [...form.brandIconIds, asset.id].slice(0, 8)
    }
    notifySuccess('品牌资产已上传')
  } catch (error) {
    notifyError(error)
  } finally {
    brandAssetUploading.value = ''
    const input = kind === 'logo' ? brandLogoInput.value : kind === 'font' ? brandFontInput.value : brandIconInput.value
    if (input) input.value = ''
  }
}

function toggleBrandIcon(id: string) {
  if (form.brandIconIds.includes(id)) {
    form.brandIconIds = form.brandIconIds.filter((item) => item !== id)
  } else if (form.brandIconIds.length < 8) {
    form.brandIconIds = [...form.brandIconIds, id]
  }
}

function openBrandAssetPicker(kind: 'logo' | 'font' | 'icon') {
  const input = kind === 'logo' ? brandLogoInput.value : kind === 'font' ? brandFontInput.value : brandIconInput.value
  input?.click()
}

function brandAssetSelected(asset: ImageBrandAsset) {
  if (asset.kind === 'logo') return form.brandLogoId === asset.id
  if (asset.kind === 'font') return form.brandFontId === asset.id
  return form.brandIconIds.includes(asset.id)
}

function selectBrandAsset(asset: ImageBrandAsset) {
  if (asset.kind === 'logo') form.brandLogoId = brandAssetSelected(asset) ? '' : asset.id
  else if (asset.kind === 'font') form.brandFontId = brandAssetSelected(asset) ? '' : asset.id
  else toggleBrandIcon(asset.id)
}

async function removeBrandAsset(asset: ImageBrandAsset) {
  if (!await confirmAction(`删除品牌资产「${asset.name}」？`, '删除品牌资产')) return
  try {
    await deleteImageBrandAsset(asset.id)
    brandAssets.value = brandAssets.value.filter((item) => item.id !== asset.id)
    if (form.brandLogoId === asset.id) form.brandLogoId = ''
    if (form.brandFontId === asset.id) form.brandFontId = ''
    form.brandIconIds = form.brandIconIds.filter((item) => item !== asset.id)
  } catch (error) {
    notifyError(error)
  }
}

async function openMaterialLibrary() {
  selectedMaterialIds.value = new Set()
  materialDialogVisible.value = true
  materialLoading.value = true
  try {
    materialItems.value = (await getImageMaterials('recent')).items
  } catch (error) {
    notifyError(error)
  } finally {
    materialLoading.value = false
  }
}

function toggleMaterial(id: string) {
  const next = new Set(selectedMaterialIds.value)
  if (next.has(id)) next.delete(id)
  else {
    const remaining = Number(policy.value.reference_max_count || 8) - references.value.length
    if (next.size >= remaining) {
      notifyError(new Error(`当前还可以添加 ${remaining} 张商品参考图`))
      return
    }
    next.add(id)
  }
  selectedMaterialIds.value = next
}

async function confirmMaterials() {
  const selected = materialItems.value.filter((item) => selectedMaterialIds.value.has(item.id))
  if (!selected.length) {
    notifyError(new Error('请先选择素材'))
    return
  }
  try {
    await markImageMaterialsUsed(selected.map((item) => item.id))
    references.value.push(...selected.map((item) => ({
      id: `material:${item.id}`,
      url: item.url,
      filename: item.filename,
      mime: item.mime,
    })))
    referenceViews.value = []
    referenceStates.value = []
    materialDialogVisible.value = false
    notifySuccess(`已添加 ${selected.length} 张商品参考图`)
  } catch (error) {
    notifyError(error)
  }
}

async function loadData() {
  loading.value = true
  try {
    const [catalogData, availabilityData, usageData, projectItems, libraryData, brandAssetItems] = await Promise.all([
      getEcommerceCatalog(),
      getImageAvailability(),
      getImageUsage(),
      getEcommerceProjects(),
      getEcommerceLibraries(),
      getImageBrandAssets(),
    ])
    catalog.value = catalogData
    if (!catalogData.assistant?.configured) workspaceMode.value = 'form'
    availability.value = availabilityData
    availabilityLoaded.value = true
    usage.value = usageData
    projects.value = projectItems
    libraries.value = libraryData
    brandAssets.value = brandAssetItems
    const defaults = availabilityData.defaults || {}
    const preferred = String(defaults.default_model_id || availabilityData.default_model_id || availabilityData.model || '')
    const availableModels = modelOptions.value.map((item: { value: string }) => item.value)
    form.model = availableModels.includes(preferred) ? preferred : availableModels[0] || preferred
    form.quality = qualityOptions.value.includes(String(defaults.default_quality)) ? String(defaults.default_quality) : qualityOptions.value[0] || 'auto'
    form.outputFormat = formatOptions.value.includes(String(defaults.default_output_format)) ? String(defaults.default_output_format) : formatOptions.value[0] || 'png'
    if (!slots.value.length) {
      applyPackage(catalogData.default_package_key || 'full', false)
      slotsManuallyEdited.value = false
    }
    if (!activeProjectId.value && projectItems.length) {
      activeProjectId.value = projectItems[0].id
      activeProject.value = await getEcommerceProject(projectItems[0].id)
      assistantChatMessages.value = normalizeChatMessages(activeProject.value.params?.chat_history)
      resumeChatSlotMonitors(activeProject.value)
      resumeStandaloneJobMessages(assistantChatMessages.value)
    }
  } catch (error) {
    notifyError(error)
  } finally {
    loading.value = false
  }
}

function applyAssistantProduct(product: EcomAssistSuggestion['product'], replace = false) {
  if (replace || product.name) form.productName = product.name || ''
  if (replace || product.description) form.description = product.description || ''
  if (replace || product.material) form.material = product.material || ''
  if (replace || product.selling_points?.length) form.sellingPointsText = (product.selling_points || []).join('\n')
  if (replace || product.brand_colors?.length) form.brandColorsText = (product.brand_colors || []).join(', ')
  if (replace || product.dimensions) form.dimensions = product.dimensions || ''
  if (replace || product.headline) form.headline = product.headline || ''
  if (replace || product.subtitle) form.subtitle = product.subtitle || ''
  if (replace || product.cta) form.cta = product.cta || ''
  if (replace || product.price) form.price = product.price || ''
  if (replace || product.usage_steps) form.usageStepsText = product.usage_steps || ''
  if (replace || product.target_audience) form.targetAudience = product.target_audience || ''
  if (replace || product.usage_scenario) form.usageScenario = product.usage_scenario || ''
  if (replace || product.brand_restrictions) form.brandRestrictions = product.brand_restrictions || ''
  if (replace || product.before_state) form.beforeState = product.before_state || ''
  if (replace || product.after_state) form.afterState = product.after_state || ''
}

function applyAssistantStyle(style: EcomAssistSuggestion['style_lock'], replace = false) {
  if (replace || style.visual_direction) form.visualDirection = style.visual_direction || ''
  if (replace || style.palette?.length) form.paletteText = (style.palette || []).join(', ')
  if (replace || style.color_temperature) form.colorTemperature = style.color_temperature || ''
  if (replace || style.lighting) form.lighting = style.lighting || ''
  if (replace || style.background) form.background = style.background || ''
  if (replace || style.typography) form.typography = style.typography || ''
  if (replace || style.layout_system) form.layoutSystem = style.layout_system || ''
  if (replace || style.icon_system) form.iconSystem = style.icon_system || ''
  if (replace || style.product_presentation) form.productPresentation = style.product_presentation || ''
  if (replace || style.camera) form.camera = style.camera || ''
  if (replace || style.negative) form.negative = style.negative || ''
}

async function waitForAssistantTask(
  initial: EcomAssistTask,
  onProgress?: (
    label: string,
    streamText: string,
    events: Array<{
      stage: string
      label: string
      tool: string
      slotKey?: string
      artifact?: EcomAgentGeneratedResult
    }>,
  ) => void,
  signal?: AbortSignal,
) {
  let task = initial
  const readableEvents = (source: EcomAssistTask) => {
    const events = (source.events || [])
      .map((event) => {
      const artifact = event.stage === 'file_output'
        && event.detail?.artifact
        && typeof event.detail.artifact === 'object'
        ? event.detail.artifact as unknown as EcomAgentGeneratedResult
        : undefined
      return {
        stage: event.stage,
        label: event.label,
        tool: typeof event.detail?.tool === 'string' ? event.detail.tool : '',
        slotKey: typeof event.detail?.slot_key === 'string' ? event.detail.slot_key : undefined,
        ...(artifact ? { artifact } : {}),
      }
    })
    .filter((event) => event.stage === 'file_output' && event.artifact
      || ['template', 'tool'].includes(event.stage)
      || Boolean(event.tool && event.tool !== 'ecom_agent'))
    const latest = new Map<string, (typeof events)[number]>()
    for (const event of events) {
      const key = event.artifact
        ? `file:${event.artifact.job_id || event.artifact.slot_key || event.label}`
        : `${event.stage}:${event.tool || event.label}:${event.slotKey || ''}`
      latest.set(key, event)
    }
    return [...latest.values()]
  }
  if (task.progress?.label) {
    onProgress?.(task.progress.label, task.stream_text || '', readableEvents(task))
  }
  try {
    task = await streamEcommerceAssistTask(initial.id, (next) => {
      task = next
      if (next.progress?.label || next.stream_text) {
        onProgress?.(next.progress?.label || '', next.stream_text || '', readableEvents(next))
      }
    }, signal, {
      afterSeq: initial.event_seq || 0,
      initialTask: initial,
    })
    if (task.status === 'succeeded' && task.result) return task.result
    if (task.status === 'cancelled') throw new Error('已停止生成')
    if (task.status === 'failed') {
      throw new Error(task.error_message || 'AI 处理失败，请稍后重试')
    }
  } catch (streamError) {
    if (signal?.aborted) throw new Error('已停止生成')
    if (streamError instanceof Error && streamError.message === 'AI 处理超时，请稍后重试') {
      throw streamError
    }
    // 实时连接不可用时回退到原有轮询，兼容旧版后端和代理环境
  }
  let pollFailures = 0
  const deadline = Date.now() + 430 * 1000
  while (task.status === 'queued' || task.status === 'running') {
    if (signal?.aborted) throw new Error('已停止生成')
    if (Date.now() > deadline) {
      throw new Error('AI 处理超时，请稍后重试')
    }
    await new Promise((resolve) => window.setTimeout(resolve, pollFailures ? 1500 : 800))
    if (signal?.aborted) throw new Error('已停止生成')
    try {
      task = await getEcommerceAssistTask(task.id)
      if (task.progress?.label || task.stream_text) {
        onProgress?.(task.progress?.label || '', task.stream_text || '', readableEvents(task))
      }
      pollFailures = 0
    } catch (error) {
      pollFailures += 1
      if (pollFailures >= 3) throw error
    }
  }
  if (task.status === 'cancelled') throw new Error('已停止生成')
  if (task.status !== 'succeeded' || !task.result) {
    throw new Error(task.error_message || 'AI 处理失败，请稍后重试')
  }
  return task.result
}

function applyAssistantSlots(items: EcomPackageSlot[]) {
  slots.value = items.map((slot) => {
    const section: EcomPackageSlot['section'] = slot.section || (slot.slot_key.startsWith('detail') ? 'detail' : 'hero')
    return {
      ...slot,
      section,
      size: slot.size || (section === 'detail' ? currentPlatformRule.value.detail_size : currentPlatformRule.value.hero_size),
      enabled: slot.enabled !== false,
      candidate_count: Math.max(1, Math.min(maxCandidateCount.value, Number(slot.candidate_count || 1))),
    }
  })
  slotsManuallyEdited.value = false
}

async function runAssistant(mode: 'analyze' | 'plan') {
  if (!assistantConfigured.value || assistantBusy.value) return false
  if (mode === 'analyze' && !references.value.length) {
    notifyError(new Error('请先上传或从素材库选择商品参考图'))
    return false
  }
  if (mode === 'plan' && !form.productName.trim()) {
    notifyError(new Error('请先填写商品名称'))
    return false
  }
  assistantBusy.value = mode
  assistantProgress.value = ''
  try {
    const task = await createEcommerceAssistTask({
      ...projectPayload(),
      mode,
      brief: form.description.trim(),
    })
    const suggestion = await waitForAssistantTask(task, (label) => {
      assistantProgress.value = label
    })
    applyAssistantProduct(suggestion.product)
    applyAssistantStyle(suggestion.style_lock)
    if (form.conversionDriver === 'auto' && suggestion.conversion_driver) {
      form.conversionDriver = suggestion.conversion_driver
    }
    if (mode === 'analyze') {
      referenceViews.value = suggestion.reference_views || []
      referenceStates.value = suggestion.reference_states || []
    } else if (suggestion.reference_states?.length) {
      referenceStates.value = suggestion.reference_states
    }
    if (
      suggestion.title
      && (mode === 'plan' || !form.title.trim() || !/[\u3400-\u9fff]/.test(form.title))
    ) {
      form.title = suggestion.title
    }
    if (mode === 'plan') {
      if (suggestion.package_key) form.packageKey = suggestion.package_key
      if (suggestion.slots?.length) applyAssistantSlots(suggestion.slots)
      assistantChatMessages.value = []
    }
    missingInfoFields.value = suggestion.missing_info || []
    missingInfoDialogVisible.value = missingInfoFields.value.length > 0
    notifySuccess(mode === 'analyze' ? 'AI商品识别已完成' : 'AI套图策划已完成')
    return true
  } catch (error) {
    notifyError(error)
    return false
  } finally {
    assistantBusy.value = ''
    assistantProgress.value = ''
  }
}

async function sendAssistantChat() {
  const message = assistantChatInput.value.trim()
  if (!message || !assistantConfigured.value || assistantBusy.value) return
  const history = assistantChatMessages.value.map((item) => {
    const slot = chatMessageSlot(item)
    const standalone = chatMessageStandaloneJob(item)
    return {
      role: item.role,
      content: slot
        ? `${item.content}\n[Generated slot: ${slot.title}; slot_key=${slot.slot_key}; status=${slot.status}]`
        : standalone
          ? `${item.content}\n[Standalone job: ${standalone.id}; status=${standalone.status}]`
          : item.content,
      ...(item.toolName ? { toolName: item.toolName } : {}),
      ...(item.toolStatus ? { toolStatus: item.toolStatus } : {}),
      ...(item.toolDetail ? { toolDetail: item.toolDetail } : {}),
      ...(item.toolCallId ? { toolCallId: item.toolCallId } : {}),
      ...(item.durationMs ? { durationMs: item.durationMs } : {}),
    }
  })
  assistantChatMessages.value.push({ role: 'user', content: message })
  assistantChatInput.value = ''
  assistantBusy.value = 'chat'
  assistantProgress.value = ''
  assistantStreamText.value = ''
  assistantToolEvents.value = []
  assistantLiveResults.value = []
  const abortController = new AbortController()
  assistantAbortController = abortController
  assistantStopRequested = false
  assistantTaskId = ''
  try {
    const task = await createEcommerceAssistTask({
      ...projectPayload(),
      mode: 'chat',
      session_id: activeProject.value
        ? `${assistantSessionId}:${activeProject.value.id}`
        : assistantSessionId,
      message,
      conversation: history,
      active_project: activeProject.value
        ? {
            id: activeProject.value.id,
            slots: activeProject.value.slots.map((slot) => ({
              slot_key: slot.slot_key,
              title: slot.title,
              status: slot.status,
              has_assets: slot.assets.length > 0,
            })),
          }
        : null,
      result_context: chatResultContext(),
    })
    assistantTaskId = task.id
    const suggestion = await waitForAssistantTask(task, (label, streamText, events) => {
      if (label) assistantProgress.value = label
      if (streamText) assistantStreamText.value = streamText
      const toolEvents = events.filter((event) => !event.artifact)
      if (toolEvents.length) assistantToolEvents.value = toolEvents.slice(-5)
      const liveResults = events
        .map((event) => event.artifact)
        .filter((item): item is EcomAgentGeneratedResult => Boolean(item))
      if (liveResults.length) assistantLiveResults.value = liveResults
    }, abortController.signal)
    applyAssistantProduct(suggestion.product, true)
    applyAssistantStyle(suggestion.style_lock, true)
    if (suggestion.conversion_driver) form.conversionDriver = suggestion.conversion_driver
    if (suggestion.reference_states?.length) referenceStates.value = suggestion.reference_states
    if (suggestion.reference_views?.length) referenceViews.value = suggestion.reference_views
    if (suggestion.title) form.title = suggestion.title
    if (suggestion.package_key) form.packageKey = suggestion.package_key
    if (suggestion.slots?.length) applyAssistantSlots(suggestion.slots)
    missingInfoFields.value = suggestion.missing_info || []
    const agentResults = suggestion.generated_results || []
    const targetSlotKey = suggestion.generate_slot_key
      && slots.value.some((slot) => slot.slot_key === suggestion.generate_slot_key)
      ? suggestion.generate_slot_key
      : ''
    let generatedProject: EcomProject | null = null
    let generatedStandaloneJob: ImageJob | null = null
    let reply = suggestion.reply || '已更新套图方案。'
    let generatedSlotKey = targetSlotKey
    if (agentResults.length) {
      const slotResult = agentResults.find((item) => item.kind === 'slot' && item.project_id)
      const standaloneResult = agentResults.find((item) => item.kind === 'standalone' && item.job_id)
      if (slotResult) {
        generatedProject = await getEcommerceProject(slotResult.project_id)
        generatedSlotKey = slotResult.slot_key
        activeProjectId.value = generatedProject.id
        activeProject.value = generatedProject
        saveChatDraft([])
        projects.value = [
          generatedProject,
          ...projects.value.filter((item) => item.id !== generatedProject!.id),
        ]
      }
      if (standaloneResult) {
        generatedStandaloneJob = await getImageJob(standaloneResult.job_id)
        standaloneJobs.value = {
          ...standaloneJobs.value,
          [generatedStandaloneJob.id]: generatedStandaloneJob,
        }
        monitorStandaloneJob(generatedStandaloneJob.id)
      }
      usage.value = await getImageUsage()
    } else if (targetSlotKey) {
      const targetSlot = slots.value.find((slot) => slot.slot_key === targetSlotKey)
      const runningSlot = activeProject.value?.slots.find((slot) => (
        slot.slot_key === targetSlotKey && ['queued', 'running'].includes(slot.status)
      ))
      const generationCount = adaptiveWorkflow.value
        ? 1
        : Math.max(1, Number(targetSlot?.candidate_count || 1))
      const targetPoints = pointsForImages(generationCount)
      if (runningSlot) {
        reply = '该槽位正在生成，请等待当前任务完成。'
        notifyWarning(reply)
      } else if (
        pointsRule.value.enabled
        && targetPoints > Number(usage.value?.points_balance || 0)
      ) {
        reply = `积分不足，需要 ${targetPoints} 积分，未提交生成。`
        notifyError(new Error(reply))
      } else {
        const confirmMessage = pointsRule.value.enabled
          ? `生成「${targetSlot?.title || targetSlotKey}」，预计 ${targetPoints} 积分？`
          : `生成「${targetSlot?.title || targetSlotKey}」？`
        if (!await confirmAction(confirmMessage, '确认生成')) {
          reply = '已取消生成，方案修改已保留。'
        } else {
          generatedProject = await generateEcommerceChatSlot(
            {
              ...projectPayload(),
              chat_history: assistantChatMessages.value,
            },
            targetSlotKey,
            activeProjectId.value,
            message,
          )
          activeProjectId.value = generatedProject.id
          activeProject.value = generatedProject
          saveChatDraft([])
          projects.value = [
            generatedProject,
            ...projects.value.filter((item) => item.id !== generatedProject!.id),
          ]
          usage.value = await getImageUsage()
          reply = suggestion.reply || '已提交生成。'
        }
      }
    } else if (suggestion.standalone) {
      const plan: EcomStandalonePlan = suggestion.standalone
      const count = Math.max(1, Math.min(4, Number(plan.count || 1)))
      const targetPoints = pointsForImages(count, plan.quality || 'auto')
      if (
        pointsRule.value.enabled
        && targetPoints > Number(usage.value?.points_balance || 0)
      ) {
        reply = `积分不足，需要 ${targetPoints} 积分，未提交生成。`
        notifyError(new Error(reply))
      } else {
        const confirmMessage = pointsRule.value.enabled
          ? `生成单图 ${count} 张，预计 ${targetPoints} 积分？`
          : `生成单图 ${count} 张？`
        if (!await confirmAction(confirmMessage, '确认生成')) {
          reply = '已取消生成。'
        } else {
          generatedStandaloneJob = await createImageJob({
            prompt: plan.prompt,
            negative_prompt: plan.negative_prompt,
            model: form.model || '',
            size: plan.size || '1:1',
            quality: plan.quality || 'auto',
            output_format: plan.output_format || 'png',
            count,
            references: plan.image_key
              ? references.value.filter((item) => item.id === plan.image_key).map((item) => item.id)
              : references.value.map((item) => item.id),
          }, crypto.randomUUID())
          standaloneJobs.value = {
            ...standaloneJobs.value,
            [generatedStandaloneJob.id]: generatedStandaloneJob,
          }
          monitorStandaloneJob(generatedStandaloneJob.id)
          usage.value = await getImageUsage()
          reply = suggestion.reply || '已提交单图生成。'
        }
      }
    }
    for (const trace of (suggestion.trace || []).filter((item) => item.name !== 'submit_result')) {
      assistantChatMessages.value.push({
        role: 'tool',
        content: '',
        toolName: trace.name,
        toolStatus: trace.status,
        toolDetail: trace.detail,
        toolCallId: trace.id,
        ...(trace.duration_ms !== undefined ? { durationMs: trace.duration_ms } : {}),
      })
    }
    assistantChatMessages.value.push({
      role: 'assistant',
      content: reply,
      ...(suggestion.duration_ms !== undefined ? { durationMs: suggestion.duration_ms } : {}),
      ...(suggestion.usage ? { usage: suggestion.usage } : {}),
      ...(generatedProject && generatedSlotKey
        ? { projectId: generatedProject.id, slotKey: generatedSlotKey }
        : {}),
      ...(generatedStandaloneJob
        ? { standaloneJobId: generatedStandaloneJob.id }
        : {}),
    })
    if (generatedProject && generatedSlotKey) {
      const generatedSlot = generatedProject.slots.find((slot) => slot.slot_key === generatedSlotKey)
      if (generatedSlot) monitorChatSlotGeneration(generatedProject, generatedSlot)
    }
    if (activeProjectId.value) {
      try {
        activeProject.value = await saveEcommerceProjectConversation(
          activeProjectId.value,
          assistantChatMessages.value,
        )
        clearAccountChatDraft()
      } catch (error) {
        console.warn('保存套图对话失败', error)
      }
    }
    if (generatedProject || generatedStandaloneJob) {
      notifySuccess(agentResults.length ? '生成结果已更新' : '已提交生成')
    }
    else if (suggestion.generation_attempted) notifyWarning(reply)
    else if (!targetSlotKey && !suggestion.standalone) notifySuccess('套图方案已更新')
  } catch (error) {
    if (error instanceof Error && error.message === '已停止生成') return
    assistantChatMessages.value.push({ role: 'assistant', content: '调整失败，请重试。' })
    notifyError(error)
  } finally {
    if (assistantAbortController === abortController) {
      assistantAbortController = null
      assistantTaskId = ''
      assistantStopRequested = false
      assistantBusy.value = ''
      assistantProgress.value = ''
      assistantStreamText.value = ''
      assistantToolEvents.value = []
      assistantLiveResults.value = []
    }
  }
}

function stopAssistantChat() {
  if (assistantBusy.value !== 'chat' || assistantStopRequested) return
  assistantStopRequested = true
  const taskId = assistantTaskId
  assistantAbortController?.abort()
  if (taskId) {
    void cancelEcommerceAssistTask(taskId).catch((error) => {
      console.warn('停止套图对话任务失败', error)
    })
  }
}

function onAssistantChatKeydown(event: KeyboardEvent) {
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return
  event.preventDefault()
  void sendAssistantChat()
}

function chatUsageText(item: EcomChatMessage) {
  const parts: string[] = []
  if (item.durationMs) parts.push(`${(item.durationMs / 1000).toFixed(1)}s`)
  const tokens = Number(item.usage?.total_tokens || 0)
  if (tokens > 0) parts.push(`${tokens.toLocaleString()} tokens`)
  const cost = Number(item.usage?.cost_usd || item.usage?.cost || 0)
  if (cost > 0) parts.push(`$${cost.toFixed(4)}`)
  return parts.join(' · ')
}

function normalizeChatMessages(value: unknown): EcomChatMessage[] {
  if (!Array.isArray(value)) return []
  return value
    .filter((item) => item && typeof item === 'object')
    .map((item) => {
      const row = item as Record<string, unknown>
      const role = ['assistant', 'user', 'tool', 'system'].includes(String(row.role))
        ? row.role as EcomChatMessage['role']
        : null
      const content = typeof row.content === 'string' ? row.content.trim() : ''
      const toolName = typeof row.toolName === 'string' ? row.toolName.trim() : ''
      const toolDetail = typeof row.toolDetail === 'string' ? row.toolDetail.trim() : ''
      const durationMs = Number(row.durationMs)
      const rawUsage = row.usage && typeof row.usage === 'object'
        ? row.usage as Record<string, unknown>
        : null
      if (!role) return null
      if (['user', 'assistant'].includes(role) && !content) return null
      if (['tool', 'system'].includes(role) && !content && !toolName && !toolDetail) return null
      const message: EcomChatMessage = { role, content }
      if (typeof row.productContextId === 'string' && row.productContextId) {
        message.productContextId = row.productContextId
      }
      if (row.contextBreak === true) message.contextBreak = true
      if (toolName) message.toolName = toolName
      if (row.toolStatus === 'running' || row.toolStatus === 'done' || row.toolStatus === 'error') {
        message.toolStatus = row.toolStatus
      }
      if (toolDetail) message.toolDetail = toolDetail
      if (typeof row.toolCallId === 'string' && row.toolCallId) message.toolCallId = row.toolCallId
      if (Number.isFinite(durationMs) && durationMs > 0) message.durationMs = durationMs
      if (rawUsage) {
        const usage: NonNullable<EcomChatMessage['usage']> = {}
        for (const key of ['prompt_tokens', 'completion_tokens', 'total_tokens'] as const) {
          const value = Number(rawUsage[key])
          if (Number.isFinite(value) && value > 0) usage[key] = value
        }
        for (const key of ['cost', 'cost_usd'] as const) {
          const value = Number(rawUsage[key])
          if (Number.isFinite(value) && value > 0) usage[key] = value
        }
        if (Object.keys(usage).length) message.usage = usage
      }
      if (typeof row.projectId === 'string' && row.projectId) message.projectId = row.projectId
      if (typeof row.slotKey === 'string' && row.slotKey) message.slotKey = row.slotKey
      if (typeof row.reviewKey === 'string' && row.reviewKey) message.reviewKey = row.reviewKey
      if (typeof row.standaloneJobId === 'string' && row.standaloneJobId) message.standaloneJobId = row.standaloneJobId
      return message
    })
    .filter((item): item is EcomChatMessage => Boolean(item))
    .slice(-CHAT_HISTORY_STORAGE_LIMIT)
}

function readChatDraft() {
  try {
    return normalizeChatMessages(JSON.parse(window.localStorage.getItem(CHAT_DRAFT_STORAGE_KEY) || '[]'))
  } catch {
    return []
  }
}

function saveChatDraft(messages: EcomChatMessage[]) {
  try {
    if (messages.length) {
      window.localStorage.setItem(CHAT_DRAFT_STORAGE_KEY, JSON.stringify(messages.slice(-CHAT_HISTORY_STORAGE_LIMIT)))
    } else {
      window.localStorage.removeItem(CHAT_DRAFT_STORAGE_KEY)
    }
  } catch {
    // 本地存储不可用时仍保留当前页面会话
  }
}

async function loadAccountChatDraft() {
  try {
    const draft = await getEcommerceChatDraft()
    const messages = normalizeChatMessages(draft.messages)
    if (!activeProjectId.value && messages.length) {
      assistantChatMessages.value = messages
      saveChatDraft(messages)
      resumeStandaloneJobMessages(messages)
    } else if (!activeProjectId.value) {
      assistantChatMessages.value = []
      saveChatDraft([])
    }
  } catch (error) {
    console.warn('读取账号级套图对话草稿失败', error)
  }
}

function scheduleAccountChatDraftSave(messages: EcomChatMessage[]) {
  if (activeProjectId.value) return
  if (chatDraftSaveTimer) window.clearTimeout(chatDraftSaveTimer)
  chatDraftSaveTimer = window.setTimeout(() => {
    void saveEcommerceChatDraft(messages).catch((error) => {
      console.warn('保存账号级套图对话草稿失败', error)
    })
  }, 500)
}

function clearAccountChatDraft() {
  if (chatDraftSaveTimer) {
    window.clearTimeout(chatDraftSaveTimer)
    chatDraftSaveTimer = undefined
  }
  void saveEcommerceChatDraft([]).catch((error) => {
    console.warn('清空账号级套图对话草稿失败', error)
  })
}

function projectText(value: unknown) {
  return typeof value === 'string' ? value : ''
}

function projectListText(value: unknown) {
  if (Array.isArray(value)) return value.map((item) => String(item || '').trim()).filter(Boolean).join('\n')
  if (typeof value === 'string') return value
  return ''
}

function renderChatMarkdown(value: string) {
  const escaped = String(value || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
  const inline = (line: string) => line
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noreferrer">$1</a>')
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
  const lines = escaped.split('\n')
  const html: string[] = []
  let codeLines: string[] = []
  let inCode = false
  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index]
    if (line.trim().startsWith('```')) {
      if (inCode) {
        html.push(`<pre class="ecom-md-code"><code>${codeLines.join('\n')}</code></pre>`)
        codeLines = []
        inCode = false
      } else {
        inCode = true
      }
      continue
    }
    if (inCode) {
      codeLines.push(line)
      continue
    }
    if (
      line.includes('|')
      && index + 1 < lines.length
      && /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$/.test(lines[index + 1])
    ) {
      const cells = (row: string) => row.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((cell) => cell.trim())
      const headers = cells(line)
      const rows: string[][] = []
      index += 2
      while (index < lines.length && lines[index].includes('|') && lines[index].trim()) {
        rows.push(cells(lines[index]))
        index += 1
      }
      index -= 1
      html.push(
        `<div class="ecom-md-table"><table><thead><tr>${headers.map((cell) => `<th>${inline(cell)}</th>`).join('')}</tr></thead>`
        + `<tbody>${rows.map((row) => `<tr>${row.map((cell) => `<td>${inline(cell)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`,
      )
      continue
    }
    const heading = line.match(/^#{1,4}\s+(.+)$/)
    if (heading) {
      html.push(`<div class="ecom-md-heading">${inline(heading[1])}</div>`)
      continue
    }
    const item = line.match(/^\s*[-*]\s+(.+)$/)
    if (item) {
      html.push(`<div class="ecom-md-item"><span>•</span><span>${inline(item[1])}</span></div>`)
      continue
    }
    const numbered = line.match(/^\s*(\d+)\.\s+(.+)$/)
    if (numbered) {
      html.push(`<div class="ecom-md-item"><span>${numbered[1]}.</span><span>${inline(numbered[2])}</span></div>`)
      continue
    }
    const quote = line.match(/^&gt;\s?(.*)$/)
    if (quote) {
      html.push(`<div class="ecom-md-quote">${inline(quote[1])}</div>`)
      continue
    }
    html.push(line ? `<div>${inline(line)}</div>` : '<div class="ecom-md-gap"></div>')
  }
  if (inCode && codeLines.length) {
    html.push(`<pre class="ecom-md-code"><code>${codeLines.join('\n')}</code></pre>`)
  }
  return html.join('')
}

function chatMessageSlot(item: EcomChatMessage) {
  if (!item.projectId || !item.slotKey || activeProject.value?.id !== item.projectId) return null
  return activeProject.value.slots.find((slot) => slot.slot_key === item.slotKey) || null
}

function chatMessageStandaloneJob(item: EcomChatMessage) {
  return item.standaloneJobId ? standaloneJobs.value[item.standaloneJobId] || null : null
}

function chatMessageAssets(item: EcomChatMessage) {
  const standalone = chatMessageStandaloneJob(item)
  if (standalone) return standalone.assets.slice(0, 4)
  const slot = chatMessageSlot(item)
  if (!slot) return []
  const selected = slot.assets.find((asset) => asset.id === slot.selected_asset_id)
  return selected ? [selected] : slot.assets.slice(0, 4)
}

function chatMessageStatus(item: EcomChatMessage) {
  const standalone = chatMessageStandaloneJob(item)
  if (standalone) return STATUS_LABELS[standalone.status] || standalone.status
  const slot = chatMessageSlot(item)
  if (!slot) return '生成中'
  return STATUS_LABELS[slot.status] || slot.status
}

function chatResultContext() {
  const message = [...assistantChatMessages.value]
    .reverse()
    .find((item) => Boolean(chatMessageSlot(item) || chatMessageStandaloneJob(item)))
  const standalone = message ? chatMessageStandaloneJob(message) : null
  if (message && standalone) {
    return {
      slot_key: '',
      title: '独立单图',
      status: standalone.status,
      asset_ids: standalone.assets.slice(0, 2).map((asset) => asset.id),
      quality: null,
    }
  }
  const slot = message ? chatMessageSlot(message) : null
  if (!message || !slot) return null
  return {
    slot_key: slot.slot_key,
    title: slot.title,
    status: slot.status,
    asset_ids: slot.assets.slice(0, 2).map((asset) => asset.id),
    quality: slot.quality
      ? {
          status: slot.quality.status,
          score: slot.quality.score,
          summary: slot.quality.summary,
          issues: slot.quality.issues.slice(0, 8).map((issue) => ({
            code: issue.code,
            severity: issue.severity,
            message: issue.message,
          })),
        }
      : null,
  }
}

function chatGenerationReviewText(slot: EcomProjectSlot) {
  const quality = slot.quality
  if (!quality || quality.status === 'checking') return ''
  const issues = quality.issues
    .filter((issue) => issue.message)
    .slice(0, 3)
  if (quality.status === 'passed' && !issues.length) {
    return `自动检查通过：${quality.summary || '未发现明显问题。'}`
  }
  const summary = quality.summary || (quality.status === 'failed' ? '结果未通过检查。' : '发现需要优化的地方。')
  const details = issues.length ? `主要问题：${issues.map((issue) => issue.message).join('；')}。` : ''
  return `自动检查：${summary}${details} 可以说“按建议重做”。`
}

function appendChatGenerationReviews(project: EcomProject | null) {
  if (!project) return
  const generatedSlotKeys = new Set(
    assistantChatMessages.value
      .filter((item) => item.projectId === project.id && item.slotKey)
      .map((item) => item.slotKey)
      .filter((key): key is string => Boolean(key)),
  )
  let changed = false
  for (const slot of project.slots) {
    if (!slot.job_id || !generatedSlotKeys.has(slot.slot_key)) continue
    if (slot.status !== 'succeeded' || !slot.quality || slot.quality.status === 'checking') continue
    const reviewKey = `${project.id}:${slot.slot_key}:${slot.job_id}`
    if (assistantChatMessages.value.some((item) => item.reviewKey === reviewKey)) continue
    const content = chatGenerationReviewText(slot)
    if (!content) continue
    assistantChatMessages.value.push({ role: 'assistant', content, reviewKey })
    changed = true
  }
  if (changed && activeProjectId.value === project.id) {
    void saveEcommerceProjectConversation(project.id, assistantChatMessages.value)
      .then((saved) => {
        if (activeProjectId.value === saved.id) activeProject.value = saved
      })
      .catch((error) => console.warn('保存自动检查结果失败', error))
  }
}

function openChatMessageSlot(item: EcomChatMessage) {
  const slot = chatMessageSlot(item)
  if (!slot) return
  openSlotDetail(slot)
}

function openChatMessage(item: EcomChatMessage) {
  const standalone = chatMessageStandaloneJob(item)
  if (standalone) {
    const asset = standalone.assets[0]
    if (asset) window.open(asset.url, '_blank', 'noopener')
    return
  }
  openChatMessageSlot(item)
}

function updateProjectFromStream(project: EcomProject) {
  const index = projects.value.findIndex((item) => item.id === project.id)
  if (index >= 0) projects.value[index] = project
  if (activeProjectId.value === project.id) activeProject.value = project
}

async function refreshStreamingProject(projectId: string) {
  try {
    const project = await getEcommerceProject(projectId)
    updateProjectFromStream(project)
  } catch (error) {
    console.warn('刷新对话生成结果失败', error)
  }
}

function monitorChatSlotGeneration(project: EcomProject, slot: EcomProjectSlot) {
  if (!slot.id || !slot.job_id) return
  const key = `${project.id}:${slot.id}`
  if (chatSlotMonitors.has(key)) return
  chatSlotMonitors.add(key)
  void (async () => {
    try {
      await streamEcommerceSlotGeneration(project.id, slot.id, (event, payload) => {
        if (event === 'file_output' || event === 'tool_result' || event === 'done') {
          void refreshStreamingProject(project.id)
        }
        if (event === 'tool_call' && payload.name === 'replan_slot') {
          console.info('对话槽位已进入自动重规划', payload.iteration)
        }
      })
      await refreshStreamingProject(project.id)
    } catch (error) {
      console.warn('对话槽位实时连接中断，继续使用轮询同步', error)
    } finally {
      chatSlotMonitors.delete(key)
    }
  })()
}

function resumeChatSlotMonitors(project: EcomProject | null) {
  if (!project) return
  for (const slot of project.slots) {
    if (!slot.render_spec?.chat_agent_auto || !slot.job_id) continue
    if (slot.render_spec.chat_agent_auto_error) continue
    const active = ['queued', 'running'].includes(slot.status)
      || slot.quality?.status === 'checking'
      || (
        slot.quality
        && slot.quality.status !== 'passed'
        && Number(slot.render_spec.chat_agent_iterations || 0)
          < Number(slot.render_spec.chat_agent_max_iterations || 3)
      )
    if (active) monitorChatSlotGeneration(project, slot)
  }
}

function monitorStandaloneJob(jobId: string) {
  if (standaloneJobMonitors.has(jobId)) return
  standaloneJobMonitors.add(jobId)
  void (async () => {
    try {
      await streamImageJob(jobId, (event, payload) => {
        if (event === 'file_output' && payload.assets?.length) {
          const current = standaloneJobs.value[jobId]
          if (current) {
            standaloneJobs.value = {
              ...standaloneJobs.value,
              [jobId]: {
                ...current,
                status: payload.status || current.status,
                assets: payload.assets,
              },
            }
          }
        }
      })
    } catch (error) {
      console.warn('单图实时连接中断，读取最终结果', error)
    } finally {
      try {
        const job = await getImageJob(jobId)
        standaloneJobs.value = { ...standaloneJobs.value, [jobId]: job }
      } catch (error) {
        console.warn('读取单图结果失败', error)
      }
      standaloneJobMonitors.delete(jobId)
    }
  })()
}

function resumeStandaloneJobMessages(messages: EcomChatMessage[]) {
  const jobIds = [...new Set(messages.map((item) => item.standaloneJobId || '').filter(Boolean))]
  for (const jobId of jobIds) {
    if (!standaloneJobs.value[jobId]) {
      void getImageJob(jobId)
        .then((job) => {
          standaloneJobs.value = { ...standaloneJobs.value, [jobId]: job }
          if (['queued', 'running'].includes(job.status)) monitorStandaloneJob(jobId)
        })
        .catch((error) => console.warn('恢复单图结果失败', error))
    }
  }
}

function projectInlineList(value: unknown) {
  if (Array.isArray(value)) return value.map((item) => String(item || '').trim()).filter(Boolean).join(', ')
  if (typeof value === 'string') return value
  return ''
}

function referenceFromId(id: string) {
  return {
    id,
    url: id.startsWith('material:')
      ? `/api/image-materials/${encodeURIComponent(id.slice('material:'.length))}/file`
      : `/api/image-uploads/${encodeURIComponent(id)}`,
    filename: '历史参考图',
    mime: '',
    readonly: true,
  }
}

async function refreshLibraries() {
  try {
    libraries.value = await getEcommerceLibraries()
  } catch (error) {
    notifyError(error)
  }
}

function applyStylePreset(presetId: string) {
  const preset = libraries.value.styles.find((item) => item.id === presetId)
  if (!preset) return
  const style = preset.style_lock
  form.visualDirection = projectText(style.visual_direction) || DEFAULT_STYLE.visual_direction
  form.paletteText = projectInlineList(style.palette)
  form.colorTemperature = projectText(style.color_temperature) || DEFAULT_STYLE.color_temperature
  form.lighting = projectText(style.lighting)
  form.background = projectText(style.background)
  form.typography = projectText(style.typography)
  form.layoutSystem = projectText(style.layout_system) || DEFAULT_STYLE.layout_system
  form.iconSystem = projectText(style.icon_system) || DEFAULT_STYLE.icon_system
  form.productPresentation = projectText(style.product_presentation) || DEFAULT_STYLE.product_presentation
  form.camera = projectText(style.camera)
  form.negative = projectText(style.negative)
  notifySuccess(`已套用品牌风格「${preset.name}」`)
}

function applyProductArchive(archiveId: string) {
  const archive = libraries.value.products.find((item) => item.id === archiveId)
  if (!archive) return
  const product = archive.product || {}
  form.productName = projectText(product.name) || archive.name
  form.category = archive.category || ''
  if ((catalog.value?.platforms || []).includes(archive.platform)) form.platform = archive.platform
  form.copyLanguage = ['auto', 'en', 'zh', 'none'].includes(archive.copy_language) ? archive.copy_language : 'auto'
  const storedDriver = projectText(product.conversion_driver)
  form.conversionDriver = ['auto', 'visual', 'pain', 'emotion'].includes(storedDriver)
    ? storedDriver as typeof form.conversionDriver
    : 'auto'
  form.textRenderMode = projectText(product.text_render_mode) === 'overlay' ? 'overlay' : 'ai'
  form.description = projectText(product.description)
  form.material = projectText(product.material)
  form.sellingPointsText = projectListText(product.selling_points)
  form.brandColorsText = projectInlineList(product.brand_colors)
  form.dimensions = projectText(product.dimensions)
  form.headline = projectText(product.headline)
  form.subtitle = projectText(product.subtitle)
  form.cta = projectText(product.cta)
  form.price = projectText(product.price)
  form.usageStepsText = projectText(product.usage_steps)
  form.targetAudience = projectText(product.target_audience)
  form.usageScenario = projectText(product.usage_scenario)
  form.brandRestrictions = projectText(product.brand_restrictions)
  form.beforeState = projectText(product.before_state)
  form.afterState = projectText(product.after_state)
  references.value = archive.references.map(referenceFromId)
  referenceViews.value = []
  referenceStates.value = []
  notifySuccess(`已载入商品档案「${archive.name}」`)
}

function openLibrarySaveDialog(type: 'style' | 'product') {
  if (type === 'product' && !form.productName.trim()) {
    notifyError(new Error('请先填写商品名称'))
    return
  }
  libraryDialogType.value = type
  if (type === 'style') {
    libraryName.value = libraries.value.styles.find((item) => item.id === selectedStylePresetId.value)?.name || `${form.productName || '品牌'}风格`
  } else {
    libraryName.value = libraries.value.products.find((item) => item.id === selectedProductArchiveId.value)?.name || form.productName
  }
  libraryDialogVisible.value = true
}

async function confirmLibrarySave() {
  const name = libraryName.value.trim()
  if (!name || savingLibrary.value) {
    if (!name) notifyError(new Error('请输入档案名称'))
    return
  }
  savingLibrary.value = true
  try {
    if (libraryDialogType.value === 'style') {
      const saved = await saveEcommerceStylePreset({
        name,
        style_lock: projectPayload().style_lock,
      }, selectedStylePresetId.value)
      selectedStylePresetId.value = saved.id
      notifySuccess('品牌风格预设已保存')
    } else {
      const payload = projectPayload()
      const saved = await saveEcommerceProductArchive({
        name,
        platform: payload.platform,
        category: payload.category,
        copy_language: payload.copy_language,
        conversion_driver: payload.conversion_driver,
        text_render_mode: payload.text_render_mode,
        product: payload.product,
        references: payload.references,
      }, selectedProductArchiveId.value)
      selectedProductArchiveId.value = saved.id
      notifySuccess('商品档案已保存')
    }
    await refreshLibraries()
    libraryDialogVisible.value = false
  } catch (error) {
    notifyError(error)
  } finally {
    savingLibrary.value = false
  }
}

async function deleteSelectedStylePreset() {
  const preset = libraries.value.styles.find((item) => item.id === selectedStylePresetId.value)
  if (!preset) return
  if (!await confirmAction(`删除品牌风格预设「${preset.name}」？`, '删除品牌风格')) return
  try {
    await deleteEcommerceStylePreset(preset.id)
    selectedStylePresetId.value = ''
    await refreshLibraries()
    notifySuccess('品牌风格预设已删除')
  } catch (error) {
    notifyError(error)
  }
}

async function deleteSelectedProductArchive() {
  const archive = libraries.value.products.find((item) => item.id === selectedProductArchiveId.value)
  if (!archive) return
  if (!await confirmAction(`删除商品档案「${archive.name}」？`, '删除商品档案')) return
  try {
    await deleteEcommerceProductArchive(archive.id)
    selectedProductArchiveId.value = ''
    await refreshLibraries()
    notifySuccess('商品档案已删除')
  } catch (error) {
    notifyError(error)
  }
}

async function reuseProjectConfiguration() {
  const project = activeProject.value
  if (!project || reusingProject.value) return
  const availableTemplateIds = new Set((catalog.value?.templates || []).map((item) => item.id))
  const reusableSlots = project.slots.filter((slot) => (
    availableTemplateIds.has(slot.template_id)
    || (slot.template_id === 'ai-dynamic' && Boolean(slot.structure_spec))
  ))
  const skippedCount = project.slots.length - reusableSlots.length
  if (!reusableSlots.length) {
    notifyError(new Error('该项目使用的电商模板均已停用，无法复制配置。'))
    return
  }
  reusingProject.value = true
  try {
    const product = project.product || {}
    const style = project.style_lock || {}
    const params = project.params || {}
    form.title = project.title || ''
    workflowMode.value = project.workflow?.mode === 'auto' && !assistantConfigured.value
      ? 'batch'
      : project.workflow?.mode || 'batch'
    form.platform = (catalog.value?.platforms || []).includes(project.platform) ? project.platform : '通用电商'
    form.category = project.category || ''
    const storedCopyLanguage = projectText(params.copy_language) || projectText(product.copy_language)
    form.copyLanguage = ['auto', 'en', 'zh', 'none'].includes(storedCopyLanguage) ? storedCopyLanguage : 'auto'
    const storedDriver = projectText(params.conversion_driver) || projectText(product.conversion_driver)
    form.conversionDriver = ['auto', 'visual', 'pain', 'emotion'].includes(storedDriver)
      ? storedDriver as typeof form.conversionDriver
      : 'auto'
    referenceViews.value = Array.isArray(params.reference_views)
      ? params.reference_views.map((item) => projectText(item)).filter(Boolean)
      : []
    referenceStates.value = Array.isArray(params.reference_states)
      ? params.reference_states as EcomReferenceState[]
      : []
    const storedRenderMode = projectText(params.text_render_mode) || projectText(product.text_render_mode)
    form.textRenderMode = storedRenderMode === 'overlay' ? 'overlay' : 'ai'
    form.productName = project.product_name || projectText(product.name)
    form.description = projectText(product.description)
    form.material = projectText(product.material)
    form.sellingPointsText = projectListText(product.selling_points)
    form.brandColorsText = projectInlineList(product.brand_colors)
    form.dimensions = projectText(product.dimensions)
    form.headline = projectText(product.headline)
    form.subtitle = projectText(product.subtitle)
    form.cta = projectText(product.cta)
    form.price = projectText(product.price)
    form.usageStepsText = projectText(product.usage_steps)
    form.targetAudience = projectText(product.target_audience)
    form.usageScenario = projectText(product.usage_scenario)
    form.brandRestrictions = projectText(product.brand_restrictions)
    form.beforeState = projectText(product.before_state)
    form.afterState = projectText(product.after_state)
    form.visualDirection = projectText(style.visual_direction) || DEFAULT_STYLE.visual_direction
    form.paletteText = projectInlineList(style.palette)
    form.colorTemperature = projectText(style.color_temperature) || DEFAULT_STYLE.color_temperature
    form.lighting = projectText(style.lighting)
    form.background = projectText(style.background)
    form.typography = projectText(style.typography)
    form.layoutSystem = projectText(style.layout_system) || DEFAULT_STYLE.layout_system
    form.iconSystem = projectText(style.icon_system) || DEFAULT_STYLE.icon_system
    form.productPresentation = projectText(style.product_presentation) || DEFAULT_STYLE.product_presentation
    form.camera = projectText(style.camera)
    form.negative = projectText(style.negative)
    const packageKeys = new Set((catalog.value?.packages || []).map((item) => item.key))
    form.packageKey = packageKeys.has(project.package_key as 'hero' | 'detail' | 'full') ? project.package_key : 'custom'
    const requestedModel = projectText(params.model)
    if (requestedModel && modelOptions.value.some((item: { value: string }) => item.value === requestedModel)) {
      form.model = requestedModel
    }
    const requestedQuality = projectText(params.quality)
    if (qualityOptions.value.includes(requestedQuality)) form.quality = requestedQuality
    const requestedFormat = projectText(params.output_format)
    if (formatOptions.value.includes(requestedFormat)) form.outputFormat = requestedFormat
    slots.value = reusableSlots.map((slot) => ({
      slot_key: slot.slot_key,
      section: slot.section,
      title: slot.title,
      template_id: slot.template_id,
      template_name: slot.template_name,
      variant: slot.variant,
      size: slot.size,
      candidate_count: Math.max(1, Math.min(maxCandidateCount.value, Number(slot.candidate_count || 1))),
      enabled: true,
      use_reference: slot.use_reference !== false,
      copy: slot.copy && Object.keys(slot.copy).length ? { ...slot.copy } : undefined,
      visual_plan: slot.visual_plan ? { ...slot.visual_plan } : undefined,
      structure_spec: slot.structure_spec ? { ...slot.structure_spec } : undefined,
      template_basis: slot.template_basis ? [...slot.template_basis] : undefined,
    }))
    slotsManuallyEdited.value = true
    const referenceIds = Array.isArray(params.references)
      ? [...new Set(params.references.map((item) => String(item || '').trim()).filter(Boolean))]
      : []
    references.value = referenceIds.map(referenceFromId)
    await nextTick()
    creatorPanel.value?.scrollTo({ top: 0, behavior: 'smooth' })
    if (skippedCount) {
      notifyWarning(`已复制项目配置，并忽略 ${skippedCount} 个已停用模板槽位`)
    } else {
      notifySuccess('已复制项目配置，可修改后创建新项目')
    }
  } finally {
    reusingProject.value = false
  }
}

async function editSlotAsset(slot: EcomProjectSlot, asset: ImageJobAsset) {
  const project = activeProject.value
  if (!project || editingAssetId.value) return
  if (!slot.compiled_prompt?.trim()) {
    notifyError(new Error('当前槽位缺少可复用的提示词。'))
    return
  }
  editingAssetId.value = asset.id
  let uploadedId = ''
  try {
    const response = await fetch(asset.url, { credentials: 'include' })
    if (!response.ok) throw new Error(`读取生成结果失败（HTTP ${response.status}）`)
    const blob = await response.blob()
    const mime = asset.mime || blob.type || 'image/png'
    const extension = mime.split('/')[1]?.replace('jpeg', 'jpg') || 'png'
    const file = new File([blob], `result-${asset.id.slice(0, 8)}.${extension}`, { type: mime })
    const uploaded = await uploadImageReference(file)
    uploadedId = uploaded.id
    const params = project.params || {}
    storeImageStudioEditHandoff({
      prompt: slot.compiled_prompt,
      negative_prompt: slot.negative_prompt || '',
      model: projectText(params.model),
      size: slot.size,
      quality: projectText(params.quality) || 'auto',
      output_format: projectText(params.output_format) || 'png',
      count: 1,
      reference: {
        id: uploaded.id,
        url: uploaded.url,
        filename: uploaded.filename,
        mime: uploaded.mime,
      },
    })
    await router.push('/image')
  } catch (error) {
    if (uploadedId) {
      try {
        await deleteImageUpload(uploadedId)
      } catch (cleanupError) {
        console.warn('清理编辑输出临时上传失败', cleanupError)
      }
    }
    notifyError(error)
  } finally {
    editingAssetId.value = ''
  }
}

async function refreshProjects() {
  try {
    projects.value = await getEcommerceProjects()
  } catch (error) {
    notifyError(error)
  }
}

async function selectProject(id: string) {
  detailDialogVisible.value = false
  activeProjectId.value = id
  if (!id) {
    activeProject.value = null
    assistantChatMessages.value = readChatDraft()
    return
  }
  saveChatDraft([])
  clearAccountChatDraft()
  try {
    const project = await getEcommerceProject(id)
    activeProject.value = project
    resumeChatSlotMonitors(project)
    assistantChatMessages.value = normalizeChatMessages(project.params?.chat_history)
    resumeStandaloneJobMessages(assistantChatMessages.value)
  } catch (error) {
    notifyError(error)
  }
}

async function refreshActiveProject() {
  if (!activeProjectId.value || !activeProject.value) return
  const previousStatus = activeProject.value.status
  try {
    const next = await getEcommerceProject(activeProjectId.value)
    activeProject.value = next
    resumeChatSlotMonitors(next)
    const index = projects.value.findIndex((item) => item.id === next.id)
    if (index >= 0) projects.value[index] = next
    if (previousStatus !== next.status && ['completed', 'partial', 'failed', 'cancelled'].includes(next.status)) {
      usage.value = await getImageUsage()
      await refreshProjects()
    }
  } catch (error) {
    notifyError(error)
  }
}

function submitProject() {
  if (!canSubmit.value || submitting.value) return
  submitConfirmVisible.value = true
}

async function confirmSubmitProject() {
  if (!canSubmit.value || submitting.value) return
  submitConfirmVisible.value = false
  submitting.value = true
  try {
    const hasPlannedSlots = slots.value.some((slot) => slot.visual_plan?.origin === 'ai')
    const needsActualPlanning = assistantConfigured.value
      && !slotsManuallyEdited.value
      && (!slots.value.length || !hasPlannedSlots)
    if (needsActualPlanning) {
      const planned = await runAssistant('plan')
      if (!planned) return
    }
    const project = await createEcommerceProject(
      {
        ...projectPayload(),
        chat_history: assistantChatMessages.value,
      },
      crypto.randomUUID(),
    )
    activeProjectId.value = project.id
    activeProject.value = project
    saveChatDraft([])
    clearAccountChatDraft()
    projects.value = [project, ...projects.value.filter((item) => item.id !== project.id)]
    usage.value = await getImageUsage()
    const mode = project.workflow?.mode || 'batch'
    notifySuccess(mode === 'batch'
      ? `电商套图已开始生成，共 ${project.slot_total} 个槽位`
      : `${WORKFLOW_MODE_LABELS[mode]}已开始，共 ${project.slot_total} 张`)
  } catch (error) {
    notifyError(error)
  } finally {
    submitting.value = false
  }
}

async function previewPrompts() {
  if (previewing.value) return
  if (needsReferenceConfirmation.value) {
    notifyError(new Error('请先上传商品参考图，或勾选纯文字概念生成'))
    return
  }
  previewing.value = true
  try {
    const plan = await previewEcommerceProject(projectPayload())
    promptPreviewSlots.value = plan.slots as unknown as Array<EcomPackageSlot & { compiled_prompt?: string }>
    promptPreviewWarnings.value = plan.shot_sequence?.warnings || []
    promptDialogVisible.value = true
  } catch (error) {
    notifyError(error)
  } finally {
    previewing.value = false
  }
}

async function controlProject(action: 'pause' | 'resume' | 'cancel') {
  if (!activeProject.value) return
  if (action === 'cancel' && !await confirmAction('取消电商套图项目的剩余生成？已完成图片会保留。', '取消剩余任务')) return
  try {
    activeProject.value = await controlEcommerceProject(activeProject.value.id, action)
    notifySuccess(action === 'pause' ? '已暂停后续槽位' : action === 'resume' ? '已恢复生成' : '已取消剩余槽位')
  } catch (error) {
    notifyError(error)
  }
}

async function decideProjectWorkflow(action: 'continue' | 'retry' | 'replan', useSuggestion = true) {
  if (!activeProject.value || workflowActing.value) return
  workflowActing.value = true
  try {
    activeProject.value = await decideEcommerceWorkflow(activeProject.value.id, {
      action,
      note: workflowNote.value.trim(),
      use_suggestion: useSuggestion,
    })
    workflowNote.value = ''
    const index = projects.value.findIndex((item) => item.id === activeProject.value?.id)
    if (index >= 0 && activeProject.value) projects.value[index] = activeProject.value
    notifySuccess(
      action === 'replan'
        ? 'AI 正在重新规划并生成当前图片'
        : action === 'retry'
          ? '正在重新生成当前图片'
          : '已确认当前图片并继续',
    )
  } catch (error) {
    notifyError(error)
  } finally {
    workflowActing.value = false
  }
}

function selectedAsset(slot: EcomProjectSlot): ImageJobAsset | null {
  return slot.assets.find((item) => item.id === slot.selected_asset_id) || slot.assets[0] || null
}

function openSlotDetail(slot: EcomProjectSlot) {
  if (!selectedAsset(slot)) return
  detailSlotId.value = slot.id
  detailPromptExpanded.value = false
  detailDialogVisible.value = true
}

async function chooseCandidate(slot: EcomProjectSlot, asset: ImageJobAsset) {
  if (!activeProject.value || slot.selected_asset_id === asset.id) return
  try {
    activeProject.value = await selectEcommerceSlotAsset(activeProject.value.id, slot.id, asset.id)
    notifySuccess('已设为该槽位采用图片')
  } catch (error) {
    notifyError(error)
  }
}

async function saveDetailAssetToMaterials() {
  const asset = detailAsset.value
  if (!asset || savingDetailAsset.value) return
  savingDetailAsset.value = true
  try {
    const result = await saveImageAssetsAsMaterials([asset.id])
    notifySuccess(result.saved ? '已保存到素材库' : '该图片已在素材库中')
  } catch (error) {
    notifyError(error)
  } finally {
    savingDetailAsset.value = false
  }
}

async function reuseFromDetail() {
  await reuseProjectConfiguration()
  detailDialogVisible.value = false
}

async function retryFromDetail() {
  const slot = detailSlot.value
  if (!slot) return
  detailDialogVisible.value = false
  await retrySlot(slot)
}

async function retrySlot(slot: EcomProjectSlot) {
  if (!activeProject.value) return
  if (!await confirmAction(`重新生成「${slot.title}」的大约 ${slot.candidate_count} 张候选图？`, '重新生成槽位')) return
  try {
    activeProject.value = await retryEcommerceSlot(activeProject.value.id, slot.id)
    usage.value = await getImageUsage()
    notifySuccess('槽位已重新提交')
  } catch (error) {
    notifyError(error)
  }
}

async function removeProject() {
  if (!activeProject.value) return
  const project = activeProject.value
  if (!await confirmAction(`删除电商套图项目「${project.title}」？已生成图片会继续保留在生图图库中。`, '删除套图项目')) return
  try {
    await deleteEcommerceProject(project.id)
    projects.value = projects.value.filter((item) => item.id !== project.id)
    activeProjectId.value = ''
    activeProject.value = null
    detailDialogVisible.value = false
    notifySuccess('套图项目已删除')
  } catch (error) {
    notifyError(error)
  }
}

async function downloadAsset(asset: ImageJobAsset) {
  try {
    const response = await fetch(asset.url, { credentials: 'same-origin' })
    if (!response.ok) throw new Error(`图片下载失败（HTTP ${response.status}）`)
    const extension = asset.mime.split('/')[1]?.replace('jpeg', 'jpg') || 'png'
    downloadBlob(await response.blob(), `ecom-${asset.id.slice(0, 8)}.${extension}`)
  } catch (error) {
    notifyError(error)
  }
}

async function exportProject(onlySelected: boolean) {
  if (!activeProject.value) return
  const project = activeProject.value
  const files: Array<{ name: string; blob: Blob }> = []
  const manifestSlots = []
  try {
    for (const section of projectSections.value) {
      for (const slot of section.slots) {
        const asset = selectedAsset(slot)
        if (!asset) continue
        const response = await fetch(asset.url, { credentials: 'same-origin' })
        if (!response.ok) throw new Error(`读取图片失败（HTTP ${response.status}）`)
        const blob = await response.blob()
        const extension = asset.mime.split('/')[1]?.replace('jpeg', 'jpg') || 'png'
        const order = String(slot.order_index + 1).padStart(2, '0')
        const fileName = `${section.label}/${order}-${slot.title}.${extension}`
        files.push({ name: fileName, blob })
        manifestSlots.push({
          slotKey: slot.slot_key,
          section: slot.section,
          title: slot.title,
          templateId: slot.template_id,
          selectedAssetId: asset.id,
          file: fileName,
          prompt: slot.compiled_prompt,
        })
      }
    }
    if (!files.length) {
      notifyError(new Error('当前项目还没有可导出的图片'))
      return
    }
    files.push({
      name: 'manifest.json',
      blob: new Blob([JSON.stringify({
        format: 'temu-box/ecommerce-image-pack/v1',
        exportedAt: new Date().toISOString(),
        project: project.id,
        title: project.title,
        platform: project.platform,
        styleLock: project.style_lock,
        slots: manifestSlots,
      }, null, 2)], { type: 'application/json' }),
    })
    const archive = await createImageGalleryZip(files)
    const safeTitle = (project.title || '电商套图').replace(/[\\/:*?"<>|]+/g, '-').trim() || '电商套图'
    downloadBlob(archive, `${safeTitle}.zip`)
    notifySuccess(onlySelected ? '已导出各槽位采用图片' : '已导出整套电商图片')
  } catch (error) {
    notifyError(error)
  }
}

async function exportPromptPackage() {
  const project = activeProject.value
  if (!project?.slots?.length) {
    notifyError(new Error('当前项目还没有可导出的 Prompt'))
    return
  }
  try {
    const slots = [...project.slots].sort((left, right) => left.order_index - right.order_index)
    const manifestSlots = []
    const files: Array<{ name: string; blob: Blob }> = []
    for (const slot of slots) {
      const order = String(slot.order_index + 1).padStart(2, '0')
      const safeName = (slot.title || slot.slot_key || 'image')
        .replace(/[\\/:*?"<>|]+/g, '-')
        .trim() || slot.slot_key
      const fileName = `prompts/${order}-${safeName}.md`
      manifestSlots.push({
        slot_key: slot.slot_key,
        title: slot.title,
        section: slot.section,
        template_id: slot.template_id,
        template_name: slot.template_name,
        variant: slot.variant,
        size: slot.size,
        purpose: slot.purpose,
        visual_plan: slot.visual_plan,
        structure_spec: slot.structure_spec,
        final_prompt: slot.compiled_prompt || '',
        negative_prompt: slot.negative_prompt || '',
        file: fileName,
      })
      const markdown = [
        `# ${order} ${slot.title || slot.slot_key}`,
        '',
        `- 模板：${slot.template_name || slot.template_id || ''}`,
        `- 变体：${slot.variant || '默认'}`,
        `- 尺寸：${slot.size || ''}`,
        '',
        '## Final Prompt',
        '',
        slot.compiled_prompt || '',
        '',
        '## Negative Prompt',
        '',
        slot.negative_prompt || '',
        '',
      ].join('\n')
      files.push({
        name: fileName,
        blob: new Blob([markdown], { type: 'text/markdown;charset=utf-8' }),
      })
    }
    files.push({
      name: 'manifest.json',
      blob: new Blob([JSON.stringify({
        format: 'temu-box/ecommerce-prompt-pack/v1',
        exported_at: new Date().toISOString(),
        project_id: project.id,
        title: project.title,
        platform: project.platform,
        category: project.category,
        product: project.product,
        style_lock: project.style_lock,
        slots: manifestSlots,
      }, null, 2)], { type: 'application/json;charset=utf-8' }),
    })
    const archive = await createImageGalleryZip(files)
    const safeTitle = (project.title || '电商套图').replace(/[\\/:*?"<>|]+/g, '-').trim() || '电商套图'
    downloadBlob(archive, `${safeTitle}-prompt-pack.zip`)
    notifySuccess('已导出 Prompt 包')
  } catch (error) {
    notifyError(error)
  }
}

watch(() => form.model, () => {
  const max = maxCandidateCount.value
  slots.value = slots.value.map((item) => ({ ...item, candidate_count: Math.min(max, Math.max(1, Number(item.candidate_count || 1))) }))
  if (!qualityOptions.value.includes(form.quality)) form.quality = qualityOptions.value[0] || 'auto'
  if (!formatOptions.value.includes(form.outputFormat)) form.outputFormat = formatOptions.value[0] || 'png'
})

watch(() => form.platform, () => {
  const rule = currentPlatformRule.value
  slots.value = slots.value.map((slot) => ({
    ...slot,
    size: slot.section === 'detail' ? rule.detail_size : rule.hero_size,
  }))
})

watch(assistantChatMessages, (messages) => {
  if (workspaceMode.value !== 'chat') return
  if (!activeProjectId.value) {
    saveChatDraft(messages)
    scheduleAccountChatDraftSave(messages)
  }
}, { deep: true })

watch([assistantChatMessages, assistantStreamText], async () => {
  await nextTick()
  if (agentMessagesEl.value) {
    agentMessagesEl.value.scrollTop = agentMessagesEl.value.scrollHeight
  }
}, { deep: true })

watch(activeProject, (project) => {
  appendChatGenerationReviews(project)
})

onMounted(async () => {
  await loadData()
  pollTimer = window.setInterval(() => {
    if (document.visibilityState === 'visible' && projectPolling.value) void refreshActiveProject()
  }, 2000)
})

onBeforeUnmount(() => {
  if (pollTimer) window.clearInterval(pollTimer)
  if (chatDraftSaveTimer) window.clearTimeout(chatDraftSaveTimer)
})
</script>

<template>
  <div v-loading="loading" class="ecom-studio-page">
    <ImageWorkbenchModes active="ecommerce" />
    <input ref="referenceInput" type="file" accept="image/png,image/jpeg,image/webp" multiple hidden @change="onReferenceFiles(($event.target as HTMLInputElement).files)" />

    <div v-if="availabilityLoaded && !configured" class="image-studio-notice"><el-icon><Picture /></el-icon><span>管理员尚未配置生图源，配置后即可生成电商套图。</span></div>
    <div v-else-if="availabilityLoaded && !usable" class="image-studio-notice is-warning"><el-icon><Picture /></el-icon><span>{{ availability?.reason || '当前生图渠道暂不可用。' }}</span></div>

    <section v-if="workspaceMode === 'chat'" class="ecom-agent-page">
      <div class="ecom-agent-toolbar">
        <el-select
          v-model="activeProjectId"
          clearable
          :disabled="Boolean(assistantBusy)"
          placeholder="历史项目"
          @change="selectProject"
        >
          <el-option v-for="project in projects" :key="project.id" :label="project.title" :value="project.id" />
        </el-select>
      </div>
      <div ref="agentMessagesEl" class="ecom-chat-messages is-page">
        <template
          v-for="(item, index) in assistantChatMessages"
          :key="index"
        >
          <div
            v-if="item.role === 'tool'"
            class="ecom-chat-tool"
            :class="{ 'is-error': item.toolStatus === 'error' }"
          >
            <div>
              <span class="ecom-chat-tool-dot" />
              <strong>{{ item.toolName }}</strong>
              <small v-if="item.durationMs" class="ecom-chat-tool-time">{{ (item.durationMs / 1000).toFixed(1) }}s</small>
            </div>
            <p v-if="item.toolDetail">{{ item.toolDetail }}</p>
          </div>
          <div v-else-if="item.role === 'system'" class="ecom-chat-system">{{ item.content }}</div>
          <div v-else class="ecom-chat-message" :class="`is-${item.role}`">
            <div v-if="item.role === 'assistant'" class="ecom-chat-markdown" v-html="renderChatMarkdown(item.content)" />
            <span v-else>{{ item.content }}</span>
            <div v-if="item.role === 'assistant' && chatUsageText(item)" class="ecom-chat-usage">{{ chatUsageText(item) }}</div>
            <div v-if="item.slotKey || item.standaloneJobId" class="ecom-chat-result" @click="openChatMessage(item)">
              <img
                v-for="asset in chatMessageAssets(item)"
                :key="asset.id"
                :src="asset.thumbnail_url || asset.url"
                alt=""
              >
              <small>{{ chatMessageStatus(item) }}</small>
            </div>
          </div>
        </template>
        <div
          v-if="assistantBusy === 'chat' && assistantToolEvents.length"
          class="ecom-agent-live-tools"
        >
          <div
            v-for="(event, index) in assistantToolEvents"
            :key="`${event.stage}-${index}`"
            class="ecom-chat-tool"
          >
            <div>
              <span class="ecom-chat-tool-dot" />
              <strong>{{ event.tool || event.stage }}</strong>
            </div>
            <p>{{ event.label }}</p>
          </div>
        </div>
        <div
          v-if="assistantBusy === 'chat' && assistantStreamText"
          class="ecom-chat-message is-assistant is-streaming"
        ><div class="ecom-chat-markdown" v-html="renderChatMarkdown(assistantStreamText)" /></div>
        <div v-if="assistantBusy === 'chat' && assistantLiveResults.length" class="ecom-agent-live-results">
          <div
            v-for="(result, index) in assistantLiveResults"
            :key="`${result.job_id}-${index}`"
            class="ecom-chat-message is-assistant"
          >
            <div class="ecom-chat-result">
              <img
                v-for="asset in result.assets"
                :key="asset.id"
                :src="asset.thumbnail_url || asset.url"
                alt=""
              >
              <small>{{ STATUS_LABELS[result.status] || result.status }}</small>
            </div>
          </div>
        </div>
      </div>
      <div class="ecom-chat-composer is-page">
        <div v-if="assistantBusy === 'chat' && assistantProgress && !assistantStreamText" class="ecom-chat-progress">
          {{ assistantProgress }}
        </div>
        <div v-if="references.length" class="ecom-agent-refs is-composer">
          <div v-for="reference in references" :key="reference.id">
            <img :src="reference.url" alt="" />
            <button type="button" aria-label="移除参考图" @click="removeReference(reference.id)"><el-icon><Close /></el-icon></button>
          </div>
        </div>
        <div class="ecom-composer-row">
          <el-button
            circle
            :icon="UploadFilled"
            :disabled="referenceUploading || references.length >= Number(policy.reference_max_count || 8)"
            title="上传参考图"
            aria-label="上传参考图"
            @click="referenceInput?.click()"
          />
          <el-button
            circle
            :icon="Collection"
            title="素材库"
            aria-label="素材库"
            @click="openMaterialLibrary"
          />
          <el-input
            v-model="assistantChatInput"
            type="textarea"
            :rows="2"
            maxlength="2000"
            :disabled="!assistantConfigured || Boolean(assistantBusy)"
            resize="none"
            placeholder="描述要生成或修改的内容"
            @keydown="onAssistantChatKeydown"
          />
          <el-button
            v-if="assistantBusy === 'chat'"
            type="danger"
            @click="stopAssistantChat"
          >停止</el-button>
          <el-button
            v-else
            type="primary"
            :disabled="!assistantConfigured || !assistantChatInput.trim() || Boolean(assistantBusy)"
            @click="sendAssistantChat"
          >发送</el-button>
        </div>
      </div>
    </section>

    <div v-show="workspaceMode === 'form'" class="ecom-studio-workspace">
      <aside ref="creatorPanel" class="ecom-creator">
        <section class="ecom-form-section">
          <div class="ecom-section-heading-row">
            <div class="ecom-section-title"><span>1</span><div><strong>商品资料</strong><small>所有槽位共用，可上传正面、侧面、细节和包装图</small></div></div>
            <div class="ecom-ai-actions">
              <el-button
                size="small"
                :loading="assistantBusy === 'analyze'"
                :disabled="!assistantConfigured || !references.length || Boolean(assistantBusy)"
                :title="references.length ? '识别已上传的商品图并填入资料' : '请先上传商品参考图'"
                @click="runAssistant('analyze')"
              >{{ assistantBusy === 'analyze' ? (assistantProgress || '识别中…') : 'AI商品识别' }}</el-button>
              <el-button
                size="small"
                type="primary"
                plain
                :loading="assistantBusy === 'plan'"
                :disabled="!assistantConfigured || !form.productName.trim() || Boolean(assistantBusy)"
                title="按当前商品资料推荐套图方案与统一风格"
                @click="runAssistant('plan')"
              >{{ assistantBusy === 'plan' ? (assistantProgress || '策划中…') : 'AI套图策划' }}</el-button>
            </div>
          </div>
          <div class="ecom-library-bar">
            <el-select
              v-model="selectedProductArchiveId"
              clearable
              placeholder="选择历史商品档案"
              @change="applyProductArchive(selectedProductArchiveId)"
            >
              <el-option v-for="item in libraries.products" :key="item.id" :label="`${item.name} · ${item.platform}`" :value="item.id" />
            </el-select>
            <el-button @click="openLibrarySaveDialog('product')">{{ selectedProductArchiveId ? '更新档案' : '保存为档案' }}</el-button>
            <el-button v-if="selectedProductArchiveId" link type="danger" @click="deleteSelectedProductArchive">删除</el-button>
          </div>
          <div class="ecom-reference-grid">
            <div v-for="reference in references" :key="reference.id" class="ecom-reference-card">
              <img :src="reference.url" :alt="reference.filename" />
              <button type="button" aria-label="移除参考图" @click="removeReference(reference.id)"><el-icon><Close /></el-icon></button>
            </div>
            <button v-if="references.length < Number(policy.reference_max_count || 8)" type="button" class="ecom-reference-add" :disabled="referenceUploading" @click="referenceInput?.click()">
              <el-icon><UploadFilled /></el-icon><span>商品图 {{ references.length }}/{{ policy.reference_max_count || 8 }}</span>
            </button>
            <button v-if="references.length < Number(policy.reference_max_count || 8)" type="button" class="ecom-reference-add" @click="openMaterialLibrary">
              <el-icon><Collection /></el-icon><span>素材库</span>
            </button>
          </div>
          <div class="ecom-field-grid">
            <label>商品名称<el-input v-model="form.productName" maxlength="160" placeholder="例如：黑色婴儿推车" /></label>
            <label>商品类目<el-input v-model="form.category" maxlength="80" placeholder="例如：母婴出行" /></label>
            <label>
              目标平台
              <el-select v-model="form.platform"><el-option v-for="item in catalog?.platforms || []" :key="item" :label="item" :value="item" /></el-select>
            </label>
            <label>
              图片文案语言
              <el-select v-model="form.copyLanguage">
                <el-option
                  v-for="item in catalog?.copy_languages || []"
                  :key="item.key"
                  :label="item.label"
                  :value="item.key"
                />
              </el-select>
            </label>
            <label>
              转化驱动
              <el-select v-model="form.conversionDriver">
                <el-option
                  v-for="item in catalog?.conversion_drivers || [{ key: 'auto', label: '自动判断' }, { key: 'visual', label: '视觉驱动' }, { key: 'pain', label: '痛点驱动' }, { key: 'emotion', label: '情感价值' }]"
                  :key="item.key"
                  :label="item.label"
                  :value="item.key"
                />
              </el-select>
            </label>
            <label class="ecom-field-wide">项目名称<el-input v-model="form.title" maxlength="160" placeholder="留空自动生成" /></label>
          </div>
          <label class="ecom-textarea-field">商品说明<el-input v-model="form.description" type="textarea" :rows="2" maxlength="2000" placeholder="商品结构、适用场景和目标用户" /></label>
          <div class="ecom-field-grid">
            <label>材质与表面<el-input v-model="form.material" maxlength="500" placeholder="例如：磨砂铝合金、织物" /></label>
            <label>尺寸规格<el-input v-model="form.dimensions" maxlength="500" placeholder="例如：高 110cm，宽 58cm" /></label>
          </div>
          <label class="ecom-textarea-field">核心卖点<el-input v-model="form.sellingPointsText" type="textarea" :rows="3" placeholder="每行一条，例如：一键折叠&#10;可平躺座椅&#10;避震车轮" /></label>
          <div class="ecom-field-grid">
            <label>主标题<el-input v-model="form.headline" maxlength="80" placeholder="可选，图片内文案" /></label>
            <label>副标题<el-input v-model="form.subtitle" maxlength="160" placeholder="可选" /></label>
            <label>价格文案<el-input v-model="form.price" maxlength="80" placeholder="可选" /></label>
          </div>
          <label class="ecom-textarea-field">使用步骤<el-input v-model="form.usageStepsText" type="textarea" :rows="3" maxlength="800" placeholder="可选，每行一步，例如：打开杯盖&#10;倒入热水&#10;旋紧杯盖" /></label>
        </section>

        <section class="ecom-form-section">
          <div class="ecom-section-title"><span>2</span><div><strong>视觉风格锁定</strong><small>整套图片共用同一套色板、光线和镜头语言</small></div></div>
          <div class="ecom-library-bar">
            <el-select
              v-model="selectedStylePresetId"
              clearable
              placeholder="选择品牌风格预设"
              @change="applyStylePreset(selectedStylePresetId)"
            >
              <el-option v-for="item in libraries.styles" :key="item.id" :label="item.name" :value="item.id" />
            </el-select>
            <el-button @click="openLibrarySaveDialog('style')">{{ selectedStylePresetId ? '更新风格' : '保存当前风格' }}</el-button>
            <el-button v-if="selectedStylePresetId" link type="danger" @click="deleteSelectedStylePreset">删除</el-button>
          </div>
          <div class="ecom-brand-assets-row">
            <el-select v-model="form.brandLogoId" clearable placeholder="品牌 Logo">
              <el-option v-for="item in logoAssets" :key="item.id" :label="item.name" :value="item.id" />
            </el-select>
            <el-select v-model="form.brandFontId" clearable placeholder="品牌字体">
              <el-option v-for="item in fontAssets" :key="item.id" :label="item.name" :value="item.id" />
            </el-select>
            <el-select v-model="form.brandIconIds" multiple collapse-tags clearable placeholder="图标素材">
              <el-option v-for="item in iconAssets" :key="item.id" :label="item.name" :value="item.id" />
            </el-select>
            <el-button @click="brandAssetDialogVisible = true">品牌资产库</el-button>
          </div>
          <div class="ecom-field-grid">
            <label>品牌色板<el-input v-model="form.paletteText" placeholder="#FFFFFF, #2D2D2D" /></label>
            <label>商品品牌色<el-input v-model="form.brandColorsText" placeholder="#FFFFFF, #2D2D2D" /></label>
          </div>
          <div class="ecom-field-grid">
            <label class="ecom-field-wide">视觉方向<el-input v-model="form.visualDirection" maxlength="500" /></label>
            <label>冷暖调<el-input v-model="form.colorTemperature" maxlength="500" /></label>
            <label>光线<el-input v-model="form.lighting" maxlength="500" /></label>
            <label>背景<el-input v-model="form.background" maxlength="500" /></label>
            <label>字体气质<el-input v-model="form.typography" maxlength="500" /></label>
            <label>镜头语言<el-input v-model="form.camera" maxlength="500" /></label>
            <label>布局体系<el-input v-model="form.layoutSystem" maxlength="500" /></label>
            <label>图标体系<el-input v-model="form.iconSystem" maxlength="500" /></label>
            <label class="ecom-field-wide">商品呈现规则<el-input v-model="form.productPresentation" maxlength="500" /></label>
          </div>
          <label class="ecom-textarea-field">统一负面约束<el-input v-model="form.negative" type="textarea" :rows="2" maxlength="1200" /></label>
        </section>

        <section class="ecom-form-section">
          <div class="ecom-section-heading-row">
            <div class="ecom-section-title is-single"><span>3</span><div><strong>套图方案</strong></div></div>
            <el-button size="small" :icon="Collection" @click="templateDialogVisible = true">模板库（{{ catalog?.templates?.length || 25 }}）</el-button>
          </div>
          <div class="ecom-package-grid">
            <button v-for="item in catalog?.packages || []" :key="item.key" type="button" :class="{ active: form.packageKey === item.key }" @click="applyPackage(item.key)">
              <strong>{{ item.name }}</strong><span>{{ item.description }}</span><small>{{ item.slots.length }} 张</small>
            </button>
          </div>
          <div class="ecom-slot-list">
            <div v-for="(slot, index) in slots" :key="slot.slot_key" class="ecom-slot-row" :class="{ off: slot.enabled === false }">
              <el-checkbox v-model="slot.enabled" />
              <div><strong>{{ slot.title }}</strong><small>{{ SECTION_LABELS[slot.section] }} · {{ slot.template_name }} · {{ slot.size }}</small></div>
              <el-select v-if="slot.template_id !== 'ai-dynamic'" v-model="slot.variant" size="small" placeholder="默认风格" @change="changeSlotVariant(slot)">
                <el-option label="默认风格" value="" />
                <el-option v-for="variant in variantsFor(slot.template_id)" :key="variant.key" :label="variant.description || variant.key" :value="variant.key" />
              </el-select>
              <span v-else aria-hidden="true" />
              <el-input-number
                :model-value="workflowMode === 'batch' ? slot.candidate_count : 1"
                :min="1"
                :max="maxCandidateCount"
                :disabled="workflowMode !== 'batch'"
                size="small"
                controls-position="right"
                @update:model-value="(value: number | undefined) => setSlotCandidateCount(slot, value)"
              />
              <div class="ecom-slot-actions">
                <el-button
                  link
                  :type="slot.visual_plan ? 'primary' : undefined"
                  :icon="Picture"
                  :aria-label="`编辑${slot.title}视觉方案`"
                  :title="slot.visual_plan ? '编辑视觉方案' : '设置视觉方案'"
                  @click="openVisualPlanDialog(index)"
                />
                <el-button
                  link
                  :type="slot.copy && Object.keys(slot.copy).length ? 'primary' : undefined"
                  :icon="EditPen"
                  :aria-label="`编辑${slot.title}文案`"
                  :title="slot.copy && Object.keys(slot.copy).length ? '已设置槽位专属文案' : '编辑槽位专属文案'"
                  @click="openSlotCopyDialog(index)"
                />
                <el-button link type="danger" :icon="Delete" aria-label="移除槽位" @click="removeSlot(index)" />
              </div>
            </div>
          </div>
          <div class="ecom-model-grid">
            <label>逻辑模型<el-select v-model="form.model"><el-option v-for="item in modelOptions" :key="item.value" :label="item.label" :value="item.value" /></el-select></label>
            <label>画质<el-select v-model="form.quality"><el-option v-for="item in qualityOptions" :key="item" :label="item" :value="item" /></el-select></label>
            <label>格式<el-select v-model="form.outputFormat"><el-option v-for="item in formatOptions" :key="item" :label="item.toUpperCase()" :value="item" /></el-select></label>
            <label>
              图片文字方式
              <el-select v-model="form.textRenderMode">
                <el-option label="模型直接绘制文字" value="ai" />
                <el-option label="固定排版叠字" value="overlay" />
              </el-select>
            </label>
          </div>
          <div class="ecom-workflow-mode-row">
            <span>执行方式</span>
            <el-radio-group v-model="workflowMode" size="small">
              <el-radio-button value="batch" title="按当前并发整组提交">整组批量</el-radio-button>
              <el-radio-button value="step" title="每生成一张暂停，查看后再决定继续或重做">逐张确认</el-radio-button>
              <el-radio-button
                value="auto"
                :disabled="!assistantConfigured"
                :title="assistantConfigured ? '每生成一张自动审片并调整后续图片' : '请先在生图运维中配置电商策划模型'"
              >自动迭代</el-radio-button>
            </el-radio-group>
          </div>
          <div v-if="references.length && !supportsReference" class="ecom-inline-warning">当前逻辑模型不支持商品参考图，本次会按文字描述生成。</div>
          <div v-if="angleWarnings.length" class="ecom-inline-warning">{{ angleWarnings[0] }}</div>
          <div v-if="unsupportedSlotSizes.length" class="ecom-inline-warning">当前模型不支持比例：{{ [...new Set(unsupportedSlotSizes.map((item) => item.size))].join('、') }}，请切换模型或移除对应槽位。</div>
          <div class="ecom-submit-summary">
            <span>{{ enabledSlots.length }} 个槽位 · {{ totalImages }} 张图片</span>
            <strong v-if="pointsRule.enabled">预计 {{ estimatedPoints }} 积分</strong>
          </div>
          <div v-if="pointsRule.enabled" class="ecom-usage-line"><span>当前余额 {{ usage?.points_balance || 0 }} 积分</span><strong v-if="insufficientPoints">积分不足</strong></div>
          <div class="ecom-submit-actions">
            <el-button :loading="previewing" :icon="MagicStick" :disabled="needsReferenceConfirmation" @click="previewPrompts">预览提示词</el-button>
            <el-button type="primary" size="large" :loading="submitting" :disabled="!canSubmit" :icon="VideoPlay" @click="submitProject">生成电商套图</el-button>
          </div>
        </section>
      </aside>

      <section class="ecom-results">
        <div class="ecom-results-toolbar">
          <div><strong>套图项目</strong><p v-if="activeProject">{{ activeWorkflowStatusText }}</p><p v-else>生成后按主图和详情页分组在这里查看</p></div>
          <div class="ecom-results-actions">
            <el-select v-model="activeProjectId" placeholder="选择历史项目" style="width: 230px" @change="selectProject">
              <el-option v-for="item in projects" :key="item.id" :label="`${item.title} · ${STATUS_LABELS[item.status] || item.status}`" :value="item.id" />
            </el-select>
            <el-button :icon="Refresh" :disabled="!activeProjectId" @click="refreshActiveProject">刷新</el-button>
          </div>
        </div>

        <template v-if="activeProject">
          <div class="ecom-project-bar">
            <div><strong>{{ activeProject.title }}</strong><span v-if="activeProject.last_error">{{ activeProject.last_error }}</span></div>
            <div>
              <el-button v-if="activeProject.status === 'running' && activeProject.batch_status === 'active'" size="small" @click="controlProject('pause')">暂停</el-button>
              <el-button v-if="activeIsAdaptive ? workflowCanResume : (!['completed', 'cancelled'].includes(activeProject.status) && ['paused', 'failed'].includes(activeProject.batch_status || ''))" size="small" type="primary" @click="controlProject('resume')">继续</el-button>
              <el-button v-if="activeIsAdaptive ? workflowCanCancel : (!['completed', 'cancelled'].includes(activeProject.status) && ['active', 'paused', 'failed'].includes(activeProject.batch_status || ''))" size="small" type="danger" plain @click="controlProject('cancel')">取消{{ activeIsAdaptive ? '' : '剩余' }}</el-button>
              <el-button size="small" :icon="CopyDocument" :loading="reusingProject" @click="reuseProjectConfiguration">复制项目配置</el-button>
              <el-button size="small" :icon="Download" :disabled="!activeProject.slot_completed" @click="exportProject(true)">下载整套</el-button>
              <el-button size="small" :icon="Download" @click="exportPromptPackage">导出 Prompt 包</el-button>
              <el-button size="small" type="danger" text :icon="Delete" @click="removeProject">删除项目</el-button>
            </div>
          </div>

          <div
            v-if="activeIsAdaptive && activeWorkflow && (activeWorkflow.state === 'awaiting_confirmation' || (activeWorkflow.state === 'failed' && activeWorkflow.current_slot_key))"
            class="ecom-workflow-panel"
          >
            <div v-if="activeWorkflowReview" class="ecom-workflow-review">
              <el-tag size="small" :type="activeWorkflowReview.decision === 'accept' ? 'success' : 'warning'">
                {{ activeWorkflowReview.decision === 'replan' ? '建议重规划' : activeWorkflowReview.decision === 'retry' ? '建议重做' : '审片完成' }}
              </el-tag>
              <span>{{ activeWorkflowReview.summary }}</span>
            </div>
            <div class="ecom-workflow-actions">
              <el-input
                v-model="workflowNote"
                maxlength="360"
                clearable
                :placeholder="activeWorkflow.state === 'failed' ? '可选：输入修正要求' : '可选：输入下一张调整要求'"
                :disabled="workflowActing"
              />
              <el-button
                v-if="activeWorkflow.state === 'awaiting_confirmation'"
                type="primary"
                :loading="workflowActing"
                @click="decideProjectWorkflow('continue', true)"
              >{{ workflowIsLastSlot ? '确认完成' : '继续下一张' }}</el-button>
              <el-button
                v-if="activeWorkflow.state === 'awaiting_confirmation' && activeWorkflowReview?.next_instruction && !workflowNote.trim()"
                :disabled="workflowActing"
                @click="decideProjectWorkflow('continue', false)"
              >按原方案继续</el-button>
              <el-button
                type="warning"
                plain
                :loading="workflowActing"
                @click="decideProjectWorkflow('retry', true)"
              >{{ activeWorkflow.state === 'failed' ? '重试当前' : '重做当前' }}</el-button>
              <el-button
                :icon="MagicStick"
                :loading="workflowActing"
                :disabled="!assistantConfigured"
                @click="decideProjectWorkflow('replan', true)"
              >AI 重新规划</el-button>
            </div>
          </div>

          <div class="ecom-project-scroll">
            <section v-for="group in projectSections" :key="group.section" class="ecom-result-section">
              <div class="ecom-result-section-head"><strong>{{ group.label }}</strong><span>{{ group.slots.filter((slot) => slot.assets.length).length }} / {{ group.slots.length }} 已完成</span></div>
              <div class="ecom-slot-grid">
                <article v-for="slot in group.slots" :key="slot.id" class="ecom-result-card" :class="`status-${slot.status}`">
                  <header>
                    <div><span>{{ String(slot.order_index + 1).padStart(2, '0') }}</span><strong>{{ slot.title }}</strong></div>
                    <div class="ecom-card-tags">
                      <el-tag
                        v-if="slot.quality"
                        size="small"
                        :title="slot.quality.summary"
                        :type="slot.quality.status === 'passed' ? 'success' : slot.quality.status === 'failed' ? 'danger' : ['warning', 'skipped'].includes(slot.quality.status) ? 'warning' : 'info'"
                      >{{ slot.quality.score != null ? `${slot.quality.score} · ` : '' }}{{ QUALITY_LABELS[slot.quality.status] || slot.quality.status }}</el-tag>
                      <el-tag size="small" :type="slot.status === 'succeeded' && slot.assets.length ? 'success' : ['failed', 'timed_out', 'cancelled', 'needs_review'].includes(slot.status) ? 'danger' : slot.status === 'paused' ? 'warning' : 'info'">{{ STATUS_LABELS[slot.status] || slot.status }}</el-tag>
                    </div>
                  </header>
                  <div v-if="slot.assets.length" class="ecom-candidate-list" :class="{ multiple: slot.assets.length > 1 }">
                    <div v-for="(asset, assetIndex) in slot.assets" :key="asset.id" class="ecom-candidate" :class="{ selected: selectedAsset(slot)?.id === asset.id }">
                      <el-image :src="asset.thumbnail_url || asset.url" :preview-src-list="slot.assets.map((item) => item.url)" :initial-index="assetIndex" fit="cover" preview-teleported />
                      <button type="button" class="ecom-candidate-select" :aria-label="selectedAsset(slot)?.id === asset.id ? '当前采用' : '采用该图片'" @click="chooseCandidate(slot, asset)">
                        <el-icon><Check v-if="selectedAsset(slot)?.id === asset.id" /><Picture v-else /></el-icon>
                        <span>{{ selectedAsset(slot)?.id === asset.id ? '已采用' : '采用' }}</span>
                      </button>
                    </div>
                  </div>
                  <div v-else-if="slot.preview_images?.length" class="ecom-live-preview">
                    <img :src="slot.preview_images[0].url" alt="生成预览" />
                    <el-icon class="is-spinning"><Refresh /></el-icon>
                  </div>
                  <div v-else class="ecom-slot-placeholder">
                    <el-icon :class="{ 'is-spinning': ['queued', 'running'].includes(slot.status) }"><Refresh v-if="['queued', 'running'].includes(slot.status)" /><Picture v-else /></el-icon>
                    <strong>{{ STATUS_LABELS[slot.status] || '等待生成' }}</strong>
                    <span v-if="slot.error_message">{{ slot.error_message }}</span>
                    <span v-else-if="slot.status === 'running'">正在生成 {{ slot.candidate_count }} 张候选图</span>
                    <span v-else-if="slot.status === 'pending'">等待前序槽位完成</span>
                  </div>
                  <footer>
                    <span>{{ slot.template_name }} · {{ slot.size }}</span>
                    <div>
                      <el-button v-if="selectedAsset(slot)" link :icon="View" aria-label="查看图片详情" title="查看图片详情" @click="openSlotDetail(slot)" />
                      <el-button v-if="selectedAsset(slot)" link :icon="Download" aria-label="下载当前采用图片" @click="downloadAsset(selectedAsset(slot)!)" />
                      <el-button
                        v-if="selectedAsset(slot)"
                        link
                        type="success"
                        :icon="MagicStick"
                        :loading="editingAssetId === selectedAsset(slot)!.id"
                        aria-label="编辑输出"
                        title="编辑输出"
                        @click="editSlotAsset(slot, selectedAsset(slot)!)"
                      />
                      <el-button v-if="!activeIsAdaptive && slot.job_id && !['queued', 'running'].includes(slot.status)" link type="primary" :icon="Refresh" :disabled="activeProject.status === 'running' && activeProject.batch_status === 'active'" @click="retrySlot(slot)">重做</el-button>
                    </div>
                  </footer>
                </article>
              </div>
            </section>
          </div>
        </template>
        <div v-else class="ecom-empty-results">
          <el-icon><Picture /></el-icon>
          <strong>还没有电商套图项目</strong>
          <span>填写左侧商品资料，选择一套主图/详情页方案后开始生成。</span>
        </div>
      </section>
    </div>

    <el-dialog v-model="templateDialogVisible" :title="`电商场景模板库（${catalog?.templates?.length || 25} 个）`" width="min(1080px, 95vw)">
      <div class="ecom-template-toolbar">
        <div class="ecom-template-tabs">
          <button v-for="item in [{ key: 'all', label: '全部' }, { key: 'hero', label: '主图' }, { key: 'detail', label: '详情页' }, { key: 'marketing', label: '营销图' }]" :key="item.key" type="button" :class="{ active: templateGroup === item.key }" @click="templateGroup = item.key as any">{{ item.label }}</button>
        </div>
        <el-input v-model="templateKeyword" :prefix-icon="Search" clearable placeholder="搜索模板" style="width: 240px" />
      </div>
      <div class="ecom-template-grid">
        <article v-for="template in visibleTemplates" :key="template.id">
          <div><strong>{{ template.name }}</strong><span>{{ template.groups.map((group) => SECTION_LABELS[group]).join(' / ') }}</span></div>
          <p>{{ template.variants.map((item) => item.description).filter(Boolean).slice(0, 2).join('；') || template.keywords.slice(0, 4).join('、') }}</p>
          <button type="button" @click="addTemplate(template)">加入套图</button>
        </article>
      </div>
    </el-dialog>

    <el-dialog
      v-model="missingInfoDialogVisible"
      title="补充商品信息"
      width="min(560px, 94vw)"
      append-to-body
    >
      <div class="ecom-missing-info">
        <label v-if="missingInfoKeys.has('category')">商品类目<el-input v-model="form.category" maxlength="80" placeholder="例如：母婴出行" /></label>
        <label v-if="missingInfoKeys.has('description')">商品说明<el-input v-model="form.description" type="textarea" :rows="3" maxlength="2000" placeholder="补充商品结构、使用场景、包装内容或对比信息" /></label>
        <label v-if="missingInfoKeys.has('material')">材质与表面<el-input v-model="form.material" maxlength="500" placeholder="例如：磨砂铝合金、织物" /></label>
        <label v-if="missingInfoKeys.has('dimensions')">尺寸规格<el-input v-model="form.dimensions" maxlength="500" placeholder="例如：高 110cm，宽 58cm" /></label>
        <label v-if="missingInfoKeys.has('selling_points')">核心卖点<el-input v-model="form.sellingPointsText" type="textarea" :rows="3" placeholder="每行一条" /></label>
        <label v-if="missingInfoKeys.has('usage_steps')">使用步骤<el-input v-model="form.usageStepsText" type="textarea" :rows="3" placeholder="每行一步" /></label>
        <label v-if="missingInfoKeys.has('target_audience')">目标受众<el-input v-model="form.targetAudience" maxlength="500" /></label>
        <label v-if="missingInfoKeys.has('usage_scenario')">使用场景<el-input v-model="form.usageScenario" type="textarea" :rows="2" maxlength="1000" /></label>
        <label v-if="missingInfoKeys.has('brand_restrictions')">品牌限制<el-input v-model="form.brandRestrictions" type="textarea" :rows="2" maxlength="1000" /></label>
        <label v-if="missingInfoKeys.has('before_state')">使用前状态<el-input v-model="form.beforeState" maxlength="300" /></label>
        <label v-if="missingInfoKeys.has('after_state')">使用后状态<el-input v-model="form.afterState" maxlength="300" /></label>
      </div>
      <template #footer>
        <el-button type="primary" @click="missingInfoDialogVisible = false">完成</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="materialDialogVisible" title="从素材库选择商品参考图" width="min(920px, 94vw)">
      <div v-loading="materialLoading" class="ecom-material-grid">
        <button v-for="item in materialItems" :key="item.id" type="button" :class="{ selected: selectedMaterialIds.has(item.id) }" @click="toggleMaterial(item.id)">
          <img :src="item.url" :alt="item.filename" />
          <span>{{ item.filename }}</span>
          <i v-if="selectedMaterialIds.has(item.id)">✓</i>
        </button>
        <el-empty v-if="!materialLoading && !materialItems.length" description="素材库还是空的" />
      </div>
      <template #footer>
        <span class="ecom-material-count">已选择 {{ selectedMaterialIds.size }} 张</span>
        <el-button @click="materialDialogVisible = false">取消</el-button>
        <el-button type="primary" :disabled="!selectedMaterialIds.size" @click="confirmMaterials">加入商品参考图</el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="libraryDialogVisible"
      :title="libraryDialogType === 'style' ? '保存品牌风格预设' : '保存商品档案'"
      width="min(460px, 94vw)"
      append-to-body
      :close-on-click-modal="false"
    >
      <div class="ecom-library-dialog-body">
        <p>{{ libraryDialogType === 'style' ? '保存当前视觉风格锁定配置，供后续项目复用。' : '保存当前商品资料、平台、文案语言和历史参考图，供后续项目快速载入。' }}</p>
        <el-input v-model="libraryName" maxlength="160" placeholder="请输入名称" @keyup.enter="confirmLibrarySave" />
      </div>
      <template #footer>
        <el-button @click="libraryDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="savingLibrary" @click="confirmLibrarySave">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="detailDialogVisible"
      title="电商图片详情"
      width="min(1120px, calc(100vw - 32px))"
      class="ecom-detail-dialog"
      append-to-body
      align-center
      destroy-on-close
    >
      <div v-if="detailSlot && detailAsset" class="ecom-detail-layout">
        <section class="ecom-detail-media">
          <div class="ecom-detail-image">
            <el-image
              :src="detailAsset.url"
              :preview-src-list="detailSlot.assets.map((item) => item.url)"
              :initial-index="detailAssetIndex"
              fit="contain"
              preview-teleported
            />
            <div class="ecom-detail-badges">
              <span>{{ detailSlot.size }}</span>
              <span v-if="detailAsset.width && detailAsset.height">{{ detailAsset.width }}×{{ detailAsset.height }}</span>
            </div>
          </div>
          <div v-if="detailSlot.assets.length > 1" class="ecom-detail-candidates">
            <button
              v-for="(asset, index) in detailSlot.assets"
              :key="asset.id"
              type="button"
              :class="{ active: detailAsset.id === asset.id }"
              :aria-label="`采用第 ${index + 1} 张候选图`"
              @click="chooseCandidate(detailSlot, asset)"
            >
              <img :src="asset.thumbnail_url || asset.url" :alt="`候选图 ${index + 1}`" />
            </button>
          </div>
          <p v-if="detailSlot.assets.length > 1" class="ecom-detail-candidate-note">
            当前采用第 {{ detailAssetIndex + 1 }} / {{ detailSlot.assets.length }} 张候选图，点击缩略图可切换。
          </p>
        </section>
        <section class="ecom-detail-panel">
          <header class="ecom-detail-heading">
            <div>
              <span>{{ SECTION_LABELS[detailSlot.section] || detailSlot.section }} · {{ detailSlot.template_name }}</span>
              <h3>{{ detailSlot.title }}</h3>
            </div>
            <el-tag
              size="small"
              :type="detailSlot.status === 'succeeded' && detailSlot.assets.length ? 'success' : ['failed', 'timed_out', 'cancelled', 'needs_review'].includes(detailSlot.status) ? 'danger' : 'info'"
            >
              {{ STATUS_LABELS[detailSlot.status] || detailSlot.status }}
            </el-tag>
          </header>
          <div class="ecom-detail-panel-scroll">
            <div class="ecom-detail-prompt">
              <div class="ecom-detail-label"><strong>输入内容</strong><span>{{ detailAsset.bytes ? `${(detailAsset.bytes / 1024).toFixed(0)} KB` : detailAsset.mime }}</span></div>
              <pre :class="{ expanded: detailPromptExpanded }">{{ detailSlot.compiled_prompt }}</pre>
              <button type="button" class="ecom-detail-prompt-toggle" @click="detailPromptExpanded = !detailPromptExpanded">
                {{ detailPromptExpanded ? '收起完整提示词' : '展开完整提示词' }}
              </button>
              <div v-if="detailSlot.negative_prompt" class="ecom-detail-negative">
                <strong>负向约束</strong>
                <p>{{ detailSlot.negative_prompt }}</p>
              </div>
            </div>
            <dl class="ecom-detail-params">
              <div><dt>生成模型</dt><dd>{{ String(activeProject?.params.model || activeProject?.params.actual_logical_model_id || '—') }}</dd></div>
              <div><dt>画幅 / 尺寸</dt><dd>{{ detailSlot.size }}<template v-if="detailAsset.width && detailAsset.height"> · {{ detailAsset.width }}×{{ detailAsset.height }}</template></dd></div>
              <div><dt>画质</dt><dd>{{ String(activeProject?.params.quality || 'auto') }}</dd></div>
              <div><dt>输出格式</dt><dd>{{ String(activeProject?.params.output_format || 'png').toUpperCase() }}</dd></div>
              <div><dt>文字处理</dt><dd>{{ detailSlot.render_spec?.mode === 'fixed_overlay' ? '固定排版叠字' : '模型直写 / 无文字' }}</dd></div>
              <div><dt>候选数量</dt><dd>{{ detailSlot.candidate_count }} 张 · 已保存 {{ detailSlot.assets.length }} 张</dd></div>
              <div><dt>生成质检</dt><dd>{{ detailSlot.quality ? `${detailSlot.quality.score != null ? `${detailSlot.quality.score} 分 · ` : ''}${QUALITY_LABELS[detailSlot.quality.status] || detailSlot.quality.status}` : '—' }}</dd></div>
              <div v-if="detailSlot.quality?.identity_status"><dt>商品身份</dt><dd>{{ IDENTITY_LABELS[detailSlot.quality.identity_status] || detailSlot.quality.identity_status }}</dd></div>
              <div><dt>任务 ID</dt><dd><code>{{ detailSlot.job_id || '—' }}</code></dd></div>
            </dl>
            <div v-if="detailSlot.quality?.issues?.length" class="ecom-quality-issues">
              <span v-for="(issue, index) in detailSlot.quality.issues.slice(0, 4)" :key="`${issue.code}-${index}`" :class="issue.severity">{{ issue.message }}</span>
            </div>
          </div>
          <footer class="ecom-detail-actions">
            <div class="ecom-detail-primary-actions">
              <el-button type="primary" plain :icon="CopyDocument" :loading="reusingProject" @click="reuseFromDetail">复制项目配置</el-button>
              <el-button
                type="success"
                plain
                :icon="MagicStick"
                :loading="editingAssetId === detailAsset.id"
                @click="editSlotAsset(detailSlot, detailAsset)"
              >编辑输出</el-button>
            </div>
            <div class="ecom-detail-secondary-actions">
              <el-button :icon="FolderAdd" :loading="savingDetailAsset" @click="saveDetailAssetToMaterials">保存素材</el-button>
              <el-button :icon="Download" @click="downloadAsset(detailAsset)">下载图片</el-button>
              <el-button
                v-if="!activeIsAdaptive"
                type="warning"
                plain
                :icon="Refresh"
                :disabled="activeProject?.status === 'running' && activeProject?.batch_status === 'active'"
                @click="retryFromDetail"
              >重做槽位</el-button>
            </div>
          </footer>
        </section>
      </div>
    </el-dialog>

    <el-dialog
      v-model="slotCopyDialogVisible"
      :title="`槽位专属文案 · ${slotCopyTitle}`"
      width="min(560px, 94vw)"
      append-to-body
      :close-on-click-modal="false"
    >
      <div class="ecom-slot-copy-dialog">
        <p class="ecom-slot-copy-hint">留空的项目沿用上方商品资料中的同名内容。不同槽位可分别设置标题、卖点和步骤，用来生成独立的信息图内容。</p>
        <div class="ecom-field-grid">
          <label>主标题<el-input v-model="slotCopyForm.headline" maxlength="80" placeholder="留空沿用全局主标题" /></label>
          <label>副标题<el-input v-model="slotCopyForm.subtitle" maxlength="160" placeholder="留空沿用全局副标题" /></label>
        </div>
        <label class="ecom-textarea-field">专属卖点<el-input v-model="slotCopyForm.sellingPointsText" type="textarea" :rows="3" placeholder="每行一条；留空沿用全局核心卖点" /></label>
        <label class="ecom-textarea-field">专属使用步骤<el-input v-model="slotCopyForm.usageStepsText" type="textarea" :rows="3" placeholder="每行一步；留空沿用全局使用步骤" /></label>
        <div class="ecom-field-grid">
          <label>尺寸数据<el-input v-model="slotCopyForm.dimensions" maxlength="500" placeholder="例如：高 12cm，口径 8.5cm" /></label>
          <label>对比/场景标签<el-input v-model="slotCopyForm.labels" maxlength="180" placeholder="例如：Home, Park, Travel" /></label>
        </div>
        <div class="ecom-field-grid">
          <label>价格文案<el-input v-model="slotCopyForm.price" maxlength="80" placeholder="留空沿用全局价格文案" /></label>
        </div>
      </div>
      <template #footer>
        <el-button @click="clearSlotCopy">清空</el-button>
        <el-button @click="slotCopyDialogVisible = false">取消</el-button>
        <el-button type="primary" @click="saveSlotCopy">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="visualPlanDialogVisible"
      :title="`视觉方案 · ${visualPlanTitle}`"
      width="min(720px, 95vw)"
      append-to-body
      :close-on-click-modal="false"
    >
      <div class="ecom-visual-plan-dialog">
        <div class="ecom-field-grid">
          <label>
            镜头角度
            <el-select v-model="visualPlanForm.camera_angle">
              <el-option v-for="item in CAMERA_ANGLE_OPTIONS" :key="item.value" :label="item.label" :value="item.value" />
            </el-select>
          </label>
          <label>
            取景
            <el-select v-model="visualPlanForm.framing">
              <el-option v-for="item in FRAMING_OPTIONS" :key="item.value" :label="item.label" :value="item.value" />
            </el-select>
          </label>
          <label>主体占比 %<el-input-number v-model="visualPlanForm.subject_ratio_pct" :min="20" :max="65" controls-position="right" /></label>
          <label>留白 %<el-input-number v-model="visualPlanForm.whitespace_pct" :min="20" :max="60" controls-position="right" /></label>
        </div>
        <div class="ecom-field-grid">
          <label>场景<el-input v-model="visualPlanForm.scene" maxlength="220" /></label>
          <label>姿态<el-input v-model="visualPlanForm.pose" maxlength="220" /></label>
          <label>背景<el-input v-model="visualPlanForm.background" maxlength="180" /></label>
          <label>光线<el-input v-model="visualPlanForm.lighting" maxlength="180" /></label>
          <label>道具<el-input v-model="visualPlanForm.props" maxlength="140" /></label>
          <label>聚焦<el-input v-model="visualPlanForm.focus" maxlength="180" /></label>
          <label>文字留白<el-input v-model="visualPlanForm.copy_space" maxlength="160" /></label>
        </div>
        <label class="ecom-textarea-field">构图<el-input v-model="visualPlanForm.composition" type="textarea" :rows="2" maxlength="260" /></label>
        <div class="ecom-field-grid">
          <label>创意方向<el-input v-model="visualPlanForm.creative_direction" maxlength="320" /></label>
          <label>品类方向<el-input v-model="visualPlanForm.category_direction" maxlength="180" /></label>
        </div>
        <label class="ecom-textarea-field">AI 创意提示词<el-input v-model="visualPlanForm.creative_prompt" type="textarea" :rows="6" maxlength="1800" /></label>
        <label class="ecom-textarea-field">最终 Prompt<el-input v-model="visualPlanForm.final_prompt" type="textarea" :rows="8" maxlength="4800" /></label>
        <section v-if="visualPlanHasStructure" class="ecom-structure-editor">
          <strong>动态结构</strong>
          <div class="ecom-field-grid">
            <label>结构名称<el-input v-model="structurePlanForm.name" maxlength="160" /></label>
            <label>用途<el-input v-model="structurePlanForm.purpose" maxlength="500" /></label>
            <label>文字布局
              <el-select v-model="structurePlanForm.presentation">
                <el-option v-for="item in PRESENTATION_OPTIONS" :key="item.value" :label="item.label" :value="item.value" />
              </el-select>
            </label>
            <label>商品关系
              <el-select v-model="structurePlanForm.identity_mode">
                <el-option v-for="item in IDENTITY_MODE_OPTIONS" :key="item.value" :label="item.label" :value="item.value" />
              </el-select>
            </label>
            <label>默认取景
              <el-select v-model="structurePlanForm.default_framing">
                <el-option v-for="item in FRAMING_OPTIONS.filter((item) => item.value)" :key="item.value" :label="item.label" :value="item.value" />
              </el-select>
            </label>
            <label>允许镜头
              <el-select v-model="structurePlanForm.allowed_camera_angles" multiple>
                <el-option v-for="item in CAMERA_ANGLE_OPTIONS.filter((item) => item.value)" :key="item.value" :label="item.label" :value="item.value" />
              </el-select>
            </label>
            <label>主体占比 %<el-input-number v-model="structurePlanForm.subject_ratio_pct" :min="20" :max="65" controls-position="right" /></label>
            <label>留白 %<el-input-number v-model="structurePlanForm.whitespace_pct" :min="20" :max="60" controls-position="right" /></label>
          </div>
          <label class="ecom-textarea-field">布局<el-input v-model="structurePlanForm.layout" type="textarea" :rows="2" maxlength="500" /></label>
          <div class="ecom-field-grid">
            <label>必需元素<el-input v-model="structurePlanForm.required_elements" type="textarea" :rows="3" placeholder="每行一条" /></label>
            <label>信息组件<el-input v-model="structurePlanForm.information_elements" type="textarea" :rows="3" placeholder="每行一条" /></label>
            <label>验收标准<el-input v-model="structurePlanForm.quality_rubric" type="textarea" :rows="3" placeholder="每行一条" /></label>
          </div>
        </section>
      </div>
      <template #footer>
        <el-button v-if="visualPlanHasStructure && canManageImageTemplates" :loading="savingStructureTemplate" @click="saveStructureAsTemplate">保存为模板</el-button>
        <el-button @click="visualPlanDialogVisible = false">取消</el-button>
        <el-button type="primary" @click="saveVisualPlanDialog">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="submitConfirmVisible"
      title="确认生成"
      width="min(460px, 94vw)"
      append-to-body
    >
      <div class="ecom-confirm-grid">
        <div><span>转化驱动</span><strong>{{ conversionDriverLabel }}</strong></div>
        <div><span>套图</span><strong>{{ enabledSlots.length }} 个槽位 · {{ totalImages }} 张</strong></div>
        <div class="wide"><span>视觉风格</span><strong :title="form.lighting">{{ form.lighting || form.background || '默认' }}</strong></div>
        <div v-if="pointsRule.enabled"><span>预计积分</span><strong>{{ estimatedPoints }}</strong></div>
      </div>
      <div v-if="angleWarnings.length" class="ecom-inline-warning">{{ angleWarnings[0] }}</div>
      <template #footer>
        <el-button @click="submitConfirmVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" :disabled="!canSubmit" @click="confirmSubmitProject">开始生成</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="promptDialogVisible" title="提示词编译预览" width="min(900px, 95vw)">
      <div v-if="promptPreviewWarnings.length" class="ecom-inline-warning">{{ promptPreviewWarnings.join('；') }}</div>
      <div class="ecom-prompt-preview">
        <article v-for="slot in promptPreviewSlots" :key="slot.slot_key">
          <header><strong>{{ slot.title }}</strong><span>{{ slot.template_name }} · {{ slot.size }} · {{ slot.candidate_count }} 张</span></header>
          <pre>{{ slot.compiled_prompt }}</pre>
        </article>
      </div>
    </el-dialog>
    <el-dialog v-model="brandAssetDialogVisible" title="品牌资产库" width="min(920px, 94vw)">
      <input ref="brandLogoInput" type="file" accept="image/png,image/jpeg,image/webp" hidden @change="onBrandAssetFiles('logo', ($event.target as HTMLInputElement).files)" />
      <input ref="brandFontInput" type="file" accept=".ttf,.otf" hidden @change="onBrandAssetFiles('font', ($event.target as HTMLInputElement).files)" />
      <input ref="brandIconInput" type="file" accept="image/png,image/jpeg,image/webp" hidden @change="onBrandAssetFiles('icon', ($event.target as HTMLInputElement).files)" />
      <div class="brand-asset-groups">
        <section v-for="group in brandAssetGroups" :key="group.kind">
          <header>
            <strong>{{ group.title }}</strong>
            <el-button size="small" :loading="brandAssetUploading === group.kind" @click="openBrandAssetPicker(group.kind)">上传</el-button>
          </header>
          <div v-if="group.assets.length" class="brand-asset-grid">
            <article
              v-for="asset in group.assets"
              :key="asset.id"
              :class="{ selected: brandAssetSelected(asset) }"
              @click="selectBrandAsset(asset)"
            >
              <div class="brand-asset-preview">
                <img v-if="asset.kind !== 'font'" :src="asset.url" :alt="asset.name" />
                <span v-else>Aa</span>
              </div>
              <span>{{ asset.name }}</span>
              <button type="button" aria-label="删除资产" @click.stop="removeBrandAsset(asset)"><el-icon><Delete /></el-icon></button>
            </article>
          </div>
          <div v-else class="brand-asset-empty">暂无{{ group.title }}</div>
        </section>
      </div>
    </el-dialog>
  </div>
</template>

<style scoped>
.ecom-studio-page { height: 100%; min-height: 0; display: flex; flex-direction: column; gap: 10px; }
.image-mode-bar { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 7px 10px; background: var(--tb-color-surface, #fff); border: 1px solid var(--tb-color-border, #e4e7ec); border-radius: var(--tb-radius-lg, 12px); box-shadow: var(--tb-shadow-xs, 0 1px 2px rgba(16, 24, 40, .05)); color: var(--tb-color-text-muted, #667085); font-size: 12px; }
.image-mode-tabs { display: inline-flex; gap: 4px; padding: 3px; background: var(--tb-color-surface-subtle, #f8fafc); border: 1px solid var(--tb-color-border-subtle, #edf0f4); border-radius: var(--tb-radius-sm, 8px); }
.image-mode-tabs button { min-height: 28px; padding: 4px 12px; color: var(--tb-color-text-muted, #667085); background: transparent; border: 0; border-radius: 6px; cursor: pointer; font: inherit; font-weight: 500; transition: color var(--tb-motion-fast, 120ms) ease, background-color var(--tb-motion-fast, 120ms) ease, box-shadow var(--tb-motion-fast, 120ms) ease; }
.image-mode-tabs button:hover { color: var(--tb-color-text-strong, #101828); background: rgba(255, 255, 255, .7); }
.image-mode-tabs button:focus-visible { outline: 2px solid rgba(37, 99, 235, .32); outline-offset: 1px; }
.image-mode-tabs button.active { color: var(--tb-color-primary, #2563eb); background: #fff; box-shadow: var(--tb-shadow-xs, 0 1px 2px rgba(16, 24, 40, .05)); font-weight: 600; }
.image-studio-notice { display: flex; align-items: center; gap: 8px; padding: 10px 14px; color: #8a4b00; background: var(--tb-color-warning-soft, #fbf1e6); border: 1px solid rgba(217, 119, 6, .24); border-radius: var(--tb-radius-md, 10px); font-size: 12px; }
.image-studio-notice.is-warning { color: #92400e; background: #fff4e5; }
.ecom-agent-page { width: 100%; max-width: 1040px; min-height: 0; flex: 1; align-self: center; display: grid; grid-template-rows: auto minmax(0, 1fr) auto; gap: 12px; margin: 0 auto; padding: 16px; background: var(--tb-color-surface, #fff); border: 1px solid var(--tb-color-border, #e4e7ec); border-radius: var(--tb-radius-lg, 12px); box-shadow: var(--tb-shadow-sm, 0 1px 3px rgba(16, 24, 40, .06)); }
.ecom-agent-toolbar { display: flex; align-items: center; gap: 10px; }
.ecom-agent-toolbar > .el-select { width: min(280px, 42vw); }
.ecom-agent-refs { min-width: 0; flex: 1; display: flex; gap: 6px; overflow-x: auto; scrollbar-width: none; }
.ecom-agent-refs::-webkit-scrollbar { display: none; }
.ecom-agent-refs.is-composer { width: 100%; flex: none; padding: 6px; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 10px; }
.ecom-agent-refs > div { position: relative; width: 42px; height: 42px; flex: 0 0 auto; overflow: hidden; border: 1px solid var(--border); border-radius: 8px; }
.ecom-agent-refs img { width: 100%; height: 100%; object-fit: cover; }
.ecom-agent-refs button { position: absolute; top: 2px; right: 2px; display: grid; width: 17px; height: 17px; padding: 0; color: #fff; background: rgba(16, 24, 40, .72); border: 0; border-radius: 50%; place-items: center; cursor: pointer; }
.ecom-studio-workspace { min-height: 0; flex: 1; display: grid; grid-template-columns: minmax(430px, 42%) minmax(0, 58%); gap: 12px; }
.ecom-creator, .ecom-results { min-height: 0; overflow: hidden; background: var(--tb-color-surface, #fff); border: 1px solid var(--tb-color-border, #e4e7ec); border-radius: var(--tb-radius-lg, 12px); box-shadow: var(--tb-shadow-sm, 0 1px 3px rgba(16, 24, 40, .06)); }
.ecom-creator { overflow-y: auto; padding: 14px; }
.ecom-results-toolbar, .ecom-project-bar, .ecom-result-section-head, .ecom-section-heading-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.ecom-results-toolbar strong { color: var(--text-strong); font-size: 14px; }
.ecom-results-toolbar p { margin: 3px 0 0; color: var(--text-muted); font-size: 11px; }
.ecom-ai-actions { display: flex; justify-content: flex-end; gap: 5px; }
.ecom-ai-actions .el-button + .el-button { margin-left: 0; }
.ecom-form-section { display: grid; gap: 10px; margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--border); }
.ecom-creator > .ecom-form-section:first-child { margin-top: 0; padding-top: 0; border-top: 0; }
.ecom-library-bar { display: grid; grid-template-columns: minmax(0, 1fr) auto auto; align-items: center; gap: 6px; }
.ecom-library-bar .el-select { width: 100%; }
.ecom-library-bar .el-button + .el-button { margin-left: 0; }
.ecom-library-dialog-body { display: grid; gap: 10px; }
.ecom-library-dialog-body p { margin: 0; color: var(--text-muted); font-size: 12px; line-height: 1.6; }
.ecom-section-title { display: flex; align-items: flex-start; gap: 9px; }
.ecom-section-title.is-single { align-items: center; }
.ecom-section-title > span { display: grid; width: 22px; height: 22px; flex: 0 0 auto; place-items: center; color: #fff; background: var(--primary); border-radius: 7px; font-size: 11px; font-weight: 700; }
.ecom-section-title strong { display: block; color: var(--text-strong); font-size: 13px; }
.ecom-section-title small { color: var(--text-muted); font-size: 10px; }
.ecom-field-grid, .ecom-model-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px 10px; }
.ecom-field-grid label, .ecom-model-grid label, .ecom-textarea-field { display: grid; gap: 5px; color: var(--text-muted); font-size: 11px; }
.ecom-field-wide { grid-column: 1 / -1; }
.ecom-reference-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(72px, 1fr)); gap: 7px; }
.ecom-reference-card { position: relative; overflow: hidden; aspect-ratio: 1; border: 1px solid var(--border); border-radius: 8px; }
.ecom-reference-card img { width: 100%; height: 100%; object-fit: cover; }
.ecom-reference-card button { position: absolute; top: 4px; right: 4px; display: grid; width: 20px; height: 20px; place-items: center; color: #fff; background: rgba(0,0,0,.62); border: 0; border-radius: 50%; cursor: pointer; }
.ecom-reference-add { display: grid; min-height: 72px; place-items: center; gap: 4px; color: var(--text-muted); background: var(--surface-subtle); border: 1px dashed var(--border); border-radius: 8px; cursor: pointer; font-size: 10px; }
.ecom-reference-add .el-icon { color: var(--primary); font-size: 18px; }
.ecom-package-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
.ecom-package-grid button { display: grid; gap: 3px; padding: 9px; color: var(--text-regular); text-align: left; background: #fff; border: 1px solid var(--border); border-radius: 8px; cursor: pointer; }
.ecom-package-grid button.active { color: var(--tb-color-primary, #2563eb); background: var(--tb-color-primary-soft, #eef4ff); border-color: rgba(37, 99, 235, .28); box-shadow: 0 0 0 1px rgba(37, 99, 235, .08) inset; }
.ecom-package-grid button:focus-visible { outline: 2px solid rgba(37, 99, 235, .3); outline-offset: 1px; }
.ecom-package-grid strong { font-size: 12px; }
.ecom-package-grid span, .ecom-package-grid small { color: var(--text-muted); font-size: 10px; }
.ecom-slot-list { max-height: 230px; display: grid; gap: 5px; overflow-y: auto; }
.ecom-slot-row { display: grid; grid-template-columns: auto minmax(0, 1fr) 112px 86px auto; align-items: center; gap: 7px; padding: 6px 7px; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 7px; }
.ecom-slot-row.off { opacity: .55; }
.ecom-slot-actions { display: inline-flex; align-items: center; gap: 2px; }
.ecom-slot-row strong, .ecom-slot-row small { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ecom-slot-row strong { color: var(--text-strong); font-size: 11px; }
.ecom-slot-row small { color: var(--text-muted); font-size: 9px; }
.ecom-slot-row :deep(.el-input-number) { width: 82px; }
.ecom-slot-copy-dialog { display: grid; gap: 12px; }
.ecom-visual-plan-dialog { display: grid; gap: 12px; max-height: 68vh; overflow-y: auto; padding-right: 2px; }
.ecom-structure-editor { display: grid; gap: 10px; padding-top: 12px; border-top: 1px solid var(--border); }
.ecom-structure-editor > strong { color: var(--text-strong); font-size: 13px; }
.ecom-structure-editor :deep(.el-input-number) { width: 100%; }
.ecom-slot-copy-hint { margin: 0; color: var(--text-muted); font-size: 12px; line-height: 1.7; }
.ecom-inline-warning { padding: 8px 10px; color: #92400e; background: #fff7e6; border-radius: 7px; font-size: 11px; }
.ecom-workflow-mode-row { display: flex; align-items: center; gap: 8px; color: var(--text-muted); font-size: 11px; }
.ecom-workflow-mode-row > span { flex: 0 0 auto; }
.ecom-submit-summary, .ecom-usage-line { display: flex; align-items: center; justify-content: space-between; color: var(--text-muted); font-size: 11px; }
.ecom-submit-summary strong, .ecom-usage-line strong { color: var(--primary); }
.ecom-submit-actions { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 8px; }
.ecom-results { display: flex; flex-direction: column; }
.ecom-results-toolbar { padding: 12px 14px; border-bottom: 1px solid var(--border); }
.ecom-results-actions { display: flex; align-items: center; gap: 6px; }
.ecom-project-bar { padding: 9px 14px; background: var(--surface-subtle); border-bottom: 1px solid var(--border); }
.ecom-project-bar > div:first-child { min-width: 0; display: grid; gap: 2px; }
.ecom-project-bar strong { color: var(--text-strong); font-size: 13px; }
.ecom-project-bar span { overflow: hidden; color: var(--danger); font-size: 10px; text-overflow: ellipsis; white-space: nowrap; }
.ecom-project-bar > div:last-child { display: flex; gap: 4px; flex-wrap: wrap; justify-content: flex-end; }
.ecom-workflow-panel { display: grid; gap: 7px; padding: 9px 14px; background: #f8fafc; border-bottom: 1px solid var(--border); }
.ecom-workflow-review { display: flex; align-items: flex-start; gap: 7px; color: var(--text-regular); font-size: 11px; line-height: 1.55; }
.ecom-workflow-actions { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.ecom-workflow-actions .el-input { flex: 1 1 220px; min-width: 180px; }
.ecom-project-scroll { min-height: 0; flex: 1; overflow-y: auto; padding: 12px 14px 20px; }
.ecom-result-section + .ecom-result-section { margin-top: 18px; }
.ecom-result-section-head { margin-bottom: 8px; }
.ecom-result-section-head strong { color: var(--text-strong); font-size: 13px; }
.ecom-result-section-head span { color: var(--text-muted); font-size: 11px; }
.ecom-slot-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 230px), 1fr)); gap: 10px; }
.ecom-result-card { min-width: 0; overflow: hidden; background: var(--tb-color-surface, #fff); border: 1px solid var(--tb-color-border, #e4e7ec); border-radius: var(--tb-radius-md, 10px); box-shadow: var(--tb-shadow-xs, 0 1px 2px rgba(16, 24, 40, .05)); transition: border-color var(--tb-motion-fast, 120ms) ease, box-shadow var(--tb-motion-base, 180ms) ease; }
.ecom-result-card:hover { border-color: rgba(37, 99, 235, .26); box-shadow: var(--tb-shadow-sm, 0 1px 3px rgba(16, 24, 40, .06)); }
.ecom-result-card header, .ecom-result-card footer { display: flex; align-items: center; justify-content: space-between; gap: 6px; padding: 8px 9px; }
.ecom-result-card header > div { min-width: 0; display: flex; align-items: center; gap: 6px; }
.ecom-result-card header > .ecom-card-tags { flex: 0 0 auto; justify-content: flex-end; }
.ecom-result-card header span { color: var(--text-muted); font-size: 9px; }
.ecom-result-card header strong { overflow: hidden; color: var(--text-strong); font-size: 11px; text-overflow: ellipsis; white-space: nowrap; }
.ecom-result-card footer { color: var(--text-muted); border-top: 1px solid var(--border); font-size: 9px; }
.ecom-result-card footer > span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ecom-result-card footer > div { display: flex; gap: 2px; flex: 0 0 auto; }
.ecom-result-card footer .el-button { height: 20px; padding: 0 3px; font-size: 10px; }
.ecom-candidate-list { display: grid; gap: 4px; padding: 4px; background: var(--surface-subtle); }
.ecom-candidate-list.multiple { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.ecom-confirm-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
.ecom-confirm-grid > div { display: grid; gap: 4px; padding: 9px 10px; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 8px; }
.ecom-confirm-grid > div.wide { grid-column: 1 / -1; }
.ecom-confirm-grid span { color: var(--text-muted); font-size: 10px; }
.ecom-confirm-grid strong { overflow: hidden; color: var(--text-strong); font-size: 12px; text-overflow: ellipsis; white-space: nowrap; }
.ecom-live-preview { position: relative; overflow: hidden; aspect-ratio: 1 / 1; background: var(--surface-subtle); }
.ecom-live-preview img { width: 100%; height: 100%; object-fit: cover; }
.ecom-live-preview .el-icon { position: absolute; top: 8px; right: 8px; padding: 5px; color: #fff; background: rgba(15, 23, 42, .58); border-radius: 999px; font-size: 13px; backdrop-filter: blur(6px); }
.ecom-candidate { position: relative; overflow: hidden; aspect-ratio: 4 / 3; background: #eef1f5; border: 2px solid transparent; border-radius: 7px; }
.ecom-candidate.selected { border-color: var(--primary); }
.ecom-candidate :deep(.el-image) { width: 100%; height: 100%; }
.ecom-candidate-select { position: absolute; right: 5px; bottom: 5px; display: inline-flex; align-items: center; gap: 3px; padding: 3px 7px; color: #fff; background: rgba(17,24,39,.72); border: 0; border-radius: 999px; cursor: pointer; font-size: 9px; backdrop-filter: blur(6px); }
.ecom-candidate.selected .ecom-candidate-select { background: var(--primary); }
.ecom-slot-placeholder { min-height: 168px; display: grid; place-content: center; justify-items: center; gap: 6px; padding: 18px; color: var(--text-muted); background: var(--surface-subtle); font-size: 10px; text-align: center; }
.ecom-slot-placeholder .el-icon { font-size: 26px; }
.ecom-slot-placeholder strong { color: var(--text-strong); font-size: 12px; }
.is-spinning { animation: image-studio-spin 1.2s linear infinite; }
@keyframes image-studio-spin { to { transform: rotate(360deg); } }
.ecom-empty-results { min-height: 0; flex: 1; display: grid; place-content: center; justify-items: center; gap: 10px; padding: 30px; color: var(--text-muted); text-align: center; }
.ecom-empty-results .el-icon { font-size: 38px; }
.ecom-empty-results strong { color: var(--text-strong); font-size: 15px; }
.ecom-empty-results span { font-size: 12px; }
.ecom-template-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 12px; }
.ecom-template-tabs { display: flex; gap: 5px; }
.ecom-template-tabs button { padding: 5px 12px; color: var(--text-muted); background: #fff; border: 1px solid var(--border); border-radius: 8px; cursor: pointer; }
.ecom-template-tabs button.active { color: var(--primary); background: #f2f7ff; border-color: #b9d1fb; font-weight: 600; }
.ecom-template-grid { max-height: 60vh; display: grid; grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); gap: 10px; overflow-y: auto; }
.ecom-template-grid article { display: flex; min-height: 120px; flex-direction: column; gap: 7px; padding: 12px; border: 1px solid var(--border); border-radius: 10px; }
.ecom-template-grid article > div { display: flex; justify-content: space-between; gap: 8px; }
.ecom-template-grid strong { color: var(--text-strong); font-size: 12px; }
.ecom-template-grid span, .ecom-template-grid p { margin: 0; color: var(--text-muted); font-size: 10px; line-height: 1.55; }
.ecom-template-grid button { margin-top: auto; padding: 6px 10px; color: var(--primary); background: #f2f7ff; border: 1px solid #c7d7f5; border-radius: 7px; cursor: pointer; }
.ecom-material-grid { max-height: 60vh; display: grid; grid-template-columns: repeat(auto-fill, minmax(130px, 1fr)); align-content: start; gap: 10px; overflow-y: auto; padding: 2px; }
.ecom-material-grid > button { position: relative; overflow: hidden; aspect-ratio: 1; padding: 0; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 10px; cursor: pointer; }
.ecom-material-grid > button.selected { border-color: var(--primary); box-shadow: 0 0 0 2px color-mix(in srgb, var(--primary) 24%, transparent); }
.ecom-material-grid img { display: block; width: 100%; height: 100%; object-fit: cover; }
.ecom-material-grid > button span { position: absolute; right: 0; bottom: 0; left: 0; overflow: hidden; padding: 18px 6px 5px; color: #fff; background: linear-gradient(transparent, rgba(0,0,0,.7)); font-size: 10px; text-overflow: ellipsis; white-space: nowrap; }
.ecom-material-grid > button i { position: absolute; top: 6px; right: 6px; display: grid; width: 22px; height: 22px; place-items: center; color: #fff; background: var(--primary); border-radius: 50%; font-size: 12px; font-style: normal; }
.ecom-material-count { margin-right: auto; color: var(--text-muted); font-size: 12px; }
.ecom-missing-info { display: grid; gap: 12px; }
.ecom-missing-info label { display: grid; gap: 6px; font-size: 13px; }
.ecom-prompt-preview { max-height: 68vh; display: grid; gap: 10px; overflow-y: auto; }
.ecom-prompt-preview article { padding: 12px; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 9px; }
.ecom-prompt-preview header { display: flex; justify-content: space-between; gap: 10px; margin-bottom: 8px; }
.ecom-prompt-preview header span { color: var(--text-muted); font-size: 10px; }
.ecom-prompt-preview pre { margin: 0; color: var(--text-regular); font: 11px/1.65 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; white-space: pre-wrap; }
:global(.el-dialog.ecom-detail-dialog) { max-width: calc(100vw - 32px); margin: auto; overflow: hidden; padding: 0; background: #fff; border-radius: 16px; box-shadow: 0 24px 70px rgba(15,23,42,.24); }
:global(.ecom-detail-dialog .el-dialog__header) { display: flex; align-items: center; min-height: 50px; margin: 0; padding: 10px 52px 10px 20px; border-bottom: 1px solid var(--border); }
:global(.ecom-detail-dialog .el-dialog__title) { color: var(--text-strong); font-size: 15px; font-weight: 700; line-height: 1.4; }
:global(.ecom-detail-dialog .el-dialog__headerbtn) { top: 7px; right: 10px; width: 36px; height: 36px; }
:global(.ecom-detail-dialog .el-dialog__body) { padding: 0; }
.ecom-detail-layout { height: min(72vh, 620px); min-height: 440px; display: grid; grid-template-columns: minmax(0, 1.2fr) minmax(360px, .8fr); overflow: hidden; }
.ecom-detail-media { min-width: 0; min-height: 0; display: grid; grid-template-rows: minmax(0, 1fr) auto auto; gap: 9px; padding: 14px; background: #f2f4f7; }
.ecom-detail-image { position: relative; min-height: 0; overflow: hidden; background: #e9edf2; border: 1px solid rgba(16,24,40,.08); border-radius: 11px; }
.ecom-detail-image :deep(.el-image) { position: absolute; inset: 0; width: 100%; height: 100%; cursor: zoom-in; }
.ecom-detail-image :deep(.el-image__inner) { display: block; width: 100%; height: 100%; object-fit: contain; }
.ecom-detail-badges { position: absolute; top: 10px; left: 10px; display: flex; gap: 5px; pointer-events: none; }
.ecom-detail-badges span { padding: 3px 7px; color: #fff; background: rgba(17,24,39,.72); border-radius: 5px; font-size: 10px; backdrop-filter: blur(6px); }
.ecom-detail-candidates { display: flex; gap: 6px; overflow-x: auto; padding-bottom: 2px; }
.ecom-detail-candidates button { width: 52px; height: 52px; flex: 0 0 auto; overflow: hidden; padding: 0; background: var(--surface-subtle); border: 2px solid transparent; border-radius: 7px; cursor: pointer; }
.ecom-detail-candidates button.active { border-color: var(--primary); }
.ecom-detail-candidates img { display: block; width: 100%; height: 100%; object-fit: cover; }
.ecom-detail-candidate-note { margin: 0; color: var(--text-muted); font-size: 10px; }
.ecom-detail-panel { min-width: 0; min-height: 0; display: grid; grid-template-rows: auto minmax(0, 1fr) auto; gap: 12px; overflow: hidden; padding: 16px 16px 14px; border-left: 1px solid var(--border); }
.ecom-detail-heading { display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; }
.ecom-detail-heading span { color: var(--primary); font-size: 11px; font-weight: 600; }
.ecom-detail-heading h3 { margin: 3px 0 0; color: var(--text-strong); font-size: 18px; }
.ecom-detail-panel-scroll { min-height: 0; display: grid; align-content: start; gap: 10px; overflow-y: auto; padding-right: 3px; }
.ecom-detail-prompt { display: grid; gap: 7px; padding: 10px; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 8px; }
.ecom-detail-label { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.ecom-detail-label strong, .ecom-detail-negative strong { color: var(--text-strong); font-size: 11px; }
.ecom-detail-label span { color: var(--text-muted); font-size: 10px; }
.ecom-detail-prompt pre { position: relative; max-height: 108px; margin: 0; overflow: hidden; color: var(--text-regular); font: 10px/1.6 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; white-space: pre-wrap; }
.ecom-detail-prompt pre:not(.expanded)::after { position: absolute; right: 0; bottom: 0; left: 0; height: 34px; background: linear-gradient(transparent, var(--surface-subtle)); content: ''; pointer-events: none; }
.ecom-detail-prompt pre.expanded { max-height: 240px; overflow-y: auto; }
.ecom-detail-prompt-toggle { justify-self: start; padding: 0; color: var(--primary); background: transparent; border: 0; cursor: pointer; font-size: 10px; }
.ecom-detail-negative { padding-top: 7px; border-top: 1px solid var(--border); }
.ecom-detail-negative p { margin: 3px 0 0; color: var(--text-muted); font-size: 10px; line-height: 1.5; }
.ecom-detail-params { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; margin: 0; }
.ecom-detail-params > div { min-width: 0; padding: 8px 9px; background: #fff; border: 1px solid var(--border); border-radius: 7px; }
.ecom-detail-params dt { color: var(--text-muted); font-size: 9px; }
.ecom-detail-params dd { margin: 3px 0 0; overflow: hidden; color: var(--text-strong); font-size: 11px; text-overflow: ellipsis; white-space: nowrap; }
.ecom-detail-params code { font-size: 10px; }
.ecom-quality-issues { display: grid; gap: 5px; margin-top: 10px; }
.ecom-quality-issues span { padding: 6px 8px; color: #92400e; background: #fff7e6; border-radius: 6px; font-size: 10px; line-height: 1.45; }
.ecom-quality-issues span.error { color: #b91c1c; background: #fef2f2; }
.ecom-detail-actions { display: grid; gap: 7px; padding-top: 11px; border-top: 1px solid var(--border); }
.ecom-detail-primary-actions, .ecom-detail-secondary-actions { display: grid; gap: 6px; }
.ecom-detail-primary-actions { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.ecom-detail-secondary-actions { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.ecom-detail-actions .el-button { width: 100%; height: 32px; margin: 0; padding: 0 7px; font-size: 11px; }
.ecom-detail-actions .el-button + .el-button { margin-left: 0; }
.ecom-brand-assets-row { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) minmax(0, 1.2fr) auto; gap: 8px; margin-bottom: 12px; }
.ecom-brand-assets-row :deep(.el-select) { width: 100%; }
.brand-asset-groups { display: grid; gap: 14px; }
.brand-asset-groups > section { display: grid; gap: 8px; }
.brand-asset-groups > section > header { display: flex; align-items: center; justify-content: space-between; }
.brand-asset-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(118px, 1fr)); gap: 10px; }
.brand-asset-grid article { position: relative; display: grid; gap: 6px; padding: 9px; border: 1px solid var(--border); border-radius: 10px; cursor: pointer; }
.brand-asset-grid article.selected { border-color: var(--primary); background: color-mix(in srgb, var(--primary) 7%, #fff); }
.brand-asset-grid article > span { overflow: hidden; color: var(--text-strong); font-size: 11px; text-overflow: ellipsis; white-space: nowrap; }
.brand-asset-grid article > button { position: absolute; top: 5px; right: 5px; display: grid; width: 24px; height: 24px; padding: 0; place-items: center; color: var(--danger); background: rgba(255,255,255,.9); border: 0; border-radius: 50%; cursor: pointer; }
.brand-asset-preview { display: grid; height: 72px; overflow: hidden; place-items: center; background: var(--surface-subtle); border-radius: 7px; }
.brand-asset-preview img { width: 100%; height: 100%; object-fit: contain; }
.brand-asset-preview span { color: var(--text-strong); font-size: 24px; font-weight: 700; }
.brand-asset-empty { padding: 16px; color: var(--text-muted); background: var(--surface-subtle); border-radius: 8px; font-size: 12px; text-align: center; }
.ecom-chat-messages { min-height: 240px; max-height: min(52vh, 420px); display: grid; align-content: start; gap: 9px; overflow-y: auto; padding: 2px 2px 8px; scrollbar-width: none; }
.ecom-chat-messages::-webkit-scrollbar { display: none; }
.ecom-chat-messages.is-page { min-height: 0; max-height: none; height: 100%; gap: 12px; padding: 6px 4px 12px; }
.ecom-agent-live-tools { justify-self: start; display: grid; gap: 6px; }
.ecom-chat-tool { justify-self: start; max-width: 92%; padding: 8px 10px; color: var(--text-regular); background: #fff8e8; border: 1px solid #f0d6a8; border-radius: 10px; font-size: 11px; }
.ecom-chat-tool > div { display: flex; align-items: center; gap: 7px; }
.ecom-chat-tool-dot { width: 7px; height: 7px; flex: 0 0 auto; background: #16a34a; border-radius: 50%; }
.ecom-chat-tool.is-error .ecom-chat-tool-dot { background: #dc2626; }
.ecom-chat-tool-time { margin-left: auto; color: #9a6a1d; font-size: 10px; font-weight: 500; }
.ecom-chat-tool p { margin: 5px 0 0 14px; color: #8a5a12; line-height: 1.55; }
.ecom-chat-system { justify-self: start; max-width: 92%; padding: 8px 10px; color: #b42318; background: #fff3f2; border: 1px solid #f5c2bd; border-radius: 10px; font-size: 11px; }
.ecom-chat-message { max-width: 86%; padding: 9px 11px; border-radius: 10px; font-size: 12px; line-height: 1.6; white-space: pre-wrap; }
.ecom-chat-message.is-streaming { min-width: 48px; }
.ecom-chat-markdown { white-space: normal; }
.ecom-chat-markdown code { padding: 1px 4px; background: var(--surface-subtle); border-radius: 4px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
.ecom-chat-markdown .ecom-md-heading { margin: 4px 0 2px; color: var(--text-strong); font-weight: 650; }
.ecom-chat-markdown .ecom-md-item { display: flex; gap: 6px; }
.ecom-chat-markdown .ecom-md-gap { height: 6px; }
.ecom-chat-markdown .ecom-md-quote { margin: 4px 0; padding: 4px 8px; color: var(--text-muted); border-left: 3px solid var(--border); }
.ecom-chat-markdown .ecom-md-code { margin: 6px 0; padding: 8px 10px; overflow-x: auto; background: var(--surface-subtle); border-radius: 7px; }
.ecom-chat-markdown .ecom-md-code code { padding: 0; background: transparent; white-space: pre; }
.ecom-chat-markdown a { color: var(--primary); text-decoration: underline; }
.ecom-chat-markdown .ecom-md-table { max-width: 100%; margin: 6px 0; overflow-x: auto; scrollbar-width: none; }
.ecom-chat-markdown .ecom-md-table::-webkit-scrollbar { display: none; }
.ecom-chat-markdown table { width: 100%; border-collapse: collapse; font-size: 11px; }
.ecom-chat-markdown th, .ecom-chat-markdown td { padding: 5px 8px; text-align: left; border: 1px solid var(--border); }
.ecom-chat-markdown th { color: var(--text-strong); background: var(--surface-subtle); }
.ecom-chat-usage { margin-top: 5px; color: var(--text-muted); font-size: 10px; }
.ecom-chat-message.is-user { justify-self: end; color: #fff; background: var(--primary); border-bottom-right-radius: 3px; }
.ecom-chat-message.is-assistant { justify-self: start; color: var(--text-regular); background: var(--surface); border: 1px solid var(--border); border-bottom-left-radius: 3px; }
.ecom-chat-result { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 8px; cursor: pointer; }
.ecom-chat-result img { width: 72px; height: 72px; object-fit: cover; border-radius: 8px; border: 1px solid var(--border); background: var(--surface); }
.ecom-chat-result small { color: var(--text-secondary); font-size: 11px; }
.ecom-agent-live-results { display: grid; gap: 10px; justify-items: start; }
.ecom-agent-live-results .ecom-chat-result { cursor: default; }
.ecom-chat-composer { display: grid; gap: 8px; padding-top: 10px; border-top: 1px solid var(--border); }
.ecom-chat-composer.is-page { grid-template-columns: minmax(0, 1fr); }
.ecom-composer-row { display: flex; align-items: flex-end; gap: 8px; }
.ecom-composer-row .el-textarea { min-width: 0; flex: 1; }
.ecom-composer-row > .el-button:last-child { min-width: 84px; }
.ecom-chat-progress { color: var(--text-secondary); font-size: 12px; }
.ecom-composer-row > .el-button:last-child { justify-self: auto; min-width: 84px; }
@media (max-width: 980px) {
  .ecom-studio-workspace { grid-template-columns: 1fr; }
  .ecom-creator { max-height: none; }
  .ecom-results { min-height: 520px; }
  .ecom-detail-layout { height: auto; max-height: 80vh; grid-template-columns: 1fr; overflow-y: auto; }
  .ecom-detail-media { min-height: 370px; }
  .ecom-detail-panel { overflow: visible; border-top: 1px solid var(--border); border-left: 0; }
  .ecom-detail-panel-scroll { overflow: visible; }
  .ecom-brand-assets-row { grid-template-columns: 1fr 1fr; }
}
@media (max-width: 680px) {
  .image-mode-bar > span { display: none; }
  .ecom-field-grid, .ecom-model-grid, .ecom-package-grid { grid-template-columns: 1fr; }
  .ecom-results-toolbar, .ecom-project-bar { align-items: stretch; flex-direction: column; }
  .ecom-template-toolbar { align-items: stretch; flex-direction: column; }
  .ecom-detail-params { grid-template-columns: 1fr; }
  .ecom-detail-media { min-height: 300px; padding: 10px; }
  .ecom-detail-primary-actions, .ecom-detail-secondary-actions { grid-template-columns: 1fr; }
  .ecom-brand-assets-row { grid-template-columns: 1fr; }
}
</style>
