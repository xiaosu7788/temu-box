<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { Check, Delete, Download, EditPen, Picture, Plus, Refresh, Search, Setting, VideoPlay } from '@element-plus/icons-vue'
import { DEFAULT_IMAGE_SIZES, imageSizeLabel } from '../imageStudioOptions'
import { addAdminImageBillingEntry, backupAdminImageAsset, cancelAdminImageJob, confirmAdminImageJobFailed, createAdminImageChannel, createAdminEcommerceTemplate, deleteAdminImageAssets, deleteAdminImageBillingEntry, deleteAdminImageChannel, deleteAdminEcommerceTemplate, discoverAdminImageModels, getAdminEcommerceSettings, getAdminEcommerceStatistics, getAdminImageAssets, getAdminImageAttempts, getAdminImageBasicSettings, getAdminImageBilling, getAdminImageCapabilityMatrix, getAdminImageJob, getAdminImageJobs, getAdminImageLogicalModels, getAdminImagePoints, getAdminImageStorageConfiguration, getAdminImageSummary, grantAdminImagePoints, probeAdminImageChannel, provideAdminImageJobResults, restoreAdminImageAsset, resumeAdminImageJobQuery, retryAdminImageJob, runAdminImageRestoreDrill, saveAdminImageLogicalModel, scanAdminImageBackup, syncAdminImageLogicalModels, toggleAdminImageChannel, updateAdminEcommerceSettings, updateAdminEcommerceTemplate, updateAdminImageBasicSettings, updateAdminImageChannel, updateAdminImagePointsRule, updateAdminImageStorageLifecycle, updateAdminImageStorageVersioning } from '../api'
import type { AdminEcomSettings, AdminEcomStatistics, ChannelCapabilityRow, EcomAdminPackage, EcomAdminPackageSlot, EcomAdminTemplate, EcomPlatformRule, EcomReservedZone, ImageBackupScan, ImageBillingSummary, ImageChannel, ImageJob, ImageJobAttempt, ImageLogicalModel, ImageModelCategory, ImagePointsOverview, ImageStorageConfiguration, ImageStudioDefaults } from '../api'
import { confirmAction, notifyError, notifySuccess, notifyWarning } from '../feedback'
import TablePaginationBar from '../components/ui/TablePaginationBar.vue'

type AdminTab = 'overview' | 'basic' | 'ecom' | 'jobs' | 'attempts' | 'channels' | 'storage' | 'points'
const activeTab = ref<AdminTab>('overview')
const storageWorkspace = ref<'external' | 'backup' | 'billing'>('external')
const backupView = ref<'scan' | 'media'>('scan')
const channelWorkspace = ref<'management' | 'protocols' | 'logical' | 'capabilities'>('management')
const loading = ref(false)
const summary = ref<{ total: number; counts: Record<string, number>; channels: ImageChannel[]; availability: Record<string, unknown> } | null>(null)
const jobs = ref<ImageJob[]>([])
const jobsTotal = ref(0)
const jobsPage = ref(1)
const jobsPageSize = ref(50)
const jobCounts = ref<Record<string, number>>({})
const activeJob = ref<ImageJob | null>(null)
const jobDetailVisible = ref(false)
const jobDetailLoading = ref(false)
const jobActionPending = ref(false)
const reviewProviderTaskId = ref('')
const reviewResultUrls = ref('')
const reviewFailureReason = ref('')
const attempts = ref<ImageJobAttempt[]>([])
const attemptsTotal = ref(0)
const attemptsPage = ref(1)
const attemptsPageSize = ref(50)
const assets = ref<Array<{ id: string; url: string; job_id: string; owner_id: number; storage_key: string; mime: string; bytes: number; width: number | null; height: number | null; exists: boolean; created_at: string | null }>>([])
const assetSummary = ref({ total: 0, total_bytes: 0, storage_mode: 'local' })
const assetsPage = ref(1)
const assetsPageSize = ref(100)
const assetQuery = ref('')
const selectedAssetIds = ref(new Set<string>())
const assetDeletePending = ref(false)
const previewAsset = ref<typeof assets.value[number] | null>(null)
const billingPeriod = ref(new Date().toLocaleDateString('sv-SE', { timeZone: 'Asia/Shanghai' }).slice(0, 7))
const billing = ref<ImageBillingSummary | null>(null)
const billingLoading = ref(false)
const billingSaving = ref(false)
const billingAmount = ref(0)
const billingCurrency = ref('USD')
const billingChannelId = ref('')
const billingReference = ref('')
const imagePoints = ref<ImagePointsOverview | null>(null)
const imagePointsLoading = ref(false)
const imagePointsSaving = ref(false)
const imagePointsGranting = ref(false)
const imagePointsRule = reactive({ enabled: false, default_base_points: 0, quality_multipliers: { auto: 100, low: 50, medium: 100, high: 200 } })
const pointGrant = reactive({ owner_id: 0, amount: 0, note: '' })
const imageBasicLoading = ref(false)
const imageBasicSaving = ref(false)
const imageBasicSettings = reactive<ImageStudioDefaults>({
  default_model_id: '',
  default_size: '1:1',
  default_count: 1,
  default_quality: 'auto',
  default_output_format: 'png',
  default_negative_prompt: '',
  image_retention_enabled: false,
  image_retention_days: 30,
})
const storageConfiguration = ref<ImageStorageConfiguration | null>(null)
const storageLifecycleDays = reactive({ primary: 30, backup: 30 })
const storageGovernanceAction = ref('')
const backupScan = ref<ImageBackupScan | null>(null)
const backupLoading = ref(false)
const backupActionId = ref('')
const restoreDrillLoading = ref(false)
const backupRows = computed(() => backupScan.value?.items.slice(0, 100) || [])
const logicalModels = ref<ImageLogicalModel[]>([])
const logicalModelsLoading = ref(false)
const logicalSyncing = ref(false)
const logicalDrawerVisible = ref(false)
const logicalSaving = ref(false)
const logicalEditing = ref<ImageLogicalModel | null>(null)
const logicalDraft = reactive({ id: '', nickname: '', enabled: true, is_default: false, base_points: 0, supports_reference_image: true, supports_mask: true, max_images_per_job: 4, sizes_text: '', qualities_text: '', formats_text: '', fallback_chain: [] as string[] })
const logicalBindings = ref<ImageLogicalModel['bindings']>([])
const query = ref('')
const status = ref('')
const channelQuery = ref('')
const channelStatus = ref('')
const channelCategory = ref<'' | 'image' | 'text' | 'vision'>('')
const channelDrawerVisible = ref(false)
const channelSection = ref<'overview' | 'config' | 'models'>('overview')
const editing = ref<ImageChannel | null>(null)
const saving = ref(false)
const discoveringModels = ref(false)
const discoveryMessage = ref<{ ok: boolean; text: string } | null>(null)
type ChannelProtocol = ImageChannel['protocol'] | 'fake'
type ChannelModelRoute = ImageChannel['model_routes'][number]
const form = reactive({ name: '', protocol: 'openai' as ChannelProtocol, auth_mode: 'bearer' as ImageChannel['auth_mode'], auth_header: '', auth_prefix: '', create_path: '', edit_path: '', query_path: '', base_url: '', model: 'temu-box-demo', models_text: 'temu-box-demo', api_key: '', cost_per_image: 0, cost_currency: 'USD', enabled: true, priority: 100 })
const modelCategoryOverrides = reactive<Record<string, ImageModelCategory | ''>>({})
const modelRoutes = ref<ChannelModelRoute[]>([])
const routeModel = ref('')
const routeDraft = reactive({ api_format: 'openai' as 'openai' | 'compatible', protocol: '' as '' | ImageChannel['protocol'], create_path: '', edit_path: '', query_path: '', result_field: '', request_template: '', supports_reference_image: true, stream_previews: false })
const protocolDefinitions = [
  { id: 'openai', label: 'OpenAI', description: 'OpenAI Images API，文生图使用 generations，参考图编辑使用 edits。', baseUrl: 'https://api.example.com/v1', modelsPath: '/models', reference: '参考图和遮罩使用 multipart/form-data。' },
  { id: 'sub2api', label: 'sub2api', description: '聚合接口，参考素材通过 JSON image_urls 字段提交。', baseUrl: 'https://gateway.example.com/v1', modelsPath: '/models', reference: '适用于支持 JSON 图生图的 sub2api 网关。' },
  { id: 'stable-diffusion', label: 'Stable Diffusion（SD）', description: 'Automatic1111 / Forge WebUI 图片协议。', baseUrl: 'http://127.0.0.1:7860', modelsPath: '/sdapi/v1/sd-models', reference: '参考图写入 init_images，遮罩用于 img2img 重绘。' },
  { id: 'compatible', label: '通用兼容', description: '采用 OpenAI Images API 请求结构的兼容服务。', baseUrl: 'https://gateway.example.com/v1', modelsPath: '/models', reference: '需要特殊字段时可配置模型级请求模板。' },
] as const
const selectedProtocol = computed(() => protocolDefinitions.find((item) => item.id === form.protocol) || protocolDefinitions[0])
const modelOptions = computed(() => [...new Set([form.model, ...form.models_text.split(/[\n,，]+/).map((model) => model.trim())].filter(Boolean))])
const imageModelOptions = computed(() => modelOptions.value.filter((item) => formModelCategory(item) === 'image'))
const hasImageModelInForm = computed(() => imageModelOptions.value.length > 0)

function autoModelCategory(model: string, protocol: ChannelProtocol = 'openai') {
  const value = model.trim().toLowerCase()
  if (protocol === 'fake' || protocol === 'stable-diffusion') return 'image' as const
  if (['gpt-image', 'dall-e', 'stable-diffusion', 'sdxl', 'flux', 'midjourney', 'imagen', 'ideogram', 'seedream', 'seededit', 'kolors', 'wanx', 'cogview', 'hidream', 'recraft', 'qwen-image', 'image-gen', 'playground', 'nano-banana'].some((item) => value.includes(item))) return 'image' as const
  if (['vision', '-vl', '_vl', 'vl-', 'llava', 'pixtral', 'glm-4v', 'qwen-vl', 'omni'].some((item) => value.includes(item))) return 'vision' as const
  if (['gpt-', 'chatgpt', 'o1-', 'o3-', 'o4-', 'claude', 'gemini', 'deepseek', 'qwen', 'llama', 'mistral', 'mixtral', 'text-', 'embedding', 'rerank', 'tts', 'whisper', 'transcribe', 'speech'].some((item) => value.includes(item))) return 'text' as const
  return 'image' as const
}

function formModelCategory(model: string): ImageModelCategory {
  const override = modelCategoryOverrides[model]
  if (override) return override
  if (form.protocol === 'fake' || form.protocol === 'stable-diffusion') return 'image'
  const existing = editing.value?.model_categories?.[model]
  if (existing?.source === 'auto') return existing.category
  return autoModelCategory(model, form.protocol)
}

function modelCategoryForChannel(channel: Pick<ImageChannel, 'model_categories'>, model: string): ImageModelCategory {
  return channel.model_categories?.[model]?.category || autoModelCategory(model)
}

function channelHasModelCategory(channel: Pick<ImageChannel, 'models' | 'model_categories'>, category: ImageModelCategory) {
  return channel.models.some((model) => modelCategoryForChannel(channel, model) === category)
}

const filteredChannels = computed(() => (summary.value?.channels || []).filter((channel) => {
  if (channelStatus.value === 'enabled' && !channel.enabled) return false
  if (channelStatus.value === 'disabled' && channel.enabled) return false
  if (channelCategory.value && !channelHasModelCategory(channel, channelCategory.value)) return false
  const term = channelQuery.value.trim().toLocaleLowerCase()
  if (!term) return true
  return [channel.name, channel.base_url, channel.provider, channel.model, ...channel.models]
    .some((value) => value.toLocaleLowerCase().includes(term))
}))
const basicModelOptions = computed(() => logicalModels.value.filter((model) => model.enabled))
const selectedBasicModel = computed(() => logicalModels.value.find((model) => model.id === imageBasicSettings.default_model_id))
const basicSizeOptions = computed(() => selectedBasicModel.value?.capabilities.sizes?.length
  ? selectedBasicModel.value.capabilities.sizes
  : DEFAULT_IMAGE_SIZES)
const basicQualityOptions = computed(() => selectedBasicModel.value?.capabilities.qualities?.length
  ? selectedBasicModel.value.capabilities.qualities
  : ['auto', 'low', 'medium', 'high'])
const basicFormatOptions = computed(() => selectedBasicModel.value?.capabilities.output_formats?.length
  ? selectedBasicModel.value.capabilities.output_formats
  : ['png', 'jpeg', 'webp'])
const basicMaxCount = computed(() => Math.min(4, Number(selectedBasicModel.value?.capabilities.max_images_per_job || 4)))
const ecomSettingsLoading = ref(false)
const ecomSettingsSaving = ref(false)
const ecomStatisticsLoading = ref(false)
const ecomStatistics = ref<AdminEcomStatistics | null>(null)
const capabilityRows = ref<ChannelCapabilityRow[]>([])
const capabilityLoading = ref(false)
const ECOM_PLATFORM_NAMES = ['Temu', 'Amazon', 'Shopify', '社媒内容', '通用电商']
const ECOM_SIZE_OPTIONS = ['1:1', '4:3', '3:4', '3:2', '2:3', '16:9', '9:16']
const ECOM_PLATFORM_RULE_DEFAULTS: Record<string, EcomPlatformRule> = {
  Temu: { hero_size: '1:1', detail_size: '3:4', safe_margin_pct: 4, whitespace_pct: 20, reserved_canvas: [1000, 1000], reserved_zones: [] },
  Amazon: { hero_size: '1:1', detail_size: '3:4', safe_margin_pct: 4, whitespace_pct: 22, reserved_canvas: [1000, 1000], reserved_zones: [] },
  Shopify: { hero_size: '1:1', detail_size: '3:4', safe_margin_pct: 5, whitespace_pct: 20, reserved_canvas: [1000, 1000], reserved_zones: [] },
  社媒内容: { hero_size: '1:1', detail_size: '3:4', safe_margin_pct: 6, whitespace_pct: 18, reserved_canvas: [1000, 1000], reserved_zones: [] },
  通用电商: { hero_size: '1:1', detail_size: '3:4', safe_margin_pct: 4, whitespace_pct: 20, reserved_canvas: [1000, 1000], reserved_zones: [] },
}
const ECOM_GROUP_OPTIONS = [
  { value: 'hero', label: '主图' },
  { value: 'detail', label: '详情页' },
  { value: 'marketing', label: '营销图' },
] as const
const ECOM_SECTION_OPTIONS = ECOM_GROUP_OPTIONS
const ECOM_RESERVED_POSITIONS = [
  { value: 'top_left', label: '左上' },
  { value: 'top_center', label: '顶部居中' },
  { value: 'top_right', label: '右上' },
  { value: 'middle_left', label: '左侧居中' },
  { value: 'middle_right', label: '右侧居中' },
  { value: 'bottom_left', label: '左下' },
  { value: 'bottom_center', label: '底部居中' },
  { value: 'bottom_right', label: '右下' },
]
const platformZoneDialogVisible = ref(false)
const platformZoneTarget = ref('')
const platformZoneDraft = reactive<{ reserved_canvas: number[]; reserved_zones: EcomReservedZone[] }>({
  reserved_canvas: [1000, 1000],
  reserved_zones: [],
})

function cloneEcomValue<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T
}

const ecomSettings = reactive<AdminEcomSettings>({
  default_package_key: 'full',
  default_candidate_count: 1,
  analysis_channel_id: '',
  analysis_model: '',
  vision_channel_id: '',
  vision_model: '',
  analysis_path: 'chat/completions',
  qa_enabled: true,
  disabled_template_ids: [],
  disabled_package_keys: [],
  custom_packages: [],
  platform_rules: Object.fromEntries(
    Object.entries(ECOM_PLATFORM_RULE_DEFAULTS).map(([key, value]) => [key, { ...value }]),
  ),
  assistant: { configured: false, reason: '', model: '' },
  templates: [],
  packages: [],
  channels: [],
})
const selectedEcomChannel = computed(() => ecomSettings.channels.find((channel) => channel.id === ecomSettings.analysis_channel_id))
const selectedEcomVisionChannel = computed(() => ecomSettings.channels.find((channel) => channel.id === ecomSettings.vision_channel_id))
const ecomTextChannels = computed(() => ecomSettings.channels.filter((channel) => (
  channel.models.some((model) => ['text', 'vision'].includes(modelCategoryForChannel(channel, model)))
)))
const ecomVisionChannels = computed(() => ecomSettings.channels.filter((channel) => (
  channelHasModelCategory(channel, 'vision')
)))
const ecomModelSuggestions = computed(() => (selectedEcomChannel.value?.models || []).filter((model) => (
  ['text', 'vision'].includes(modelCategoryForChannel(selectedEcomChannel.value!, model))
)))
const ecomVisionModelSuggestions = computed(() => (
  (selectedEcomVisionChannel.value?.models || selectedEcomChannel.value?.models || [])
    .filter((model) => {
      const channel = selectedEcomVisionChannel.value || selectedEcomChannel.value
      return channel ? modelCategoryForChannel(channel, model) === 'vision' : false
    })
))
const ecomEnabledPackages = computed(() => ecomSettings.packages.filter((item) => item.enabled))
const ecomPackageTemplateOptions = computed(() => ecomSettings.templates)
const ecomTemplateDialogVisible = ref(false)
const ecomTemplateSaving = ref(false)
const ecomTemplateEditing = ref<EcomAdminTemplate | null>(null)
const ecomTemplateForm = reactive({
  id: '',
  name: '',
  groups: ['hero'] as Array<'hero' | 'detail' | 'marketing'>,
  keywordsText: '',
  triggersText: '',
  supportsReference: true,
  promptFields: [] as Array<{ key: string; value: string }>,
  variantsJson: '{}',
  defaultsJson: '{}',
  categoryTipsJson: '{}',
  structureSpecJson: '{}',
  examplesText: '',
  antiAiTips: '',
})
const ecomPackageDialogVisible = ref(false)
const ecomPackageSaving = ref(false)
const ecomPackageEditing = ref<EcomAdminPackage | null>(null)
const ecomPackageForm = reactive({
  key: '',
  name: '',
  description: '',
  slots: [] as EcomAdminPackageSlot[],
})
const ecomPackageReadonly = computed(() => ecomPackageEditing.value?.builtin === true)

const sizeLabel = imageSizeLabel

function normalizeBasicSettingsSelection() {
  if (!imageBasicSettings.default_model_id || !basicModelOptions.value.some((model) => model.id === imageBasicSettings.default_model_id)) {
    imageBasicSettings.default_model_id = ''
  }
  if (!basicSizeOptions.value.includes(imageBasicSettings.default_size)) imageBasicSettings.default_size = basicSizeOptions.value[0] || '1:1'
  if (!basicQualityOptions.value.includes(imageBasicSettings.default_quality)) imageBasicSettings.default_quality = basicQualityOptions.value[0] || 'auto'
  if (!basicFormatOptions.value.includes(imageBasicSettings.default_output_format)) imageBasicSettings.default_output_format = basicFormatOptions.value[0] || 'png'
  imageBasicSettings.default_count = Math.max(1, Math.min(Number(imageBasicSettings.default_count || 1), basicMaxCount.value))
  imageBasicSettings.image_retention_days = Math.max(1, Math.min(Number(imageBasicSettings.image_retention_days || 30), 3650))
}

async function loadImageBasicSettings() {
  imageBasicLoading.value = true
  try {
    const [settings] = await Promise.all([
      getAdminImageBasicSettings(),
      loadLogicalModels(),
    ])
    Object.assign(imageBasicSettings, settings)
    normalizeBasicSettingsSelection()
  } catch (error) { notifyError(error) } finally { imageBasicLoading.value = false }
}

async function saveImageBasicSettings() {
  if (imageBasicSaving.value) return
  imageBasicSaving.value = true
  try {
    const saved = await updateAdminImageBasicSettings({ ...imageBasicSettings })
    Object.assign(imageBasicSettings, saved)
    await loadSummary()
    notifySuccess('生图基础配置已保存')
  } catch (error) { notifyError(error) } finally { imageBasicSaving.value = false }
}

async function loadEcomSettings() {
  ecomSettingsLoading.value = true
  ecomStatisticsLoading.value = true
  try {
    const [settings, statistics] = await Promise.all([
      getAdminEcommerceSettings(),
      getAdminEcommerceStatistics(),
    ])
    hydrateEcomSettings(settings)
    ecomStatistics.value = statistics
  } catch (error) { notifyError(error) } finally { ecomSettingsLoading.value = false }
  ecomStatisticsLoading.value = false
}

async function loadCapabilities() {
  capabilityLoading.value = true
  try {
    capabilityRows.value = await getAdminImageCapabilityMatrix()
  } catch (error) { notifyError(error) } finally { capabilityLoading.value = false }
}

function hydrateEcomSettings(settings: AdminEcomSettings) {
  Object.assign(ecomSettings, cloneEcomValue(settings), {
    disabled_template_ids: [...settings.disabled_template_ids],
    disabled_package_keys: [...settings.disabled_package_keys],
    platform_rules: Object.fromEntries(
      Object.entries(settings.platform_rules || {}).map(([key, value]) => [key, cloneEcomValue(value)]),
    ),
    assistant: { ...settings.assistant },
    templates: settings.templates.map((item) => cloneEcomValue(item)),
    packages: settings.packages.map((item) => ({
      ...cloneEcomValue(item),
      slots: item.slots.map((slot) => cloneEcomValue(slot)),
    })),
    custom_packages: settings.custom_packages.map((item) => cloneEcomValue(item)),
    channels: settings.channels.map((item) => ({ ...item, models: [...item.models] })),
  })
  normalizeEcomVisionSelection()
}

function normalizeEcomVisionSelection() {
  const channel = ecomSettings.channels.find((item) => item.id === ecomSettings.vision_channel_id)
  if (!channel || !channelHasModelCategory(channel, 'vision')) {
    ecomSettings.vision_channel_id = ''
    if (ecomSettings.vision_model && !ecomModelSuggestions.value.includes(ecomSettings.vision_model)) {
      ecomSettings.vision_model = ''
    }
    return
  }
  const visionModels = ecomVisionModelSuggestions.value
  if (ecomSettings.vision_model && !visionModels.includes(ecomSettings.vision_model)) {
    ecomSettings.vision_model = ''
  }
  if (!ecomSettings.vision_model && channel.id !== ecomSettings.analysis_channel_id) {
    ecomSettings.vision_model = visionModels[0] || ''
  }
}

function handleEcomAnalysisChannelChange() {
  const channel = selectedEcomChannel.value
  if (channel && ecomSettings.analysis_model && !channel.models.includes(ecomSettings.analysis_model)) {
    ecomSettings.analysis_model = ''
  }
  normalizeEcomVisionSelection()
}

function handleEcomVisionChannelChange() {
  normalizeEcomVisionSelection()
}

function mergeSavedEcomTemplates(saved: AdminEcomSettings) {
  ecomSettings.templates = saved.templates.map((item) => cloneEcomValue(item))
  ecomSettings.disabled_template_ids = [...saved.disabled_template_ids]
  for (const pkg of ecomSettings.packages) {
    for (const slot of pkg.slots) {
      const template = ecomSettings.templates.find((item) => item.id === slot.template_id)
      if (template) slot.template_name = template.name
    }
  }
}

function ecomSettingsPayload(): AdminEcomSettings {
  return {
    ...cloneEcomValue(ecomSettings),
    disabled_template_ids: [...ecomSettings.disabled_template_ids],
    disabled_package_keys: ecomSettings.packages.filter((item) => !item.enabled).map((item) => item.key),
    custom_packages: ecomSettings.packages.filter((item) => !item.builtin).map((item) => ({
      key: item.key,
      name: item.name,
      description: item.description,
      slots: item.slots.map((slot) => ({
        slot_key: slot.slot_key,
        section: slot.section,
        title: slot.title,
        template_id: slot.template_id,
        variant: slot.variant,
        size: slot.size,
      })),
    })),
  }
}

async function saveEcomSettings() {
  if (ecomSettingsSaving.value) return false
  ecomSettingsSaving.value = true
  try {
    const saved = await updateAdminEcommerceSettings(ecomSettingsPayload())
    hydrateEcomSettings(saved)
    notifySuccess('电商套图配置已保存')
    return true
  } catch (error) {
    notifyError(error)
    return false
  } finally {
    ecomSettingsSaving.value = false
  }
}

function openPlatformZoneDialog(platform: string) {
  const rule = ecomSettings.platform_rules[platform] || ECOM_PLATFORM_RULE_DEFAULTS[platform]
  platformZoneTarget.value = platform
  platformZoneDraft.reserved_canvas = [...(rule.reserved_canvas || [1000, 1000])]
  platformZoneDraft.reserved_zones = cloneEcomValue(rule.reserved_zones || [])
  platformZoneDialogVisible.value = true
}

function addPlatformZone() {
  const canvasWidth = Math.max(100, Number(platformZoneDraft.reserved_canvas[0]) || 1000)
  const canvasHeight = Math.max(100, Number(platformZoneDraft.reserved_canvas[1]) || 1000)
  platformZoneDraft.reserved_zones.push({
    id: `zone-${Date.now().toString(36)}`,
    name: '',
    section: 'all',
    position: 'top_right',
    x: Math.round(canvasWidth * 0.75),
    y: 0,
    width: Math.round(canvasWidth * 0.25),
    height: Math.round(canvasHeight * 0.08),
    kind: 'ui',
  })
}

function removePlatformZone(index: number) {
  platformZoneDraft.reserved_zones.splice(index, 1)
}

function applyPlatformZonePosition(zone: EcomReservedZone) {
  const [canvasWidth, canvasHeight] = platformZoneDraft.reserved_canvas
  const [vertical, horizontal = 'center'] = zone.position.split('_')
  zone.x = horizontal === 'left'
    ? 0
    : horizontal === 'right' ? Math.max(0, canvasWidth - zone.width) : Math.max(0, Math.round((canvasWidth - zone.width) / 2))
  zone.y = vertical === 'top'
    ? 0
    : vertical === 'bottom' ? Math.max(0, canvasHeight - zone.height) : Math.max(0, Math.round((canvasHeight - zone.height) / 2))
}

function applyPlatformZones() {
  if (!platformZoneTarget.value) return
  const rule = ecomSettings.platform_rules[platformZoneTarget.value]
  rule.reserved_canvas = [...platformZoneDraft.reserved_canvas]
  rule.reserved_zones = cloneEcomValue(platformZoneDraft.reserved_zones)
  platformZoneDialogVisible.value = false
}

function queryEcomModels(query: string, callback: (items: Array<{ value: string }>) => void) {
  const value = query.trim().toLowerCase()
  callback(
    ecomModelSuggestions.value
      .filter((item) => item.toLowerCase().includes(value))
      .map((item) => ({ value: item })),
  )
}

function queryEcomVisionModels(query: string, callback: (items: Array<{ value: string }>) => void) {
  const value = query.trim().toLowerCase()
  callback(
    ecomVisionModelSuggestions.value
      .filter((item) => item.toLowerCase().includes(value))
      .map((item) => ({ value: item })),
  )
}

function modelCategoryLabel(category?: ImageModelCategory) {
  if (category === 'text') return '文字模型'
  if (category === 'vision') return '视觉模型'
  return '图片模型'
}

function modelCategoryTag(category?: ImageModelCategory): 'primary' | 'warning' | 'success' {
  if (category === 'text') return 'primary'
  if (category === 'vision') return 'warning'
  return 'success'
}

function setModelCategoryOverride(model: string, category: ImageModelCategory | '') {
  if (category) modelCategoryOverrides[model] = category
  else delete modelCategoryOverrides[model]
}

function setEcomTemplateEnabled(templateId: string, value: string | number | boolean) {
  const next = new Set(ecomSettings.disabled_template_ids)
  if (Boolean(value)) next.delete(templateId)
  else next.add(templateId)
  ecomSettings.disabled_template_ids = [...next]
}

function setEcomPackageEnabled(packageKey: string, value: string | number | boolean) {
  const enabled = Boolean(value)
  if (!enabled && ecomEnabledPackages.value.length === 1 && ecomEnabledPackages.value[0]?.key === packageKey) {
    notifyError(new Error('至少保留一个启用的套图方案'))
    return
  }
  const pkg = ecomSettings.packages.find((item) => item.key === packageKey)
  if (!pkg) return
  pkg.enabled = enabled
  const next = new Set(ecomSettings.disabled_package_keys)
  if (enabled) next.delete(packageKey)
  else next.add(packageKey)
  ecomSettings.disabled_package_keys = [...next]
  if (!enabled && ecomSettings.default_package_key === packageKey) {
    ecomSettings.default_package_key = ecomEnabledPackages.value[0]?.key || 'hero'
  }
}

function resetEcomTemplateForm() {
  ecomTemplateForm.id = ''
  ecomTemplateForm.name = ''
  ecomTemplateForm.groups = ['hero']
  ecomTemplateForm.keywordsText = ''
  ecomTemplateForm.triggersText = ''
  ecomTemplateForm.supportsReference = true
  ecomTemplateForm.promptFields = []
  ecomTemplateForm.variantsJson = '{}'
  ecomTemplateForm.defaultsJson = '{}'
  ecomTemplateForm.categoryTipsJson = '{}'
  ecomTemplateForm.structureSpecJson = '{}'
  ecomTemplateForm.examplesText = ''
  ecomTemplateForm.antiAiTips = ''
}

function openEcomTemplateDialog(template?: EcomAdminTemplate) {
  resetEcomTemplateForm()
  ecomTemplateEditing.value = template || null
  if (template) {
    ecomTemplateForm.id = template.id
    ecomTemplateForm.name = template.name
    ecomTemplateForm.groups = [...template.groups]
    ecomTemplateForm.keywordsText = template.keywords.join(', ')
    ecomTemplateForm.triggersText = template.trigger_phrases.join('\n')
    ecomTemplateForm.supportsReference = template.supports_image_reference
    ecomTemplateForm.promptFields = Object.entries(template.prompt_template || {}).map(([key, value]) => ({ key, value }))
    ecomTemplateForm.variantsJson = JSON.stringify(template.variants || {}, null, 2)
    ecomTemplateForm.defaultsJson = JSON.stringify(template.defaults || {}, null, 2)
    ecomTemplateForm.categoryTipsJson = JSON.stringify(template.category_tips || {}, null, 2)
    ecomTemplateForm.structureSpecJson = JSON.stringify(template.structure_spec || {}, null, 2)
    ecomTemplateForm.examplesText = (template.examples || []).join('\n')
    ecomTemplateForm.antiAiTips = template.anti_ai_tips || ''
  } else {
    ecomTemplateForm.promptFields = [
      { key: 'type', value: 'e-commerce product image' },
      { key: 'subject', value: '{product_description}' },
      { key: 'background', value: '{bg} studio background' },
      { key: 'composition', value: 'centered product with generous negative space' },
    ]
  }
  ecomTemplateDialogVisible.value = true
}

function addEcomPromptField() {
  ecomTemplateForm.promptFields.push({ key: '', value: '' })
}

function removeEcomPromptField(index: number) {
  ecomTemplateForm.promptFields.splice(index, 1)
}

function parseEcomJsonObject(value: string, label: string): Record<string, unknown> {
  let parsed: unknown
  try {
    parsed = JSON.parse(value.trim() || '{}')
  } catch {
    throw new Error(`${label}不是有效的 JSON`)
  }
  if (!parsed || Array.isArray(parsed) || typeof parsed !== 'object') {
    throw new Error(`${label}必须是 JSON 对象`)
  }
  return parsed as Record<string, unknown>
}

async function saveEcomTemplate() {
  if (ecomTemplateSaving.value) return
  const templateId = (ecomTemplateEditing.value?.id || ecomTemplateForm.id).trim().toLowerCase()
  const name = ecomTemplateForm.name.trim()
  if (!templateId) return notifyError(new Error('请输入模板 ID'))
  if (!name) return notifyError(new Error('请输入模板名称'))
  if (!ecomTemplateForm.groups.length) return notifyError(new Error('请选择模板分组'))
  let promptTemplate: Record<string, string>
  try {
    promptTemplate = {}
    for (const field of ecomTemplateForm.promptFields) {
      const key = field.key.trim()
      if (!key) continue
      if (Object.prototype.hasOwnProperty.call(promptTemplate, key)) {
        throw new Error(`提示词字段重复：${key}`)
      }
      promptTemplate[key] = field.value
    }
    if (!Object.keys(promptTemplate).length) throw new Error('请至少填写一个提示词字段')
    const payload = {
      id: templateId,
      name,
      groups: [...ecomTemplateForm.groups],
      keywords: ecomTemplateForm.keywordsText.split(/[\n,，]+/).map((item) => item.trim()).filter(Boolean),
      trigger_phrases: ecomTemplateForm.triggersText.split(/\n+/).map((item) => item.trim()).filter(Boolean),
      supports_image_reference: ecomTemplateForm.supportsReference,
      prompt_template: promptTemplate,
      variants: parseEcomJsonObject(ecomTemplateForm.variantsJson, '风格变体'),
      defaults: parseEcomJsonObject(ecomTemplateForm.defaultsJson, '默认字段'),
      category_tips: parseEcomJsonObject(ecomTemplateForm.categoryTipsJson, '类目提示'),
      structure_spec: parseEcomJsonObject(ecomTemplateForm.structureSpecJson, '动态结构'),
      examples: ecomTemplateForm.examplesText.split(/\n+/).map((item) => item.trim()).filter(Boolean),
      anti_ai_tips: ecomTemplateForm.antiAiTips.trim(),
    }
    ecomTemplateSaving.value = true
    const saved = ecomTemplateEditing.value
      ? await updateAdminEcommerceTemplate(templateId, payload)
      : await createAdminEcommerceTemplate(payload)
    mergeSavedEcomTemplates(saved)
    ecomTemplateDialogVisible.value = false
    notifySuccess(ecomTemplateEditing.value ? '电商模板已更新' : '电商模板已创建')
  } catch (error) {
    notifyError(error instanceof Error ? error : new Error(String(error)))
  } finally {
    ecomTemplateSaving.value = false
  }
}

async function resetOrDeleteEcomTemplate(template: EcomAdminTemplate) {
  const custom = template.custom
  const action = custom ? '删除' : '恢复默认'
  if (!await confirmAction(`${action}模板「${template.name}」？`, `${action}模板`)) return
  try {
    const saved = await deleteAdminEcommerceTemplate(template.id)
    mergeSavedEcomTemplates(saved)
    notifySuccess(custom ? '自定义模板已删除' : '内置模板已恢复默认')
  } catch (error) {
    notifyError(error)
  }
}

function resetEcomPackageForm() {
  ecomPackageForm.key = ''
  ecomPackageForm.name = ''
  ecomPackageForm.description = ''
  ecomPackageForm.slots = []
}

function openEcomPackageDialog(pkg?: EcomAdminPackage) {
  resetEcomPackageForm()
  ecomPackageEditing.value = pkg || null
  if (pkg) {
    ecomPackageForm.key = pkg.key
    ecomPackageForm.name = pkg.name
    ecomPackageForm.description = pkg.description
    ecomPackageForm.slots = pkg.slots.map((slot) => ({ ...slot }))
  } else {
    ecomPackageForm.key = `custom-${Date.now().toString(36).slice(-5)}`
  }
  ecomPackageDialogVisible.value = true
}

function addEcomPackageSlot() {
  const template = ecomPackageTemplateOptions.value.find((item) => item.enabled) || ecomPackageTemplateOptions.value[0]
  if (!template) return notifyError(new Error('请先启用至少一个电商模板'))
  const section = template.groups[0] || 'hero'
  const suffix = Math.random().toString(36).slice(2, 7)
  ecomPackageForm.slots.push({
    slot_key: `${section}-pkg-${ecomPackageForm.key || 'custom'}-${suffix}`,
    section,
    title: template.name,
    template_id: template.id,
    template_name: template.name,
    variant: '',
    size: section === 'detail' ? '3:4' : '1:1',
  })
}

function removeEcomPackageSlot(index: number) {
  ecomPackageForm.slots.splice(index, 1)
}

function applyEcomPackageTemplate(slot: EcomAdminPackageSlot) {
  const template = ecomSettings.templates.find((item) => item.id === slot.template_id)
  if (!template) return
  slot.title = template.name
  slot.section = template.groups[0] || 'hero'
  slot.variant = ''
  slot.size = slot.section === 'detail' ? '3:4' : '1:1'
  slot.template_name = template.name
}

async function saveEcomPackageDraft() {
  if (ecomPackageSaving.value || ecomPackageReadonly.value) return
  const key = ecomPackageForm.key.trim().toLowerCase()
  const name = ecomPackageForm.name.trim()
  if (!/^[a-z0-9][a-z0-9_-]{1,63}$/.test(key)) {
    return notifyError(new Error('方案 ID 只能包含小写字母、数字、连字符和下划线'))
  }
  if (!name) return notifyError(new Error('请输入方案名称'))
  if (!ecomPackageForm.slots.length) return notifyError(new Error('请至少添加一个槽位'))
  if (ecomSettings.packages.some((item) => item.key === key && item.key !== ecomPackageEditing.value?.key)) {
    return notifyError(new Error(`方案 ID 已存在：${key}`))
  }
  const editingKey = ecomPackageEditing.value?.key
  const nextPackage: EcomAdminPackage = {
    key,
    name,
    description: ecomPackageForm.description.trim(),
    enabled: ecomPackageEditing.value?.enabled !== false,
    builtin: false,
    slots: ecomPackageForm.slots.map((slot) => ({
      ...slot,
      title: slot.title.trim() || ecomSettings.templates.find((item) => item.id === slot.template_id)?.name || slot.title,
      template_name: ecomSettings.templates.find((item) => item.id === slot.template_id)?.name,
    })),
  }
  if (editingKey) {
    const index = ecomSettings.packages.findIndex((item) => item.key === editingKey)
    if (index < 0) return notifyError(new Error('自定义套图方案不存在'))
    ecomSettings.packages.splice(index, 1, nextPackage)
  } else {
    ecomSettings.packages.push(nextPackage)
  }
  if (nextPackage.enabled) {
    ecomSettings.disabled_package_keys = ecomSettings.disabled_package_keys.filter((item) => item !== key)
  }
  ecomPackageSaving.value = true
  const saved = await saveEcomSettings()
  ecomPackageSaving.value = false
  if (saved) {
    ecomPackageDialogVisible.value = false
    notifySuccess(editingKey ? '套图方案已更新' : '套图方案已创建')
  } else {
    await loadEcomSettings()
  }
}

async function deleteEcomPackage(pkg: EcomAdminPackage) {
  if (pkg.builtin) return
  if (!await confirmAction(`删除套图方案「${pkg.name}」？`, '删除套图方案')) return
  const previous = cloneEcomValue(ecomSettings.packages)
  const previousDefault = ecomSettings.default_package_key
  const previousDisabled = [...ecomSettings.disabled_package_keys]
  ecomSettings.packages = ecomSettings.packages.filter((item) => item.key !== pkg.key)
  ecomSettings.disabled_package_keys = ecomSettings.disabled_package_keys.filter((item) => item !== pkg.key)
  if (ecomSettings.default_package_key === pkg.key) {
    ecomSettings.default_package_key = ecomEnabledPackages.value[0]?.key || 'hero'
  }
  const saved = await saveEcomSettings()
  if (!saved) {
    ecomSettings.packages = previous
    ecomSettings.default_package_key = previousDefault
    ecomSettings.disabled_package_keys = previousDisabled
  }
}

watch(() => imageBasicSettings.default_model_id, () => {
  normalizeBasicSettingsSelection()
})

async function loadSummary() {
  loading.value = true
  try { summary.value = await getAdminImageSummary() } catch (error) { notifyError(error) } finally { loading.value = false }
}

async function loadImagePoints() {
  imagePointsLoading.value = true
  try {
    imagePoints.value = await getAdminImagePoints()
    Object.assign(imagePointsRule, imagePoints.value.rule, { quality_multipliers: { ...imagePoints.value.rule.quality_multipliers } })
  } catch (error) { notifyError(error) } finally { imagePointsLoading.value = false }
}

async function saveImagePointsRule() {
  imagePointsSaving.value = true
  try {
    await updateAdminImagePointsRule(imagePointsRule)
    await Promise.all([loadImagePoints(), loadSummary()])
    notifySuccess('生图积分规则已保存')
  } catch (error) { notifyError(error) } finally { imagePointsSaving.value = false }
}

async function grantPoints() {
  if (!Number.isInteger(pointGrant.owner_id) || pointGrant.owner_id <= 0 || !Number.isInteger(pointGrant.amount) || pointGrant.amount <= 0 || !pointGrant.note.trim()) {
    return notifyError(new Error('请填写有效用户 ID、正整数积分和备注'))
  }
  if (!await confirmAction(`向用户 ID ${pointGrant.owner_id} 赠送 ${pointGrant.amount} 分？`, '确认赠送生图积分')) return
  imagePointsGranting.value = true
  try {
    await grantAdminImagePoints({ ...pointGrant, note: pointGrant.note.trim(), request_key: crypto.randomUUID() })
    pointGrant.amount = 0
    pointGrant.note = ''
    await loadImagePoints()
    notifySuccess('生图积分已入账')
  } catch (error) { notifyError(error) } finally { imagePointsGranting.value = false }
}

async function loadLogicalModels() {
  logicalModelsLoading.value = true
  try { logicalModels.value = await getAdminImageLogicalModels() } catch (error) { notifyError(error) } finally { logicalModelsLoading.value = false }
}

async function syncLogicalModels() {
  logicalSyncing.value = true
  try {
    logicalModels.value = await syncAdminImageLogicalModels()
    await loadSummary()
    notifySuccess('逻辑模型已按渠道模型目录同步')
  } catch (error) { notifyError(error) } finally { logicalSyncing.value = false }
}

function openLogicalEditor(model: ImageLogicalModel) {
  logicalEditing.value = model
  Object.assign(logicalDraft, {
    id: model.id,
    nickname: model.nickname,
    enabled: model.enabled,
    is_default: model.is_default,
    base_points: model.base_points,
    supports_reference_image: model.capabilities.supports_reference_image !== false,
    supports_mask: model.capabilities.supports_mask !== false,
    max_images_per_job: model.capabilities.max_images_per_job || 4,
    sizes_text: (model.capabilities.sizes || []).join(', '),
    qualities_text: (model.capabilities.qualities || []).join(', '),
    formats_text: (model.capabilities.output_formats || []).join(', '),
    fallback_chain: [...model.fallback_chain],
  })
  logicalBindings.value = model.bindings.map((binding) => ({ ...binding }))
  logicalDrawerVisible.value = true
}

function parseList(value: string) {
  return [...new Set(value.split(/[,，\s]+/).map((item) => item.trim()).filter(Boolean))]
}

async function saveLogicalModel() {
  if (!logicalEditing.value || logicalSaving.value) return
  logicalSaving.value = true
  const capabilities = {
    supports_reference_image: logicalDraft.supports_reference_image,
    supports_mask: logicalDraft.supports_mask,
    max_images_per_job: logicalDraft.max_images_per_job,
    sizes: parseList(logicalDraft.sizes_text),
    qualities: parseList(logicalDraft.qualities_text),
    output_formats: parseList(logicalDraft.formats_text),
  }
  try {
    const saved = await saveAdminImageLogicalModel({
      ...logicalEditing.value,
      nickname: logicalDraft.nickname.trim(),
      enabled: logicalDraft.enabled,
      is_default: logicalDraft.is_default,
      base_points: logicalDraft.base_points,
      capabilities,
      fallback_chain: logicalDraft.fallback_chain,
      bindings: logicalBindings.value,
    })
    logicalModels.value = logicalModels.value.map((item) => item.id === saved.id ? saved : { ...item, is_default: saved.is_default ? false : item.is_default })
    logicalDrawerVisible.value = false
    await loadSummary()
    notifySuccess('逻辑模型配置已保存')
  } catch (error) { notifyError(error) } finally { logicalSaving.value = false }
}

async function loadJobs() {
  loading.value = true
  try {
    const data = await getAdminImageJobs({ query: query.value, status: status.value, page: jobsPage.value, page_size: jobsPageSize.value })
    jobs.value = data.items
    jobsTotal.value = data.total
    jobCounts.value = data.counts
  } catch (error) { notifyError(error) } finally { loading.value = false }
}

async function openJobDetails(job: ImageJob) {
  activeJob.value = job
  jobDetailVisible.value = true
  jobDetailLoading.value = true
  try {
    activeJob.value = await getAdminImageJob(job.id)
    const attempts = activeJob.value.attempts || []
    const latest = attempts[attempts.length - 1]
    reviewProviderTaskId.value = typeof latest?.provider_task_id === 'string' ? latest.provider_task_id : ''
    reviewResultUrls.value = ''
    reviewFailureReason.value = ''
  } catch (error) { notifyError(error) } finally { jobDetailLoading.value = false }
}

async function runJobAction(action: 'cancel' | 'retry', job = activeJob.value) {
  if (!job || jobActionPending.value) return
  const title = action === 'cancel' ? '确认取消该生图任务？' : '确认重新提交该任务？'
  if (!await confirmAction(title, action === 'cancel' ? '取消任务' : '重试任务')) return
  jobActionPending.value = true
  try {
    const updated = action === 'cancel' ? await cancelAdminImageJob(job.id) : await retryAdminImageJob(job.id)
    activeJob.value = await getAdminImageJob(updated.id)
    await loadJobs()
    await loadSummary()
    notifySuccess(action === 'cancel' ? '任务已取消' : '已创建重试任务')
  } catch (error) { notifyError(error) } finally { jobActionPending.value = false }
}

function changeJobFilter() {
  jobsPage.value = 1
  void loadJobs()
}

async function refreshActiveJob(jobId = activeJob.value?.id) {
  if (!jobId) return
  try {
    activeJob.value = await getAdminImageJob(jobId)
    await Promise.all([loadJobs(), loadSummary()])
  } catch (error) { notifyError(error) }
}

async function confirmReviewFailed() {
  const job = activeJob.value
  const reason = reviewFailureReason.value.trim()
  if (!job || !reason) return notifyError(new Error('请先填写人工核对结论'))
  if (!await confirmAction('确认上游未创建成功并将任务标记为失败？这会解除待核对状态。', '确认任务失败')) return
  jobActionPending.value = true
  try {
    await confirmAdminImageJobFailed(job.id, reason)
    await refreshActiveJob(job.id)
    notifySuccess('任务已核对并标记为失败')
  } catch (error) { notifyError(error) } finally { jobActionPending.value = false }
}

async function provideReviewResults() {
  const job = activeJob.value
  const urls = reviewResultUrls.value.split(/\r?\n/).map((item) => item.trim()).filter(Boolean)
  if (!job || !urls.length) return notifyError(new Error('请填写至少一个上游图片 HTTPS 地址'))
  if (!await confirmAction(`服务器将重新下载并保存 ${urls.length} 张图片，确认补录到此任务？`, '补录生图结果')) return
  jobActionPending.value = true
  try {
    await provideAdminImageJobResults(job.id, urls, reviewFailureReason.value.trim())
    await refreshActiveJob(job.id)
    notifySuccess('结果已重新下载并保存到本地任务')
  } catch (error) { notifyError(error) } finally { jobActionPending.value = false }
}

async function resumeReviewQuery() {
  const job = activeJob.value
  if (!job) return
  jobActionPending.value = true
  try {
    const result = await resumeAdminImageJobQuery(job.id, reviewProviderTaskId.value.trim())
    await refreshActiveJob(job.id)
    if (result.status === 'needs_review') notifyWarning(result.message)
    else notifySuccess(result.message)
  } catch (error) { notifyError(error) } finally { jobActionPending.value = false }
}

async function loadAttempts() {
  loading.value = true
  try {
    const data = await getAdminImageAttempts({ query: query.value, status: status.value, limit: attemptsPageSize.value, offset: (attemptsPage.value - 1) * attemptsPageSize.value })
    attempts.value = data.items
    attemptsTotal.value = data.total
  } catch (error) { notifyError(error) } finally { loading.value = false }
}

function changeAttemptFilter() {
  attemptsPage.value = 1
  void loadAttempts()
}

function fallbackThumbnailToOriginal(event: Event, originalUrl: string) {
  const image = event.target
  if (!(image instanceof HTMLImageElement) || image.dataset.thumbnailFallback === '1') return
  image.dataset.thumbnailFallback = '1'
  image.src = originalUrl
}

function previewAttemptAsset(asset: ImageJobAttempt['assets'][number], attempt: ImageJobAttempt) {
  previewAsset.value = {
    ...asset,
    job_id: attempt.job_id,
    owner_id: attempt.owner_id,
    storage_key: '',
    exists: true,
    created_at: attempt.created_at,
  }
}

async function loadAssets() {
  loading.value = true
  try {
    const data = await getAdminImageAssets(assetsPageSize.value, (assetsPage.value - 1) * assetsPageSize.value, assetQuery.value)
    assets.value = data.items
    assetSummary.value = { total: data.total, total_bytes: data.total_bytes, storage_mode: data.storage_mode }
    selectedAssetIds.value = new Set([...selectedAssetIds.value].filter((id) => data.items.some((asset) => asset.id === id)))
  } catch (error) { notifyError(error) } finally { loading.value = false }
}

function toggleAssetSelection(assetId: string) {
  const next = new Set(selectedAssetIds.value)
  if (next.has(assetId)) next.delete(assetId)
  else next.add(assetId)
  selectedAssetIds.value = next
}

function togglePageAssetSelection() {
  const pageIds = assets.value.map((asset) => asset.id)
  const allSelected = pageIds.length > 0 && pageIds.every((id) => selectedAssetIds.value.has(id))
  const next = new Set(selectedAssetIds.value)
  for (const id of pageIds) allSelected ? next.delete(id) : next.add(id)
  selectedAssetIds.value = next
}

async function deleteSelectedAssets() {
  const ids = [...selectedAssetIds.value]
  if (!ids.length || assetDeletePending.value || !await confirmAction(`软删除 ${ids.length} 个生图结果并清理主备对象？`, '批量删除生图结果')) return
  assetDeletePending.value = true
  try {
    const result = await deleteAdminImageAssets(ids)
    selectedAssetIds.value = new Set()
    await loadAssets()
    if (result.errors.length) notifyError(new Error(`已标记删除 ${result.deleted} 个对象，但有 ${result.errors.length} 个文件清理失败`))
    else notifySuccess(`已删除 ${result.deleted} 个生图结果`)
  } catch (error) { notifyError(error) } finally { assetDeletePending.value = false }
}

function searchAssets() {
  assetsPage.value = 1
  void loadAssets()
}

async function loadStorageConfiguration() {
  try {
    storageConfiguration.value = await getAdminImageStorageConfiguration()
    storageLifecycleDays.primary = storageConfiguration.value.primary.governance.noncurrent_version_expiration_days || 30
    storageLifecycleDays.backup = storageConfiguration.value.backup.governance.noncurrent_version_expiration_days || 30
  } catch (error) { notifyError(error) }
}

async function toggleStorageVersioning(target: 'primary' | 'backup') {
  if (storageGovernanceAction.value || !storageConfiguration.value) return
  const storage = storageConfiguration.value[target]
  const configured = target === 'primary' ? storageConfiguration.value.primary.active : storageConfiguration.value.backup.configured
  if (!configured) return
  const enabled = storage.governance.versioning !== 'enabled'
  storageGovernanceAction.value = `${target}:versioning`
  try {
    const result = await updateAdminImageStorageVersioning(target, enabled)
    storageConfiguration.value[target].governance = result.governance
    notifySuccess(`${target === 'primary' ? '主桶' : '备份桶'}版本保留已${enabled ? '启用' : '暂停'}`)
  } catch (error) { notifyError(error) } finally { storageGovernanceAction.value = '' }
}

async function saveStorageLifecycle(target: 'primary' | 'backup', days: number | null = storageLifecycleDays[target]) {
  if (storageGovernanceAction.value || !storageConfiguration.value) return
  const storage = storageConfiguration.value[target]
  const configured = target === 'primary' ? storageConfiguration.value.primary.active : storageConfiguration.value.backup.configured
  if (!configured) return
  if (days !== null && (!Number.isInteger(days) || days < 1 || days > 3650)) return notifyError(new Error('保留天数需要是 1 到 3650 的整数'))
  storageGovernanceAction.value = `${target}:lifecycle`
  try {
    const result = await updateAdminImageStorageLifecycle(target, days)
    storageConfiguration.value[target].governance = result.governance
    storageLifecycleDays[target] = result.governance.noncurrent_version_expiration_days || 30
    notifySuccess(`${target === 'primary' ? '主桶' : '备份桶'}生命周期规则已更新`)
  } catch (error) { notifyError(error) } finally { storageGovernanceAction.value = '' }
}

async function loadBackupScan() {
  backupLoading.value = true
  try { backupScan.value = await scanAdminImageBackup() } catch (error) { notifyError(error) } finally { backupLoading.value = false }
}

async function backupAsset(assetId: string) {
  if (backupActionId.value) return
  backupActionId.value = assetId
  try {
    await backupAdminImageAsset(assetId)
    await loadBackupScan()
    notifySuccess('对象已复制到备份桶并完成大小复核')
  } catch (error) { notifyError(error) } finally { backupActionId.value = '' }
}

async function restoreAsset(assetId: string) {
  if (backupActionId.value || !await confirmAction('将使用备份桶对象覆盖主存储中的同一结果对象。确认继续？', '恢复生图对象')) return
  backupActionId.value = assetId
  try {
    await restoreAdminImageAsset(assetId)
    await loadBackupScan()
    notifySuccess('对象已恢复并完成校验')
  } catch (error) { notifyError(error) } finally { backupActionId.value = '' }
}

async function runRestoreDrill() {
  if (restoreDrillLoading.value || !await confirmAction('将在独立恢复桶写入临时测试图片，校验 SHA-256 后删除临时对象。', '运行恢复隔离演练')) return
  restoreDrillLoading.value = true
  try {
    const result = await runAdminImageRestoreDrill()
    notifySuccess(`恢复桶 SHA-256 校验通过，${result.bytes} 字节临时对象已清理`)
  } catch (error) { notifyError(error) } finally { restoreDrillLoading.value = false }
}

async function changeStorageWorkspace(tab: string) {
  storageWorkspace.value = tab as typeof storageWorkspace.value
  if (storageWorkspace.value === 'external') await loadStorageConfiguration()
  else if (storageWorkspace.value === 'backup') await Promise.all([loadStorageConfiguration(), backupView.value === 'scan' ? loadBackupScan() : loadAssets()])
  else await loadBilling()
}

async function changeBackupView(tab: string) {
  backupView.value = tab as typeof backupView.value
  if (backupView.value === 'scan') await loadBackupScan()
  else await loadAssets()
}

async function loadBilling() {
  billingLoading.value = true
  try { billing.value = await getAdminImageBilling(billingPeriod.value) } catch (error) { notifyError(error) } finally { billingLoading.value = false }
}

async function addBillingEntry() {
  if (!billingChannelId.value || billingAmount.value <= 0 || !billingReference.value.trim()) return notifyError(new Error('请选择渠道并填写账单金额和说明'))
  billingSaving.value = true
  try {
    await addAdminImageBillingEntry({
      period: billingPeriod.value,
      channel_id: billingChannelId.value,
      currency: billingCurrency.value.toUpperCase(),
      amount_cents: Math.round(Number(billingAmount.value) * 100),
      reference: billingReference.value.trim(),
    })
    billingAmount.value = 0
    billingReference.value = ''
    await loadBilling()
    notifySuccess('供应商账单已录入')
  } catch (error) { notifyError(error) } finally { billingSaving.value = false }
}

async function removeBillingEntry(entryId: string, reference: string) {
  if (!await confirmAction(`删除账单记录「${reference}」？`, '删除供应商账单')) return
  try {
    await deleteAdminImageBillingEntry(entryId)
    await loadBilling()
    notifySuccess('账单记录已删除')
  } catch (error) { notifyError(error) }
}

function money(cents: number) {
  return (Number(cents || 0) / 100).toFixed(2)
}

function exportMediaManifest() {
  const rows = assets.value.map(({ id, job_id, mime, bytes, width, height, exists, created_at }) => ({ id, job_id, mime, bytes, width, height, exists, created_at }))
  const blob = new Blob([JSON.stringify({ exported_at: new Date().toISOString(), storage_mode: assetSummary.value.storage_mode, page: assetsPage.value, total: assetSummary.value.total, items: rows }, null, 2)], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `生图媒体清单-${new Date().toISOString().slice(0, 10)}.json`
  link.click()
  URL.revokeObjectURL(url)
}

function exportBackupManifest() {
  const scan = backupScan.value
  if (!scan) return
  const blob = new Blob([JSON.stringify({ exported_at: new Date().toISOString(), limit: scan.limit, total_assets: scan.total_assets, truncated: scan.truncated, items: scan.items, primary_orphans: scan.primary_orphans, backup_orphans: scan.backup_orphans }, null, 2)], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `生图备份清单-${new Date().toISOString().slice(0, 10)}.json`
  link.click()
  URL.revokeObjectURL(url)
}

function openCreate(defaultProtocol: ChannelProtocol = 'openai') {
  editing.value = null
  discoveryMessage.value = null
  Object.assign(form, { name: '', protocol: defaultProtocol, auth_mode: defaultProtocol === 'stable-diffusion' || defaultProtocol === 'fake' ? 'none' : 'bearer', auth_header: '', auth_prefix: '', create_path: '', edit_path: '', query_path: '', base_url: '', model: defaultProtocol === 'fake' ? 'temu-box-demo' : '', models_text: defaultProtocol === 'fake' ? 'temu-box-demo' : '', api_key: '', cost_per_image: 0, cost_currency: 'USD', enabled: true, priority: 100 })
  for (const model of Object.keys(modelCategoryOverrides)) delete modelCategoryOverrides[model]
  modelRoutes.value = []
  routeModel.value = ''
  loadRouteDraft('')
  channelSection.value = 'config'
  channelWorkspace.value = 'management'
  channelDrawerVisible.value = true
}

function openEdit(channel: ImageChannel) {
  editing.value = channel
  discoveryMessage.value = null
  Object.assign(form, { name: channel.name, protocol: channel.provider === 'fake' ? 'fake' : channel.protocol || 'openai', auth_mode: channel.auth_mode || 'bearer', auth_header: channel.auth_header || '', auth_prefix: channel.auth_prefix || '', create_path: channel.create_path || '', edit_path: channel.edit_path || '', query_path: channel.query_path || '', base_url: channel.base_url, model: channel.model, models_text: (channel.models?.length ? channel.models : [channel.model]).join('\n'), api_key: '', cost_per_image: channel.cost_per_image_cents / 100, cost_currency: channel.cost_currency || 'USD', enabled: channel.enabled, priority: channel.priority })
  for (const model of Object.keys(modelCategoryOverrides)) delete modelCategoryOverrides[model]
  Object.assign(modelCategoryOverrides, channel.model_category_overrides || {})
  modelRoutes.value = [...(channel.model_routes || [])]
  routeModel.value = imageModelOptions.value[0] || ''
  loadRouteDraft(routeModel.value)
  channelSection.value = 'config'
  channelDrawerVisible.value = true
}

function openDetails(channel: ImageChannel) {
  openEdit(channel)
  channelSection.value = 'overview'
}

async function saveChannel() {
  saving.value = true
  try {
    const payload = {
      name: form.name,
      provider: form.protocol === 'fake' ? 'fake' : 'openai-compatible',
      protocol: form.protocol === 'fake' ? 'openai' : form.protocol,
      auth_mode: form.auth_mode,
      auth_header: form.auth_header,
      auth_prefix: form.auth_prefix,
      create_path: form.create_path,
      edit_path: form.edit_path,
      query_path: form.query_path,
      model_routes: modelRoutes.value.filter((route) => formModelCategory(route.model) === 'image'),
      cost_per_image_cents: Math.round(form.cost_per_image * 100),
      cost_currency: form.cost_currency.toUpperCase(),
      base_url: form.base_url,
      model: form.model,
      models: modelOptions.value,
      model_categories: Object.fromEntries(
        Object.entries(modelCategoryOverrides).filter(([item]) => modelOptions.value.includes(item)),
      ),
      enabled: form.enabled,
      priority: form.priority,
      ...(form.api_key ? { api_key: form.api_key } : {}),
    }
    const saved = editing.value
      ? await updateAdminImageChannel(editing.value.id, payload)
      : await createAdminImageChannel(payload)
    editing.value = saved
    Object.assign(form, { ...form, api_key: '', models_text: saved.models.join('\n') })
    for (const model of Object.keys(modelCategoryOverrides)) delete modelCategoryOverrides[model]
    Object.assign(modelCategoryOverrides, saved.model_category_overrides || {})
    channelSection.value = 'overview'
    notifySuccess('生图渠道已保存')
    await loadSummary()
  } catch (error) { notifyError(error) } finally { saving.value = false }
}

async function discoverModels() {
  if (form.protocol === 'fake') return
  discoveringModels.value = true
  discoveryMessage.value = null
  try {
    const result = await discoverAdminImageModels({
      base_url: form.base_url,
      api_key: form.api_key,
      channel_id: editing.value?.id,
      protocol: form.protocol,
      auth_mode: form.auth_mode,
      auth_header: form.auth_header,
      auth_prefix: form.auth_prefix,
    })
    if (!result.models.length) {
      discoveryMessage.value = { ok: false, text: '没有探测到可用模型。' }
      return
    }
    form.models_text = result.models.join('\n')
    if (!result.models.includes(form.model)) form.model = result.models[0] || ''
    discoveryMessage.value = { ok: true, text: `已从 ${result.endpoint} 探测到 ${result.count} 个模型，可继续手动调整。` }
  } catch (error) {
    discoveryMessage.value = { ok: false, text: error instanceof Error ? error.message : '模型探测失败。' }
  } finally { discoveringModels.value = false }
}

async function toggle(channel: ImageChannel) {
  try { await toggleAdminImageChannel(channel.id, !channel.enabled); await loadSummary(); notifySuccess(channel.enabled ? '渠道已停用' : '渠道已启用') } catch (error) { notifyError(error) }
}

async function probe(channel: ImageChannel, syncModels = false) {
  try {
    const result = await probeAdminImageChannel(channel.id, syncModels)
    if (result.ok) notifySuccess(result.message)
    else notifyWarning(result.message)
    if (editing.value?.id === channel.id) {
      editing.value = result.channel
      form.models_text = result.channel.models.join('\n')
      form.model = result.channel.model
    }
    await loadSummary()
  } catch (error) { notifyError(error) }
}

async function remove(channel: ImageChannel) {
  if (!await confirmAction(`删除生图渠道「${channel.name}」？`, '确认删除')) return
  try { await deleteAdminImageChannel(channel.id); await loadSummary(); notifySuccess('渠道已删除') } catch (error) { notifyError(error) }
}

function providerLabel(channel: ImageChannel) {
  if (channel.provider === 'fake') return '本地模拟'
  if (channel.protocol === 'openai' && (
    channelHasModelCategory(channel, 'text') || channelHasModelCategory(channel, 'vision')
  )) return 'OpenAI 兼容'
  return ({ openai: 'OpenAI Images', sub2api: 'sub2api', 'stable-diffusion': 'Stable Diffusion', compatible: '通用兼容' } as Record<string, string>)[channel.protocol] || 'OpenAI Images'
}

function channelCatalogStatus(channel: ImageChannel) {
  if (channel.last_probe_ok === true) return '目录已同步'
  if (channel.last_probe_ok === false && channel.models.length) return '目录未同步'
  if (channel.last_probe_ok === false) return '探测失败'
  return '未探测'
}

function percentLabel(value: number | undefined) {
  return `${Math.round(Number(value || 0) * 100)}%`
}

function secondsLabel(value: number | null | undefined) {
  if (value === null || value === undefined) return '—'
  return `${Number(value).toFixed(value >= 10 ? 0 : 1)}s`
}

function learningLabel(status: string | undefined) {
  return ({
    insufficient: '样本不足',
    recommended: '推荐',
    stable: '稳定',
    watch: '观察',
  } as Record<string, string>)[status || ''] || '—'
}

function setProtocol(protocol: ChannelProtocol) {
  const wasFake = form.protocol === 'fake'
  form.protocol = protocol
  if (protocol === 'fake') form.auth_mode = 'none'
  else if (wasFake && form.auth_mode === 'none') form.auth_mode = 'bearer'
  if (protocol === 'fake' && !form.model) {
    form.model = 'temu-box-demo'
    form.models_text = 'temu-box-demo'
  }
  if (protocol === 'stable-diffusion' && form.auth_mode === 'bearer') form.auth_mode = 'none'
  if (protocol === 'fake') {
    form.base_url = ''
    form.api_key = ''
  }
  if (protocol === 'fake' || protocol === 'stable-diffusion') {
    for (const model of Object.keys(modelCategoryOverrides)) delete modelCategoryOverrides[model]
  }
}

function loadRouteDraft(model: string) {
  routeModel.value = model
  const route = modelRoutes.value.find((item) => item.model === model)
  Object.assign(routeDraft, {
    api_format: route?.api_format || 'openai',
    protocol: route?.protocol || '',
    create_path: route?.create_path || '',
    edit_path: route?.edit_path || '',
    query_path: route?.query_path || '',
    result_field: route?.result_field || '',
    request_template: route?.request_template || '',
    supports_reference_image: route?.supports_reference_image ?? true,
    stream_previews: route?.stream_previews ?? false,
  })
}

function saveModelRoute() {
  if (!routeModel.value || formModelCategory(routeModel.value) !== 'image') return
  const effectiveProtocol = routeDraft.protocol || (form.protocol === 'fake' ? 'openai' : form.protocol)
  const route: ChannelModelRoute = {
    model: routeModel.value,
    api_format: routeDraft.api_format,
    protocol: routeDraft.protocol || null,
    create_path: routeDraft.create_path || null,
    edit_path: routeDraft.edit_path || null,
    query_path: routeDraft.query_path || null,
    result_field: routeDraft.result_field,
    request_template: routeDraft.request_template,
    supports_reference_image: routeDraft.supports_reference_image,
    stream_previews: routeDraft.stream_previews && routeDraft.api_format === 'openai' && effectiveProtocol === 'openai',
  }
  modelRoutes.value = [...modelRoutes.value.filter((item) => item.model !== routeModel.value), route]
}

function clearModelRoute() {
  modelRoutes.value = modelRoutes.value.filter((item) => item.model !== routeModel.value)
  loadRouteDraft(routeModel.value)
}

function statusLabel(value: string) { return ({ queued: '排队中', running: '生成中', succeeded: '成功', failed: '失败', timed_out: '超时', needs_review: '待人工确认', cancelled: '已取消' } as Record<string, string>)[value] || value }
function previewJobAsset(asset: ImageJob['assets'][number], job: ImageJob) {
  previewAsset.value = {
    ...asset,
    job_id: job.id,
    owner_id: job.owner_id || 0,
    storage_key: '',
    exists: true,
    created_at: job.created_at,
  }
}
function refreshActiveTab() {
  if (activeTab.value === 'basic') {
    return loadImageBasicSettings()
  }
  if (activeTab.value === 'ecom') return loadEcomSettings()
  if (activeTab.value === 'jobs') return loadJobs()
  if (activeTab.value === 'attempts') return loadAttempts()
  if (activeTab.value === 'points') return loadImagePoints()
  if (activeTab.value === 'storage') {
    if (storageWorkspace.value === 'external') return loadStorageConfiguration()
    if (storageWorkspace.value === 'backup') return Promise.all([loadStorageConfiguration(), backupView.value === 'scan' ? loadBackupScan() : loadAssets()]).then(() => undefined)
    return loadBilling()
  }
  return loadSummary()
}

onMounted(() => { void loadSummary() })
</script>

<template>
  <div class="admin-image-page">
    <div class="admin-image-head"><div class="admin-image-head-actions"><el-button :icon="Refresh" :loading="loading" @click="refreshActiveTab">刷新</el-button></div></div>
    <el-tabs v-model="activeTab" class="admin-image-tabs" @tab-change="(tab: string) => tab === 'basic' ? refreshActiveTab() : tab === 'ecom' ? loadEcomSettings() : tab === 'jobs' ? loadJobs() : tab === 'attempts' ? loadAttempts() : tab === 'storage' ? refreshActiveTab() : tab === 'points' ? loadImagePoints() : undefined">
      <el-tab-pane name="overview" label="运行概览" />
      <el-tab-pane name="basic" label="基础配置" />
      <el-tab-pane name="ecom" label="电商生图配置" />
      <el-tab-pane name="jobs" label="任务记录" />
      <el-tab-pane name="attempts" label="调用记录" />
      <el-tab-pane name="channels" label="模型渠道" />
      <el-tab-pane name="storage" label="存储与备份" />
      <el-tab-pane name="points" label="积分规则" />
    </el-tabs>

    <template v-if="activeTab === 'overview'">
      <div class="image-stat-grid"><div class="image-stat-card"><span>任务总数</span><strong>{{ summary?.total || 0 }}</strong></div><div class="image-stat-card is-blue"><span>排队 / 运行</span><strong>{{ (summary?.counts.queued || 0) + (summary?.counts.running || 0) }}</strong></div><div class="image-stat-card is-green"><span>成功</span><strong>{{ summary?.counts.succeeded || 0 }}</strong></div><div class="image-stat-card is-red"><span>失败 / 超时</span><strong>{{ (summary?.counts.failed || 0) + (summary?.counts.timed_out || 0) }}</strong></div><div class="image-stat-card is-amber"><span>待人工确认</span><strong>{{ summary?.counts.needs_review || 0 }}</strong></div></div>
      <div class="admin-image-overview-grid"><section class="admin-image-card"><div class="admin-image-card-head"><div><h2>渠道健康</h2><p>当前可用的生图渠道与优先级。</p></div><el-button link type="primary" @click="channelWorkspace = 'management'; activeTab = 'channels'">管理渠道</el-button></div><div v-if="summary?.channels.length" class="channel-list"><div v-for="channel in summary.channels" :key="channel.id" class="channel-row"><span class="channel-dot" :class="{ off: !channel.enabled, warn: ['cooling', 'degraded'].includes(channel.health_status) }" /><div class="channel-main"><strong>{{ channel.name }}</strong><span>{{ channel.provider }} · {{ channel.model }}</span></div><el-tag size="small" :type="channel.enabled ? 'success' : 'info'">{{ channel.enabled ? '启用' : '停用' }}</el-tag><span class="channel-priority">P{{ channel.priority }}</span></div></div><el-empty v-else-if="summary" description="尚未配置生图渠道" /><el-skeleton v-else :rows="2" animated /></section><section class="admin-image-card"><div class="admin-image-card-head"><div><h2>运维说明</h2><p>任务、渠道和存储状态集中查看。</p></div></div><ul class="image-ops-list"><li><el-icon><VideoPlay /></el-icon><span>任务状态由数据库持久化，Worker 执行上游调用并转存结果。</span></li><li><el-icon><Setting /></el-icon><span>渠道密钥使用 CREDENTIAL_KEY 加密保存，列表只展示配置状态。</span></li><li><el-icon><Refresh /></el-icon><span>调用记录按 attempt 保留每次上游执行状态和错误信息。</span></li></ul></section></div>
    </template>

    <template v-else-if="activeTab === 'basic'">
      <div v-loading="imageBasicLoading" class="admin-image-overview-grid basic-settings-grid">
        <section class="admin-image-card">
          <div class="admin-image-card-head">
            <div>
              <h2>生图基础配置</h2>
              <p>设置新打开工作台的默认参数，以及服务器生成结果的自动清理周期。</p>
            </div>
          </div>
          <el-form label-position="top" class="image-basic-form">
            <div class="image-basic-form-grid">
              <el-form-item label="默认模型" class="wide-field">
                <el-select v-model="imageBasicSettings.default_model_id" style="width: 100%" placeholder="自动选择默认模型">
                  <el-option label="自动（使用默认逻辑模型）" value="" />
                  <el-option v-for="model in basicModelOptions" :key="model.id" :label="model.nickname && model.nickname !== model.id ? `${model.nickname} · ${model.id}` : model.id" :value="model.id" />
                </el-select>
              </el-form-item>
              <el-form-item label="默认画面比例">
                <el-select v-model="imageBasicSettings.default_size" style="width: 100%">
                  <el-option v-for="item in basicSizeOptions" :key="item" :label="sizeLabel(item)" :value="item" />
                </el-select>
              </el-form-item>
              <el-form-item label="默认生成张数">
                <el-input-number v-model="imageBasicSettings.default_count" :min="1" :max="basicMaxCount" controls-position="right" style="width: 100%" />
              </el-form-item>
              <el-form-item label="默认画质">
                <el-select v-model="imageBasicSettings.default_quality" style="width: 100%">
                  <el-option label="自动" value="auto" />
                  <el-option label="快速" value="low" />
                  <el-option label="标准" value="medium" />
                  <el-option label="高清" value="high" />
                </el-select>
              </el-form-item>
              <el-form-item label="默认输出格式">
                <el-select v-model="imageBasicSettings.default_output_format" style="width: 100%">
                  <el-option v-for="item in basicFormatOptions" :key="item" :label="item.toUpperCase()" :value="item" />
                </el-select>
              </el-form-item>
            </div>
            <el-form-item label="默认反向提示词">
              <el-input v-model="imageBasicSettings.default_negative_prompt" type="textarea" :rows="3" maxlength="4000" show-word-limit placeholder="可选，例如：模糊，畸变，水印" />
            </el-form-item>
            <div class="image-retention-panel">
              <div class="image-retention-head">
                <div>
                  <strong>生成结果自动清理</strong>
                  <p>按图片写入服务器的时间计算保留周期，到期后由后台定时清理。</p>
                </div>
                <el-switch v-model="imageBasicSettings.image_retention_enabled" active-text="启用" inactive-text="关闭" />
              </div>
              <el-form-item label="图片保留周期">
                <div class="image-retention-control">
                  <el-input-number v-model="imageBasicSettings.image_retention_days" :min="1" :max="3650" :step="1" :disabled="!imageBasicSettings.image_retention_enabled" controls-position="right" />
                  <span>天</span>
                </div>
              </el-form-item>
              <p class="image-retention-note">到期后会删除生成结果的原图、缩略图和备份副本。任务记录、提示词、积分、账单，以及主动保存到素材库的独立副本会继续保留。</p>
            </div>
            <div class="image-basic-form-actions">
              <el-button type="primary" :loading="imageBasicSaving" @click="saveImageBasicSettings">保存基础配置</el-button>
            </div>
          </el-form>
        </section>
        <section class="admin-image-card basic-preview-card">
          <div class="admin-image-card-head">
            <div>
              <h2>工作台默认值预览</h2>
              <p>这些值会在用户刷新或重新进入生图工作台时自动填入。</p>
            </div>
          </div>
          <dl class="basic-preview-list">
            <div><dt>默认模型</dt><dd>{{ selectedBasicModel ? (selectedBasicModel.nickname && selectedBasicModel.nickname !== selectedBasicModel.id ? `${selectedBasicModel.nickname} · ${selectedBasicModel.id}` : selectedBasicModel.id) : '自动选择默认模型' }}</dd></div>
            <div><dt>画面比例</dt><dd>{{ sizeLabel(imageBasicSettings.default_size) }}</dd></div>
            <div><dt>单次数量</dt><dd>{{ imageBasicSettings.default_count }} 张</dd></div>
            <div><dt>画质</dt><dd>{{ ({ auto: '自动', low: '快速', medium: '标准', high: '高清' } as Record<string, string>)[imageBasicSettings.default_quality] || imageBasicSettings.default_quality }}</dd></div>
            <div><dt>输出格式</dt><dd>{{ imageBasicSettings.default_output_format.toUpperCase() }}</dd></div>
            <div><dt>反向提示词</dt><dd>{{ imageBasicSettings.default_negative_prompt || '未设置' }}</dd></div>
            <div><dt>自动清理</dt><dd>{{ imageBasicSettings.image_retention_enabled ? `开启，保留 ${imageBasicSettings.image_retention_days} 天` : '已关闭' }}</dd></div>
          </dl>
          <p class="image-basic-tip">默认值只影响新打开工作台的初始表单；图片保留策略只作用于到期的生成结果，不修改任务记录和用户已保存的预设。</p>
        </section>
      </div>
    </template>

    <template v-else-if="activeTab === 'ecom'">
      <div v-loading="ecomSettingsLoading" class="ecom-admin-config">
        <section class="admin-image-card ecom-assistant-config">
          <div class="admin-image-card-head">
            <div><h2>电商套图策划</h2></div>
            <el-tag :type="ecomSettings.assistant.configured ? 'success' : 'info'">
              {{ ecomSettings.assistant.configured ? '已配置' : '未配置' }}
            </el-tag>
          </div>
          <el-form label-position="top" class="image-basic-form">
            <div class="image-basic-form-grid">
              <el-form-item label="默认套图方案">
                <el-select v-model="ecomSettings.default_package_key" style="width: 100%">
                  <el-option v-for="item in ecomEnabledPackages" :key="item.key" :label="item.name" :value="item.key" />
                </el-select>
              </el-form-item>
              <el-form-item label="默认每槽候选数">
                <el-input-number v-model="ecomSettings.default_candidate_count" :min="1" :max="4" controls-position="right" style="width: 100%" />
              </el-form-item>
              <el-form-item label="策划模型渠道">
                <el-select v-model="ecomSettings.analysis_channel_id" clearable placeholder="选择策划模型渠道" style="width: 100%" @change="handleEcomAnalysisChannelChange">
                  <el-option
                    v-for="channel in ecomTextChannels"
                    :key="channel.id"
                    :label="channel.name"
                    :value="channel.id"
                  />
                </el-select>
              </el-form-item>
              <el-form-item label="文字模型">
                <el-autocomplete
                  v-model="ecomSettings.analysis_model"
                  :fetch-suggestions="queryEcomModels"
                  clearable
                  placeholder="例如 agnes-2.0-flash、gpt-4o-mini"
                  style="width: 100%"
                />
              </el-form-item>
              <el-form-item label="视觉模型渠道">
                <el-select v-model="ecomSettings.vision_channel_id" clearable placeholder="沿用文字模型渠道" style="width: 100%" @change="handleEcomVisionChannelChange">
                  <el-option
                    v-for="channel in ecomVisionChannels"
                    :key="channel.id"
                    :label="channel.name"
                    :value="channel.id"
                  />
                </el-select>
              </el-form-item>
              <el-form-item label="视觉模型">
                <el-autocomplete
                  v-model="ecomSettings.vision_model"
                  :fetch-suggestions="queryEcomVisionModels"
                  clearable
                  placeholder="沿用文字模型"
                  style="width: 100%"
                />
              </el-form-item>
              <el-form-item label="Chat 接口路径">
                <el-input v-model="ecomSettings.analysis_path" placeholder="chat/completions" />
              </el-form-item>
              <el-form-item label="生成后 AI 视觉质检">
                <el-switch v-model="ecomSettings.qa_enabled" active-text="启用" inactive-text="关闭" />
              </el-form-item>
            </div>
          </el-form>
        </section>
        <section class="admin-image-card ecom-template-config">
          <div class="admin-image-card-head">
            <div><h2>电商场景模板</h2></div>
            <div class="ecom-admin-head-actions">
              <el-tag effect="plain">{{ ecomSettings.templates.filter((item) => !ecomSettings.disabled_template_ids.includes(item.id)).length }} / {{ ecomSettings.templates.length }} 启用</el-tag>
              <el-button size="small" type="primary" :icon="Plus" @click="openEcomTemplateDialog()">新增模板</el-button>
            </div>
          </div>
          <div class="ecom-template-admin-grid">
            <div v-for="template in ecomSettings.templates" :key="template.id" class="ecom-template-admin-row">
              <el-checkbox
                :model-value="!ecomSettings.disabled_template_ids.includes(template.id)"
                @change="(value: string | number | boolean) => setEcomTemplateEnabled(template.id, value)"
              />
              <span class="ecom-admin-row-main">
                <strong>{{ template.name }}</strong>
                <small>{{ template.groups.map((group) => ({ hero: '主图', detail: '详情页', marketing: '营销图' } as Record<string, string>)[group] || group).join(' / ') }} · {{ template.id }}<template v-if="template.custom"> · 自定义</template><template v-else-if="template.overridden"> · 已修改</template></small>
              </span>
              <div class="ecom-admin-row-actions">
                <el-button link type="primary" :icon="EditPen" @click="openEcomTemplateDialog(template)">编辑</el-button>
                <el-button v-if="template.custom || template.overridden" link :type="template.custom ? 'danger' : 'warning'" @click="resetOrDeleteEcomTemplate(template)">{{ template.custom ? '删除' : '恢复默认' }}</el-button>
              </div>
            </div>
          </div>
        </section>
        <section class="admin-image-card ecom-package-config">
          <div class="admin-image-card-head">
            <div><h2>套图方案</h2></div>
            <el-button size="small" type="primary" :icon="Plus" @click="openEcomPackageDialog()">新增方案</el-button>
          </div>
          <div class="ecom-package-admin-list">
            <div v-for="pkg in ecomSettings.packages" :key="pkg.key" class="ecom-package-admin-row">
              <el-switch
                :model-value="pkg.enabled"
                @change="(value: string | number | boolean) => setEcomPackageEnabled(pkg.key, value)"
              />
              <span class="ecom-admin-row-main">
                <strong>{{ pkg.name }}</strong>
                <small>{{ pkg.key }} · {{ pkg.slots.length }} 个槽位<template v-if="pkg.builtin"> · 内置</template></small>
              </span>
              <div class="ecom-admin-row-actions">
                <el-button link type="primary" @click="openEcomPackageDialog(pkg)">{{ pkg.builtin ? '查看' : '编辑' }}</el-button>
                <el-button v-if="!pkg.builtin" link type="danger" @click="deleteEcomPackage(pkg)">删除</el-button>
              </div>
            </div>
          </div>
        </section>
        <section class="admin-image-card ecom-platform-config">
          <div class="admin-image-card-head">
            <div><h2>平台尺寸与留白规则</h2></div>
            <el-button type="primary" :loading="ecomSettingsSaving" @click="saveEcomSettings">保存电商配置</el-button>
          </div>
          <div class="ecom-platform-rule-grid">
            <div class="ecom-platform-rule-head"><span>平台</span><span>主图比例</span><span>详情比例</span><span>安全边距</span><span>最低留白</span><span>固定区</span></div>
            <div v-for="platform in ECOM_PLATFORM_NAMES" :key="platform" class="ecom-platform-rule-row">
              <strong>{{ platform }}</strong>
              <el-select v-model="ecomSettings.platform_rules[platform].hero_size" size="small">
                <el-option v-for="size in ECOM_SIZE_OPTIONS" :key="size" :label="sizeLabel(size)" :value="size" />
              </el-select>
              <el-select v-model="ecomSettings.platform_rules[platform].detail_size" size="small">
                <el-option v-for="size in ECOM_SIZE_OPTIONS" :key="size" :label="sizeLabel(size)" :value="size" />
              </el-select>
              <el-input-number v-model="ecomSettings.platform_rules[platform].safe_margin_pct" :min="0" :max="15" size="small" controls-position="right" />
              <el-input-number v-model="ecomSettings.platform_rules[platform].whitespace_pct" :min="0" :max="50" size="small" controls-position="right" />
              <el-button link type="primary" @click="openPlatformZoneDialog(platform)">
                {{ ecomSettings.platform_rules[platform].reserved_zones?.length || 0 }} 个
              </el-button>
            </div>
          </div>
        </section>
        <section v-loading="ecomStatisticsLoading" class="admin-image-card ecom-statistics-card">
          <div class="admin-image-card-head">
            <div><h2>效果统计</h2></div>
            <el-tag effect="plain">{{ ecomStatistics?.summary.runs || 0 }} 次生成</el-tag>
          </div>
          <div class="image-stat-grid">
            <div class="image-stat-card"><span>套图项目</span><strong>{{ ecomStatistics?.summary.projects || 0 }}</strong></div>
            <div class="image-stat-card is-blue"><span>已完成槽位</span><strong>{{ ecomStatistics?.summary.generated_slots || 0 }}</strong></div>
            <div class="image-stat-card is-green"><span>生成图片</span><strong>{{ ecomStatistics?.summary.generated_images || 0 }}</strong></div>
            <div class="image-stat-card is-amber"><span>人工换候选</span><strong>{{ ecomStatistics?.summary.explicit_selections || 0 }}</strong></div>
            <div class="image-stat-card"><span>质检覆盖</span><strong>{{ ecomStatistics?.summary.qa_checked || 0 }}</strong></div>
            <div class="image-stat-card is-green"><span>质检均分</span><strong>{{ ecomStatistics?.summary.qa_avg_score ?? '—' }}</strong></div>
            <div class="image-stat-card"><span>质检通过率</span><strong>{{ percentLabel(ecomStatistics?.summary.qa_pass_rate) }}</strong></div>
            <div class="image-stat-card" :class="{ 'is-red': (ecomStatistics?.summary.identity_failed || 0) > 0 }"><span>身份不一致</span><strong>{{ ecomStatistics?.summary.identity_failed || 0 }}</strong></div>
          </div>
          <div v-if="ecomStatistics?.summary.issue_distribution?.length" class="ecom-issue-distribution">
            <span v-for="item in ecomStatistics.summary.issue_distribution.slice(0, 8)" :key="item.code">{{ item.code }} · {{ item.count }}</span>
          </div>
          <div class="ecom-statistics-grid">
            <el-table :data="ecomStatistics?.templates.slice(0, 12) || []" size="small">
              <el-table-column prop="template_name" label="模板" min-width="160" show-overflow-tooltip />
              <el-table-column prop="runs" label="生成" width="70" />
              <el-table-column label="成功" width="76"><template #default="scope">{{ percentLabel(scope.row.success_rate) }}</template></el-table-column>
              <el-table-column label="换选" width="76"><template #default="scope">{{ percentLabel(scope.row.selection_rate) }}</template></el-table-column>
              <el-table-column prop="retries" label="重做" width="70" />
              <el-table-column label="质检" width="76"><template #default="scope">{{ percentLabel(scope.row.qa_pass_rate) }}</template></el-table-column>
              <el-table-column label="均分" width="68"><template #default="scope">{{ scope.row.qa_avg_score ?? '—' }}</template></el-table-column>
              <el-table-column label="学习" width="88"><template #default="scope">{{ learningLabel(scope.row.learning_status) }} {{ scope.row.quality_score ?? '' }}</template></el-table-column>
            </el-table>
            <el-table :data="ecomStatistics?.models.slice(0, 12) || []" size="small">
              <el-table-column prop="model_id" label="模型" min-width="170" show-overflow-tooltip />
              <el-table-column prop="runs" label="生成" width="70" />
              <el-table-column label="成功" width="76"><template #default="scope">{{ percentLabel(scope.row.success_rate) }}</template></el-table-column>
              <el-table-column label="平均耗时" width="90"><template #default="scope">{{ secondsLabel(scope.row.avg_duration_seconds) }}</template></el-table-column>
              <el-table-column label="质检" width="76"><template #default="scope">{{ percentLabel(scope.row.qa_pass_rate) }}</template></el-table-column>
              <el-table-column label="均分" width="68"><template #default="scope">{{ scope.row.qa_avg_score ?? '—' }}</template></el-table-column>
              <el-table-column label="学习" width="88"><template #default="scope">{{ learningLabel(scope.row.learning_status) }} {{ scope.row.quality_score ?? '' }}</template></el-table-column>
            </el-table>
            <el-table class="ecom-candidate-statistics" :data="ecomStatistics?.candidate_usage || []" size="small">
              <el-table-column label="候选位" width="100"><template #default="scope">第 {{ scope.row.position }} 张</template></el-table-column>
              <el-table-column prop="selected" label="采用" width="90" />
              <el-table-column prop="explicit_selections" label="显式换选" width="110" />
              <el-table-column label="占比" width="90"><template #default="scope">{{ percentLabel(scope.row.share) }}</template></el-table-column>
            </el-table>
          </div>
        </section>
      </div>
    </template>

    <template v-else-if="activeTab === 'jobs'">
      <section class="admin-image-card job-queue-card">
        <div class="admin-image-filter"><el-input v-model="query" :prefix-icon="Search" clearable placeholder="搜索任务、提示词、用户、模型或渠道" @keyup.enter="changeJobFilter" /><el-select v-model="status" clearable placeholder="全部状态" @change="changeJobFilter"><el-option v-for="item in ['', 'queued', 'running', 'succeeded', 'failed', 'timed_out', 'needs_review', 'cancelled']" :key="item || 'all'" :label="item ? statusLabel(item) : '全部状态'" :value="item" /></el-select><el-button type="primary" @click="changeJobFilter">查询</el-button></div>
        <div class="job-status-counts"><button v-for="item in ['', 'queued', 'running', 'succeeded', 'failed', 'timed_out', 'needs_review', 'cancelled']" :key="item || 'all'" type="button" :class="{ active: status === item }" @click="status = item; changeJobFilter()"><span>{{ item ? statusLabel(item) : '全部' }}</span><strong>{{ item ? jobCounts[item] || 0 : Object.values(jobCounts).reduce((sum, count) => sum + count, 0) }}</strong></button></div>
        <el-table :data="jobs" v-loading="loading" stripe row-key="id" @row-click="openJobDetails">
          <el-table-column label="任务" min-width="260"><template #default="scope"><div class="admin-job-primary"><strong>{{ scope.row.prompt || '（空提示词）' }}</strong><code>{{ scope.row.id }}</code></div></template></el-table-column>
          <el-table-column label="用户" min-width="130"><template #default="scope">{{ scope.row.username || `用户 ${scope.row.owner_id}` }}</template></el-table-column>
          <el-table-column label="状态" width="120"><template #default="scope"><el-tag size="small" :type="scope.row.status === 'succeeded' ? 'success' : ['failed', 'timed_out', 'needs_review'].includes(scope.row.status) ? 'danger' : scope.row.status === 'cancelled' ? 'info' : 'warning'">{{ statusLabel(scope.row.status) }}</el-tag></template></el-table-column>
          <el-table-column label="模型 / 渠道" min-width="170"><template #default="scope"><div class="admin-job-primary"><code>{{ scope.row.model }}</code><span>{{ scope.row.provider }}</span></div></template></el-table-column>
          <el-table-column label="执行诊断" min-width="150"><template #default="scope"><div class="admin-job-primary"><span>{{ scope.row.latest_attempt ? `第 ${scope.row.latest_attempt.attempt_no} 次 attempt` : '尚未执行' }}</span><span>{{ scope.row.worker_id || 'Worker 未领取' }}</span><span v-if="scope.row.error_code" class="admin-job-error">{{ scope.row.error_code }}</span></div></template></el-table-column>
          <el-table-column label="时间 / 结果" min-width="150"><template #default="scope"><div class="admin-job-primary"><span>{{ new Date(scope.row.created_at).toLocaleString() }}</span><span>{{ scope.row.assets.length }} / {{ scope.row.requested_images }} 张</span></div></template></el-table-column>
          <el-table-column label="操作" width="132" fixed="right"><template #default="scope"><el-button link type="primary" @click.stop="openJobDetails(scope.row)">详情</el-button><el-button v-if="['queued', 'running', 'needs_review'].includes(scope.row.status)" link type="warning" @click.stop="runJobAction('cancel', scope.row)">取消</el-button><el-button v-if="['failed', 'timed_out', 'cancelled'].includes(scope.row.status)" link type="primary" @click.stop="runJobAction('retry', scope.row)">重试</el-button></template></el-table-column>
        </el-table>
        <TablePaginationBar v-model:page="jobsPage" v-model:page-size="jobsPageSize" :total="jobsTotal" :page-sizes="[20, 50, 100]" @current-change="loadJobs" @size-change="jobsPage = 1; loadJobs()" />
      </section>
    </template>

    <template v-else-if="activeTab === 'attempts'">
      <section class="admin-image-card attempts-card">
        <div class="admin-image-filter"><el-input v-model="query" :prefix-icon="Search" clearable placeholder="搜索任务、提示词、用户、Worker 或上游任务 ID" @keyup.enter="changeAttemptFilter" /><el-select v-model="status" clearable placeholder="调用状态" @change="changeAttemptFilter"><el-option v-for="item in ['running', 'succeeded', 'failed', 'timed_out', 'needs_review', 'cancelled']" :key="item" :label="statusLabel(item)" :value="item" /></el-select><el-button type="primary" @click="changeAttemptFilter">查询</el-button></div>
        <el-table :data="attempts" v-loading="loading" stripe>
          <el-table-column prop="created_at" label="开始时间" width="180" />
          <el-table-column label="用户" width="150"><template #default="scope">{{ scope.row.username || `用户 ${scope.row.owner_id}` }}</template></el-table-column>
          <el-table-column label="调用结果" width="100"><template #default="scope"><button v-if="scope.row.assets[0]" type="button" class="attempt-thumbnail" aria-label="预览调用结果" @click="previewAttemptAsset(scope.row.assets[0], scope.row)"><img :src="scope.row.assets[0].thumbnail_url || scope.row.assets[0].url" alt="" loading="lazy" decoding="async" @error="fallbackThumbnailToOriginal($event, scope.row.assets[0].url)" /></button><span v-else>—</span></template></el-table-column>
          <el-table-column prop="job_id" label="任务 ID" min-width="180" />
          <el-table-column label="执行次数" width="100"><template #default="scope">第 {{ scope.row.attempt_no }} 次</template></el-table-column>
          <el-table-column label="状态" width="110"><template #default="scope"><el-tag size="small" :type="scope.row.status === 'succeeded' ? 'success' : ['failed', 'timed_out', 'needs_review'].includes(scope.row.status) ? 'danger' : scope.row.status === 'cancelled' ? 'info' : 'warning'">{{ statusLabel(scope.row.status) }}</el-tag></template></el-table-column>
          <el-table-column prop="provider" label="供应商" width="150" />
          <el-table-column prop="model" label="模型" min-width="150" />
          <el-table-column prop="worker_id" label="Worker" min-width="140" show-overflow-tooltip />
          <el-table-column prop="provider_task_id" label="上游任务 ID" min-width="150" show-overflow-tooltip />
          <el-table-column prop="error_message" label="错误信息" min-width="220" show-overflow-tooltip />
        </el-table>
        <TablePaginationBar v-model:page="attemptsPage" v-model:page-size="attemptsPageSize" :total="attemptsTotal" :page-sizes="[20, 50, 100]" @current-change="loadAttempts" @size-change="attemptsPage = 1; loadAttempts()" />
      </section>
    </template>

    <template v-else-if="activeTab === 'points'">
      <div v-loading="imagePointsLoading" class="admin-image-overview-grid points-admin-grid">
        <section class="admin-image-card points-rule-card">
          <div class="admin-image-card-head"><div><h2>生图积分规则</h2><p>提交任务时按逻辑模型基础分 × 画质倍率 × 图片数预扣，失败或未返回图片会自动退款。</p></div><el-tag :type="imagePointsRule.enabled ? 'success' : 'info'">{{ imagePointsRule.enabled ? '已启用' : '未启用' }}</el-tag></div>
          <el-form label-position="top" class="points-rule-form">
            <el-form-item label="启用积分扣费"><el-switch v-model="imagePointsRule.enabled" active-text="启用" inactive-text="关闭" /></el-form-item>
            <el-form-item label="默认模型基础分"><el-input-number v-model="imagePointsRule.default_base_points" :min="0" :max="1000000" controls-position="right" /></el-form-item>
            <div class="points-multiplier-grid"><el-form-item label="自动倍率 ×100"><el-input-number v-model="imagePointsRule.quality_multipliers.auto" :min="0" :max="10000" controls-position="right" /></el-form-item><el-form-item label="快速倍率 ×100"><el-input-number v-model="imagePointsRule.quality_multipliers.low" :min="0" :max="10000" controls-position="right" /></el-form-item><el-form-item label="标准倍率 ×100"><el-input-number v-model="imagePointsRule.quality_multipliers.medium" :min="0" :max="10000" controls-position="right" /></el-form-item><el-form-item label="高清倍率 ×100"><el-input-number v-model="imagePointsRule.quality_multipliers.high" :min="0" :max="10000" controls-position="right" /></el-form-item></div>
            <p class="logical-editor-help">逻辑模型可设置独立基础分。倍率以百分之一为单位，例如 150 表示 1.5 倍。</p>
            <el-button type="primary" :loading="imagePointsSaving" @click="saveImagePointsRule">保存积分规则</el-button>
          </el-form>
        </section>
        <section class="admin-image-card points-grant-card">
          <div class="admin-image-card-head"><div><h2>人工充值</h2><p>积分赠送会进入不可覆盖的账本，并支持请求幂等。</p></div><strong class="points-total-balance">{{ imagePoints?.total_balance || 0 }} 分</strong></div>
          <el-form label-position="top" class="points-grant-form"><el-form-item label="用户 ID"><el-input-number v-model="pointGrant.owner_id" :min="1" :precision="0" controls-position="right" /></el-form-item><el-form-item label="赠送积分"><el-input-number v-model="pointGrant.amount" :min="1" :max="100000000" :precision="0" controls-position="right" /></el-form-item><el-form-item label="备注"><el-input v-model="pointGrant.note" maxlength="300" placeholder="充值原因或订单号" /></el-form-item><el-button type="primary" :loading="imagePointsGranting" @click="grantPoints">确认入账</el-button></el-form>
        </section>
      </div>
      <section class="admin-image-card points-ledger-card"><div class="admin-image-card-head"><div><h2>积分账户</h2><p>{{ imagePoints?.accounts.length || 0 }} 个有余额的账户</p></div></div><el-table :data="imagePoints?.accounts || []" stripe><el-table-column prop="owner_id" label="用户 ID" width="110" /><el-table-column prop="username" label="用户名" min-width="180" /><el-table-column label="余额" width="130"><template #default="scope">{{ scope.row.balance }} 分</template></el-table-column><el-table-column v-if="!imagePoints?.accounts.length" label="说明"><template #default>尚无积分账户，可用人工充值创建账户</template></el-table-column></el-table></section>
      <section class="admin-image-card points-ledger-card"><div class="admin-image-card-head"><div><h2>积分流水</h2><p>最近 {{ imagePoints?.entries.length || 0 }} 条</p></div></div><el-table :data="imagePoints?.entries || []" stripe><el-table-column prop="created_at" label="时间" width="190" /><el-table-column label="用户" min-width="170"><template #default="scope">{{ scope.row.username }} · {{ scope.row.owner_id }}</template></el-table-column><el-table-column prop="job_id" label="任务 ID" min-width="150" /><el-table-column label="类型" width="100"><template #default="scope">{{ scope.row.kind === 'grant' ? '人工赠送' : scope.row.kind === 'reserve' ? '任务预扣' : scope.row.kind === 'refund' ? '失败退款' : '结算' }}</template></el-table-column><el-table-column label="变动" width="100"><template #default="scope">{{ scope.row.delta > 0 ? '+' : '' }}{{ scope.row.delta }} 分</template></el-table-column><el-table-column label="余额" width="100"><template #default="scope">{{ scope.row.balance_after }} 分</template></el-table-column><el-table-column prop="note" label="说明" min-width="220" /><el-table-column v-if="!imagePoints?.entries.length" label="说明"><template #default>暂无积分流水</template></el-table-column></el-table></section>
    </template>

    <template v-else-if="activeTab === 'channels'">
      <el-tabs v-model="channelWorkspace" class="channel-workspace-tabs" @tab-change="(tab: string) => tab === 'logical' ? loadLogicalModels() : tab === 'capabilities' ? loadCapabilities() : undefined">
        <el-tab-pane name="management" label="渠道管理" />
        <el-tab-pane name="protocols" label="协议中心" />
        <el-tab-pane name="logical" label="逻辑模型" />
        <el-tab-pane name="capabilities" label="能力矩阵" />
      </el-tabs>
      <section v-if="channelWorkspace === 'management'" class="admin-image-card channel-management">
        <div class="admin-image-card-head">
          <div>
            <h2>模型渠道</h2>
            <p>启用渠道按优先级从小到大选择，任务会按所选模型路由到对应渠道。</p>
          </div>
          <el-button type="primary" :icon="Plus" @click="openCreate">接入新渠道</el-button>
        </div>
        <div class="channel-toolbar">
          <el-input v-model="channelQuery" :prefix-icon="Search" clearable placeholder="搜索渠道、地址或模型" />
          <el-select v-model="channelStatus" clearable placeholder="渠道状态">
            <el-option label="已启用" value="enabled" />
            <el-option label="已停用" value="disabled" />
          </el-select>
          <el-select v-model="channelCategory" clearable placeholder="包含模型类型">
            <el-option label="图片模型" value="image" />
            <el-option label="文字模型" value="text" />
            <el-option label="视觉模型" value="vision" />
          </el-select>
        </div>
        <el-table :data="filteredChannels" v-loading="loading" stripe>
          <el-table-column label="渠道" min-width="230">
            <template #default="scope">
              <div class="channel-name-cell">
                <div class="channel-name-line">
                  <strong>{{ scope.row.name }}</strong>
                  <el-tag size="small" :type="scope.row.enabled ? 'success' : 'info'">{{ scope.row.enabled ? '已启用' : '已停用' }}</el-tag>
                </div>
                <code>{{ scope.row.base_url || '本地模拟渠道' }}</code>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="协议" width="190">
            <template #default="scope">{{ providerLabel(scope.row) }}</template>
          </el-table-column>
          <el-table-column label="默认模型" min-width="180">
            <template #default="scope">
              <div class="channel-model-cell">
                <div class="channel-model-line">
                  <code>{{ scope.row.model }}</code>
                  <el-tag size="small" :type="modelCategoryTag(modelCategoryForChannel(scope.row, scope.row.model))" effect="plain">{{ modelCategoryLabel(modelCategoryForChannel(scope.row, scope.row.model)) }}</el-tag>
                </div>
                <span>{{ scope.row.models.length }} 个模型 · {{ channelCatalogStatus(scope.row) }}</span>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="密钥" width="110">
            <template #default="scope"><el-tag size="small" :type="scope.row.has_api_key ? 'success' : 'info'">{{ scope.row.has_api_key ? '已配置' : '未配置' }}</el-tag></template>
          </el-table-column>
          <el-table-column label="模型成本" width="125"><template #default="scope">{{ channelHasModelCategory(scope.row, 'image') ? `${scope.row.cost_currency} ${(scope.row.cost_per_image_cents / 100).toFixed(2)}` : '—' }}</template></el-table-column>
          <el-table-column prop="priority" label="优先级" width="90" />
          <el-table-column label="健康" width="110">
            <template #default="scope"><el-tag size="small" :type="scope.row.health_status === 'healthy' || scope.row.health_status === 'degraded' ? 'success' : scope.row.health_status === 'cooling' ? 'warning' : 'info'">{{ scope.row.health_status === 'healthy' ? '健康' : scope.row.health_status === 'degraded' ? '降级可用' : scope.row.health_status === 'cooling' ? '冷却中' : scope.row.health_status }}</el-tag></template>
          </el-table-column>
          <el-table-column label="操作" width="300" align="right">
            <template #default="scope">
              <el-button link type="primary" @click="openDetails(scope.row)">查看配置</el-button>
              <el-button link type="primary" @click="probe(scope.row, true)">探测 / 同步</el-button>
              <el-button link type="primary" @click="openEdit(scope.row)">编辑</el-button>
              <el-button link :type="scope.row.enabled ? 'warning' : 'success'" @click="toggle(scope.row)">{{ scope.row.enabled ? '停用' : '启用' }}</el-button>
              <el-button link type="danger" :icon="Delete" aria-label="删除渠道" title="删除渠道" @click="remove(scope.row)" />
            </template>
          </el-table-column>
        </el-table>
      </section>
      <div v-else-if="channelWorkspace === 'protocols'" class="protocol-center-grid">
        <section v-for="protocol in protocolDefinitions" :key="protocol.id" class="admin-image-card protocol-card">
          <header><div><span class="protocol-card-kicker">图片协议</span><h2>{{ protocol.label }}</h2></div><el-tag effect="plain">{{ summary?.channels.filter((channel) => channel.protocol === protocol.id).length || 0 }} 个渠道</el-tag></header>
          <p>{{ protocol.description }}</p>
          <dl><div><dt>Base URL 示例</dt><dd><code>{{ protocol.baseUrl }}</code></dd></div><div><dt>模型目录</dt><dd><code>{{ protocol.modelsPath }}</code></dd></div><div><dt>参考素材</dt><dd>{{ protocol.reference }}</dd></div></dl>
          <el-button type="primary" plain @click="openCreate(protocol.id)">使用此协议接入</el-button>
        </section>
      </div>
      <section v-else-if="channelWorkspace === 'logical'" class="admin-image-card logical-models-card">
        <div class="admin-image-card-head"><div><h2>逻辑模型</h2><p>工作台选择逻辑模型，后台按绑定优先级与权重路由到健康渠道，并可设置能力和备用链。</p></div><div class="media-library-actions"><el-tag effect="plain">{{ logicalModels.length }} 个模型</el-tag><el-button :icon="Refresh" :loading="logicalSyncing" @click="syncLogicalModels">同步渠道模型</el-button></div></div>
        <el-table :data="logicalModels" v-loading="logicalModelsLoading" stripe>
          <el-table-column label="逻辑模型" min-width="220"><template #default="scope"><div class="channel-name-cell"><strong>{{ scope.row.nickname }}</strong><code>{{ scope.row.id }}</code></div></template></el-table-column>
          <el-table-column label="状态" width="130"><template #default="scope"><div class="logical-channel-list"><el-tag size="small" :type="scope.row.enabled ? 'success' : 'info'">{{ scope.row.enabled ? '启用' : '停用' }}</el-tag><el-tag v-if="scope.row.is_default" size="small" type="warning">默认</el-tag></div></template></el-table-column>
          <el-table-column label="渠道绑定" min-width="330"><template #default="scope"><div class="logical-channel-list"><el-tag v-for="binding in scope.row.bindings" :key="`${binding.channel_id}-${binding.upstream_model}`" size="small" :type="binding.channel_enabled && binding.enabled && ['healthy', 'degraded'].includes(binding.health_status) ? 'success' : 'info'">{{ binding.channel_name || '渠道已移除' }} · P{{ binding.priority }} / W{{ binding.weight }}</el-tag><span v-if="!scope.row.bindings.length">未绑定</span></div></template></el-table-column>
          <el-table-column label="能力" min-width="180"><template #default="scope"><span class="logical-capability-summary">{{ scope.row.capabilities.max_images_per_job || 4 }} 张 · {{ scope.row.capabilities.supports_reference_image === false ? '无参考图' : '支持参考图' }} · {{ scope.row.base_points }} 积分</span></template></el-table-column>
          <el-table-column label="备用链" min-width="150"><template #default="scope">{{ scope.row.fallback_chain.map((id: string) => logicalModels.find((item) => item.id === id)?.nickname || id).join(' → ') || '无' }}</template></el-table-column>
          <el-table-column label="操作" width="110" align="right"><template #default="scope"><el-button link type="primary" @click="openLogicalEditor(scope.row)">配置</el-button></template></el-table-column>
        </el-table>
      </section>
      <section v-else class="admin-image-card logical-models-card">
        <div class="admin-image-card-head"><div><h2>渠道能力矩阵</h2></div><el-button :icon="Refresh" :loading="capabilityLoading" @click="loadCapabilities">刷新</el-button></div>
        <el-table :data="capabilityRows" v-loading="capabilityLoading" stripe>
          <el-table-column label="渠道 / 模型" min-width="240"><template #default="scope"><div class="channel-name-cell"><strong>{{ scope.row.channel_name }}</strong><code>{{ scope.row.model }}</code></div></template></el-table-column>
          <el-table-column label="协议" width="150"><template #default="scope"><div class="admin-job-primary"><span>{{ scope.row.protocol }}</span><code>{{ scope.row.api_format }}</code></div></template></el-table-column>
          <el-table-column label="输入能力" min-width="185"><template #default="scope"><div class="logical-channel-list"><el-tag size="small" :type="scope.row.supports_reference_image ? 'success' : 'info'">{{ scope.row.supports_reference_image ? '参考图' : '无参考图' }}</el-tag><el-tag size="small" :type="scope.row.supports_mask ? 'success' : 'info'">遮罩</el-tag><span>{{ scope.row.max_images_per_job }} 张</span></div></template></el-table-column>
          <el-table-column label="画幅 / 格式" min-width="220"><template #default="scope"><span class="logical-capability-summary">{{ scope.row.sizes.length ? scope.row.sizes.join(' / ') : '默认画幅' }} · {{ scope.row.output_formats.length ? scope.row.output_formats.join(' / ') : '默认格式' }}</span></template></el-table-column>
          <el-table-column label="生成中预览" width="125"><template #default="scope"><el-tag size="small" :type="scope.row.stream_previews ? 'success' : 'info'">{{ scope.row.stream_previews ? (scope.row.stream_previews_mode === 'auto' ? '自动' : '已启用') : '未启用' }}</el-tag></template></el-table-column>
          <el-table-column label="异步查询" width="105"><template #default="scope"><el-tag size="small" :type="scope.row.supports_async_query ? 'success' : 'info'">{{ scope.row.supports_async_query ? '支持' : '无' }}</el-tag></template></el-table-column>
          <el-table-column label="渠道状态" width="105"><template #default="scope"><el-tag size="small" :type="scope.row.channel_enabled && ['healthy', 'degraded'].includes(scope.row.health_status) ? 'success' : scope.row.health_status === 'cooling' ? 'warning' : 'info'">{{ scope.row.channel_enabled ? scope.row.health_status : '已停用' }}</el-tag></template></el-table-column>
        </el-table>
      </section>
    </template>

    <template v-else>
      <el-tabs v-model="storageWorkspace" class="channel-workspace-tabs" @tab-change="changeStorageWorkspace">
        <el-tab-pane name="external" label="外部存储" />
        <el-tab-pane name="backup" label="数据备份" />
        <el-tab-pane name="billing" label="供应商账单" />
      </el-tabs>
      <template v-if="storageWorkspace === 'external'">
        <section v-if="storageConfiguration" class="storage-config-grid">
          <article class="admin-image-card storage-config-card"><div class="storage-config-heading"><div><span class="protocol-card-kicker">当前结果存储</span><h2>{{ storageConfiguration.primary.active ? 'S3 兼容对象存储' : '本地文件存储' }}</h2></div><el-tag :type="storageConfiguration.primary.active && storageConfiguration.primary.credentials_configured ? 'success' : 'info'">{{ storageConfiguration.primary.active ? (storageConfiguration.primary.credentials_configured ? '已配置' : '配置不完整') : '本地模式' }}</el-tag></div><dl class="storage-config-list"><div><dt>Endpoint</dt><dd>{{ storageConfiguration.primary.endpoint || '本地目录 data/images/results' }}</dd></div><div><dt>Region</dt><dd>{{ storageConfiguration.primary.region || '—' }}</dd></div><div><dt>Bucket</dt><dd>{{ storageConfiguration.primary.bucket || '—' }}</dd></div><div><dt>对象前缀</dt><dd><code>{{ storageConfiguration.primary.prefix }}</code></dd></div><div><dt>凭证状态</dt><dd>{{ storageConfiguration.primary.credentials_configured ? '已配置，密钥不在此页展示' : '未配置' }}</dd></div></dl></article>
          <article class="admin-image-card storage-config-card"><div class="storage-config-heading"><div><span class="protocol-card-kicker">主备副本</span><h2>备份存储桶</h2></div><el-tag :type="storageConfiguration.backup.configured ? 'success' : 'warning'">{{ storageConfiguration.backup.configured ? '已配置' : '未配置' }}</el-tag></div><dl class="storage-config-list"><div><dt>Endpoint</dt><dd>{{ storageConfiguration.backup.endpoint || '—' }}</dd></div><div><dt>Region</dt><dd>{{ storageConfiguration.backup.region || '—' }}</dd></div><div><dt>Bucket</dt><dd>{{ storageConfiguration.backup.bucket || '—' }}</dd></div><div><dt>对象前缀</dt><dd><code>{{ storageConfiguration.backup.prefix }}</code></dd></div><div><dt>凭证状态</dt><dd>{{ storageConfiguration.backup.credentials_configured ? '已配置，密钥不在此页展示' : '未配置' }}</dd></div></dl></article>
          <article class="admin-image-card storage-config-card"><div class="storage-config-heading"><div><span class="protocol-card-kicker">隔离演练</span><h2>独立恢复桶</h2></div><el-tag :type="storageConfiguration.restore.configured ? 'success' : 'warning'">{{ storageConfiguration.restore.configured ? '已配置' : '未配置' }}</el-tag></div><dl class="storage-config-list"><div><dt>Endpoint</dt><dd>{{ storageConfiguration.restore.endpoint || '—' }}</dd></div><div><dt>Region</dt><dd>{{ storageConfiguration.restore.region || '—' }}</dd></div><div><dt>Bucket</dt><dd>{{ storageConfiguration.restore.bucket || '—' }}</dd></div><div><dt>临时前缀</dt><dd><code>{{ storageConfiguration.restore.prefix }}</code></dd></div><div><dt>凭证状态</dt><dd>{{ storageConfiguration.restore.credentials_configured ? '已配置，密钥不在此页展示' : '未配置' }}</dd></div></dl><el-button type="primary" plain :disabled="!storageConfiguration.restore.configured" :loading="restoreDrillLoading" @click="runRestoreDrill">运行 SHA-256 隔离演练</el-button></article>
        </section>
        <section v-if="storageConfiguration" class="storage-governance-grid">
          <article class="admin-image-card storage-governance-card">
            <div class="storage-config-heading"><div><span class="protocol-card-kicker">主存储</span><h2>版本与生命周期</h2></div><el-tag :type="storageConfiguration.primary.governance.versioning === 'enabled' ? 'success' : storageConfiguration.primary.governance.error ? 'danger' : 'info'">{{ storageConfiguration.primary.governance.versioning === 'enabled' ? '版本保留已启用' : storageConfiguration.primary.governance.versioning === 'suspended' ? '版本保留已暂停' : '版本保留未启用' }}</el-tag></div>
            <p class="storage-governance-copy">非当前版本保留：{{ storageConfiguration.primary.governance.noncurrent_version_expiration_days ?? '不自动过期' }} 天。当前版本不会被此规则删除。</p>
            <p v-if="storageConfiguration.primary.governance.error" class="storage-governance-error">{{ storageConfiguration.primary.governance.error }}</p>
            <div class="storage-governance-actions"><el-button :disabled="!storageConfiguration.primary.active || Boolean(storageGovernanceAction)" :loading="storageGovernanceAction === 'primary:versioning'" @click="toggleStorageVersioning('primary')">{{ storageConfiguration.primary.governance.versioning === 'enabled' ? '暂停版本保留' : '启用版本保留' }}</el-button><div class="storage-lifecycle-controls"><el-input-number v-model="storageLifecycleDays.primary" :min="1" :max="3650" :step="1" controls-position="right" aria-label="主桶非当前版本保留天数" /><el-button :disabled="!storageConfiguration.primary.active || Boolean(storageGovernanceAction)" :loading="storageGovernanceAction === 'primary:lifecycle'" @click="saveStorageLifecycle('primary')">保存生命周期</el-button></div><el-button v-if="storageConfiguration.primary.governance.noncurrent_version_expiration_days !== null" link :disabled="Boolean(storageGovernanceAction)" @click="saveStorageLifecycle('primary', null)">关闭自动过期</el-button></div>
          </article>
          <article class="admin-image-card storage-governance-card">
            <div class="storage-config-heading"><div><span class="protocol-card-kicker">备份副本</span><h2>版本与生命周期</h2></div><el-tag :type="storageConfiguration.backup.governance.versioning === 'enabled' ? 'success' : storageConfiguration.backup.governance.error ? 'danger' : 'info'">{{ storageConfiguration.backup.governance.versioning === 'enabled' ? '版本保留已启用' : storageConfiguration.backup.governance.versioning === 'suspended' ? '版本保留已暂停' : '版本保留未启用' }}</el-tag></div>
            <p class="storage-governance-copy">非当前版本保留：{{ storageConfiguration.backup.governance.noncurrent_version_expiration_days ?? '不自动过期' }} 天。当前版本不会被此规则删除。</p>
            <p v-if="storageConfiguration.backup.governance.error" class="storage-governance-error">{{ storageConfiguration.backup.governance.error }}</p>
            <div class="storage-governance-actions"><el-button :disabled="!storageConfiguration.backup.configured || Boolean(storageGovernanceAction)" :loading="storageGovernanceAction === 'backup:versioning'" @click="toggleStorageVersioning('backup')">{{ storageConfiguration.backup.governance.versioning === 'enabled' ? '暂停版本保留' : '启用版本保留' }}</el-button><div class="storage-lifecycle-controls"><el-input-number v-model="storageLifecycleDays.backup" :min="1" :max="3650" :step="1" controls-position="right" aria-label="备份桶非当前版本保留天数" /><el-button :disabled="!storageConfiguration.backup.configured || Boolean(storageGovernanceAction)" :loading="storageGovernanceAction === 'backup:lifecycle'" @click="saveStorageLifecycle('backup')">保存生命周期</el-button></div><el-button v-if="storageConfiguration.backup.governance.noncurrent_version_expiration_days !== null" link :disabled="Boolean(storageGovernanceAction)" @click="saveStorageLifecycle('backup', null)">关闭自动过期</el-button></div>
          </article>
        </section>
        <el-empty v-else description="正在读取存储配置" />
      </template>
      <template v-else-if="storageWorkspace === 'backup'">
        <el-tabs v-model="backupView" class="channel-workspace-tabs" @tab-change="changeBackupView"><el-tab-pane name="scan" label="备份与恢复" /><el-tab-pane name="media" label="结果媒体库" /></el-tabs>
        <template v-if="backupView === 'scan'">
          <section class="admin-image-card backup-scan-panel" v-loading="backupLoading">
            <div class="admin-image-card-head"><div><h2>对象备份清单</h2><p>按需核对数据库资产与主桶、备份桶对象，单次最多扫描 5000 条。</p></div><div class="media-library-actions"><el-button :icon="Download" :disabled="!backupScan" @click="exportBackupManifest">导出 JSON 清单</el-button><el-button :icon="Refresh" :loading="backupLoading" @click="loadBackupScan">扫描存储</el-button><el-button type="primary" plain :disabled="!storageConfiguration?.restore.configured" :loading="restoreDrillLoading" @click="runRestoreDrill">恢复桶隔离演练</el-button></div></div>
            <div v-if="backupScan" class="image-stat-grid backup-stat-grid"><div class="image-stat-card"><span>活动资产</span><strong>{{ backupScan.total_assets }}</strong></div><div class="image-stat-card is-red"><span>主存储缺失</span><strong>{{ backupScan.primary_missing }}</strong></div><div class="image-stat-card is-blue"><span>备份缺失</span><strong>{{ backupScan.backup_configured ? backupScan.backup_missing : '未配置' }}</strong></div><div class="image-stat-card is-amber"><span>孤儿主对象 / 备份对象</span><strong>{{ backupScan.primary_orphans.length }} / {{ backupScan.backup_orphans.length }}</strong></div></div>
            <div v-if="backupScan && !backupScan.backup_configured" class="channel-notice">尚未配置独立备份桶。添加 IMAGE_S3_BACKUP_* 环境变量后即可扫描和补齐备份。</div>
            <div v-if="backupScan?.truncated" class="channel-notice">当前只检查最新 {{ backupScan.scanned_assets }} 条资产。全量活动资产共 {{ backupScan.total_assets }} 条。</div>
            <div v-if="backupScan && !backupScan.orphan_scan_complete" class="channel-notice">对象清单达到单次 5000 条扫描上限，孤儿对象统计为部分结果，请导出清单并分批核查。</div>
            <el-table v-if="backupScan" :data="backupRows" stripe><el-table-column label="图片" width="84"><template #default="scope"><img class="backup-row-thumb" :src="`/api/admin/image/assets/${scope.row.id}/file`" alt="生图结果" /></template></el-table-column><el-table-column prop="id" label="资产 ID" min-width="170" /><el-table-column prop="job_id" label="任务 ID" min-width="170" /><el-table-column label="文件" width="130"><template #default="scope">{{ scope.row.bytes }} B · {{ scope.row.mime }}</template></el-table-column><el-table-column label="主存储" width="110"><template #default="scope"><el-tag size="small" :type="scope.row.primary_exists ? 'success' : 'danger'">{{ scope.row.primary_exists ? '存在' : '缺失' }}</el-tag></template></el-table-column><el-table-column label="备份副本" width="115"><template #default="scope"><el-tag size="small" :type="scope.row.backup_exists ? 'success' : backupScan?.backup_configured ? 'warning' : 'info'">{{ scope.row.backup_exists ? '已备份' : backupScan?.backup_configured ? '缺失' : '未配置' }}</el-tag></template></el-table-column><el-table-column label="对象操作" width="180" align="right"><template #default="scope"><el-button v-if="!scope.row.backup_exists" link type="primary" :disabled="!backupScan?.backup_configured || !scope.row.primary_exists" :loading="backupActionId === scope.row.id" @click="backupAsset(scope.row.id)">备份</el-button><el-button v-if="!scope.row.primary_exists && scope.row.backup_exists" link type="warning" :loading="backupActionId === scope.row.id" @click="restoreAsset(scope.row.id)">恢复</el-button></template></el-table-column></el-table>
            <p v-if="backupScan" class="attempt-total">{{ backupScan.scanned_assets }} / {{ backupScan.total_assets }} 条已扫描，列表显示最新 {{ backupRows.length }} 条，完整扫描结果可导出 JSON。</p>
            <div v-if="backupScan?.backup_orphans.length" class="backup-orphans"><h3>备份桶孤儿对象 <span>{{ backupScan.backup_orphans.length }}</span></h3><code v-for="item in backupScan.backup_orphans.slice(0, 30)" :key="item.key">{{ item.key }} · {{ item.bytes }} B</code></div>
          </section>
        </template>
        <template v-else>
      <div class="image-stat-grid"><div class="image-stat-card"><span>结果对象</span><strong>{{ assetSummary.total }}</strong></div><div class="image-stat-card is-blue"><span>占用空间</span><strong>{{ (assetSummary.total_bytes / 1024 / 1024).toFixed(1) }} MB</strong></div></div>
      <section class="admin-image-card media-library-card">
        <div class="admin-image-card-head"><div><h2>结果媒体库</h2><p>支持按任务、图片 ID、提示词和用户搜索，可按页预览和批量清理。</p><el-tag size="small" effect="plain">{{ assetSummary.storage_mode === 's3' ? 'S3 兼容对象存储' : '本地文件存储' }}</el-tag></div><div class="media-library-actions"><el-button :icon="Check" :disabled="!assets.length" @click="togglePageAssetSelection">{{ assets.length && assets.every((asset) => selectedAssetIds.has(asset.id)) ? '取消选中本页' : '全选本页' }}</el-button><el-button type="danger" plain :icon="Delete" :disabled="!selectedAssetIds.size" :loading="assetDeletePending" @click="deleteSelectedAssets">删除选中 {{ selectedAssetIds.size || '' }}</el-button><el-button :icon="Download" :disabled="!assets.length" @click="exportMediaManifest">导出当前页清单</el-button><el-button :icon="Refresh" :loading="loading" @click="loadAssets">重新盘点</el-button></div></div>
        <div class="media-search-row"><el-input v-model="assetQuery" :prefix-icon="Search" clearable placeholder="搜索图片 ID、任务、提示词或用户" @keyup.enter="searchAssets" /><el-button type="primary" @click="searchAssets">搜索</el-button></div>
        <div v-loading="loading" class="admin-media-grid">
          <article v-for="asset in assets" :key="asset.id" class="admin-media-item" :class="{ selected: selectedAssetIds.has(asset.id) }">
            <button type="button" class="admin-media-preview-button" :aria-label="`预览图片 ${asset.id}`" @click="previewAsset = asset"><img v-if="asset.exists" :src="`/api/admin/image/assets/${asset.id}/file`" alt="生图结果" loading="lazy" /><span v-else class="admin-media-missing"><el-icon><Picture /></el-icon>文件缺失</span></button>
            <span class="admin-media-meta"><strong>{{ asset.width && asset.height ? `${asset.width}×${asset.height}` : asset.mime }}</strong><small>{{ (asset.bytes / 1024).toFixed(1) }} KB</small></span>
            <button type="button" class="admin-media-select" role="checkbox" :aria-checked="selectedAssetIds.has(asset.id)" :aria-label="`${selectedAssetIds.has(asset.id) ? '取消选择' : '选择'}图片 ${asset.id}`" @click="toggleAssetSelection(asset.id)">{{ selectedAssetIds.has(asset.id) ? '✓' : '' }}</button>
          </article>
          <el-empty v-if="!loading && !assets.length" description="还没有生成图片" />
        </div>
        <TablePaginationBar v-model:page="assetsPage" v-model:page-size="assetsPageSize" :total="assetSummary.total" :page-sizes="[40, 100, 200]" @current-change="loadAssets" @size-change="assetsPage = 1; loadAssets()" />
      </section>
      </template>
      </template>
      <template v-else>
        <section class="admin-image-card billing-workspace" v-loading="billingLoading">
          <div class="admin-image-card-head"><div><h2>供应商账单对账</h2><p>按上海时区自然月统计成功图片的渠道成本估算，并和人工录入账单对比。</p></div><div class="media-library-actions"><el-date-picker v-model="billingPeriod" type="month" value-format="YYYY-MM" format="YYYY 年 M 月" :clearable="false" @change="loadBilling" /><el-button :icon="Refresh" :loading="billingLoading" @click="loadBilling">刷新账单</el-button></div></div>
          <div class="billing-summary-grid"><article><span>成功图片</span><strong>{{ billing?.image_count || 0 }}</strong></article><article v-for="item in billing?.totals_by_currency || []" :key="item.currency"><span>{{ item.currency }} 估算 / 实际</span><strong>{{ money(item.estimated_cost_cents) }} / {{ money(item.actual_cost_cents) }}</strong><small :class="item.difference_cents > 0 ? 'is-over' : item.difference_cents < 0 ? 'is-under' : ''">差额 {{ item.currency }} {{ money(item.difference_cents) }}</small></article><el-empty v-if="billing && !billing.totals_by_currency.length" description="本月还没有生成结果或账单" /></div>
          <section class="billing-inner-panel"><div class="billing-inner-head"><div><h3>渠道成本</h3><p>估算费用按任务创建时保存的渠道单张成本计算。</p></div></div><el-table :data="billing?.channels || []" stripe><el-table-column prop="channel_name" label="渠道" min-width="180" /><el-table-column label="图片数" width="100"><template #default="scope">{{ scope.row.image_count }}</template></el-table-column><el-table-column label="币种" width="90"><template #default="scope">{{ scope.row.currency }}</template></el-table-column><el-table-column label="估算费用" width="130"><template #default="scope">{{ scope.row.currency }} {{ money(scope.row.estimated_cost_cents) }}</template></el-table-column><el-table-column label="实际账单" width="130"><template #default="scope">{{ scope.row.currency }} {{ money(scope.row.actual_cost_cents) }}</template></el-table-column><el-table-column label="差额" width="130"><template #default="scope">{{ scope.row.currency }} {{ money(scope.row.difference_cents) }}</template></el-table-column><el-table-column v-if="!billing?.channels.length" label="说明"><template #default>本月暂无渠道成本数据</template></el-table-column></el-table></section>
          <section class="billing-inner-panel"><div class="billing-inner-head"><div><h3>录入供应商账单</h3><p>按渠道和币种记录实际账单金额，便于与估算费用逐项核对。</p></div></div><el-form label-position="top" class="billing-entry-form"><el-form-item label="渠道"><el-select v-model="billingChannelId" filterable style="width: 100%" placeholder="选择渠道"><el-option v-for="channel in summary?.channels || []" :key="channel.id" :label="channel.name" :value="channel.id" /></el-select></el-form-item><el-form-item label="账单金额"><el-input-number v-model="billingAmount" :min="0.01" :max="1000000000" :precision="2" :step="1" controls-position="right" /></el-form-item><el-form-item label="币种"><el-input v-model="billingCurrency" maxlength="3" /></el-form-item><el-form-item label="账单号 / 说明"><el-input v-model="billingReference" maxlength="240" placeholder="例如账单编号或结算说明" /></el-form-item><el-button type="primary" :loading="billingSaving" @click="addBillingEntry">保存账单</el-button></el-form></section>
          <section class="billing-inner-panel"><div class="billing-inner-head"><div><h3>账单记录</h3><p>{{ billing?.entries.length || 0 }} 条</p></div></div><el-table :data="billing?.entries || []" stripe><el-table-column prop="created_at" label="录入时间" width="190" /><el-table-column prop="channel_name" label="渠道" min-width="160" /><el-table-column label="实收金额" width="150"><template #default="scope">{{ scope.row.currency }} {{ money(scope.row.amount_cents) }}</template></el-table-column><el-table-column prop="reference" label="账单号 / 说明" min-width="240" /><el-table-column label="操作" width="90" align="right"><template #default="scope"><el-button link type="danger" :icon="Delete" aria-label="删除账单" @click="removeBillingEntry(scope.row.id, scope.row.reference)" /></template></el-table-column><el-table-column v-if="!billing?.entries.length" label="说明"><template #default>当前月份没有录入账单</template></el-table-column></el-table></section>
        </section>
      </template>
    </template>

    <el-drawer v-model="jobDetailVisible" :with-header="false" size="min(760px, 94vw)" class="admin-job-drawer">
      <div v-loading="jobDetailLoading" class="admin-job-detail" v-if="activeJob">
        <header><div><div class="image-eyebrow"><el-icon><VideoPlay /></el-icon>任务运维</div><h2>{{ statusLabel(activeJob.status) }}</h2><code>{{ activeJob.id }}</code></div><el-button circle aria-label="关闭任务详情" @click="jobDetailVisible = false">×</el-button></header>
        <div class="admin-job-detail-content">
          <section class="admin-job-detail-section"><h3>任务信息</h3><dl class="admin-job-detail-grid"><div><dt>用户</dt><dd>{{ activeJob.username || `用户 ${activeJob.owner_id}` }}</dd></div><div><dt>模型 / 渠道</dt><dd>{{ activeJob.model }} · {{ activeJob.provider }}</dd></div><div><dt>请求张数</dt><dd>{{ activeJob.requested_images }}</dd></div><div><dt>已保存结果</dt><dd>{{ activeJob.assets.length }}</dd></div><div><dt>创建时间</dt><dd>{{ new Date(activeJob.created_at).toLocaleString() }}</dd></div><div><dt>Worker</dt><dd>{{ activeJob.worker_id || '未领取' }}</dd></div></dl></section>
          <section class="admin-job-detail-section"><h3>输入提示词</h3><p class="admin-job-prompt">{{ activeJob.prompt }}</p><p v-if="activeJob.negative_prompt" class="admin-job-prompt-muted">负面提示词 · {{ activeJob.negative_prompt }}</p></section>
          <section class="admin-job-detail-section"><h3>请求参数</h3><pre>{{ JSON.stringify(activeJob.params, null, 2) }}</pre></section>
          <section v-if="activeJob.error_message" class="admin-job-detail-section"><h3>错误信息</h3><p class="admin-job-error-text">{{ activeJob.error_code }} · {{ activeJob.error_message }}</p></section>
          <section v-if="activeJob.status === 'needs_review'" class="admin-job-detail-section review-resolution-panel">
            <div><h3>人工核对</h3><p>提交响应不确定时任务不会自动重试。先查上游任务，再补录结果或确认上游未创建。</p></div>
            <label>上游任务 ID<el-input v-model="reviewProviderTaskId" maxlength="200" placeholder="渠道返回的任务 ID" /></label>
            <el-button :icon="Refresh" :loading="jobActionPending" :disabled="!reviewProviderTaskId.trim() && !activeJob.attempts?.some((attempt) => typeof attempt.provider_task_id === 'string' && attempt.provider_task_id)" @click="resumeReviewQuery">继续查询上游</el-button>
            <label>结果图片 HTTPS 地址，每行一个<el-input v-model="reviewResultUrls" type="textarea" :rows="3" resize="vertical" :placeholder="`可填写 1 到 ${activeJob.requested_images} 个公开 HTTPS 图片地址`" /></label>
            <label>核对说明<el-input v-model="reviewFailureReason" maxlength="300" placeholder="可选说明，确认失败时必填" /></label>
            <div class="review-resolution-actions"><el-button type="success" plain :loading="jobActionPending" :disabled="!reviewResultUrls.trim()" @click="provideReviewResults">补录结果图片</el-button><el-button type="danger" plain :loading="jobActionPending" :disabled="!reviewFailureReason.trim()" @click="confirmReviewFailed">确认上游未创建</el-button></div>
          </section>
          <section v-if="activeJob.assets.length" class="admin-job-detail-section"><h3>生成结果</h3><div class="admin-job-assets"><button v-for="asset in activeJob.assets" :key="asset.id" type="button" @click="previewJobAsset(asset, activeJob)"><img :src="asset.thumbnail_url || asset.url" alt="生成结果" loading="lazy" decoding="async" @error="fallbackThumbnailToOriginal($event, asset.url)" /><span>{{ asset.width && asset.height ? `${asset.width}×${asset.height}` : asset.mime }}</span></button></div></section>
          <div v-else-if="activeJob.assets_cleaned" class="channel-notice">该任务的生成结果原图、缩略图和备份副本已超过保留期或被管理员清理，任务记录仍然保留。</div>
          <section v-if="activeJob.attempts?.length" class="admin-job-detail-section"><h3>调用记录</h3><div v-for="attempt in activeJob.attempts" :key="String(attempt.id)" class="admin-job-attempt"><strong>第 {{ attempt.attempt_no }} 次 · {{ statusLabel(String(attempt.status)) }}</strong><span>{{ attempt.worker_id || 'Worker 未领取' }}<template v-if="attempt.provider_task_id"> · 上游 ID {{ attempt.provider_task_id }}</template><template v-if="attempt.next_poll_at"> · 下次查询 {{ new Date(String(attempt.next_poll_at)).toLocaleString() }}</template></span><p v-if="attempt.error_message">{{ attempt.error_code }} · {{ attempt.error_message }}</p></div></section>
        </div>
        <footer><el-button v-if="['queued', 'running', 'needs_review'].includes(activeJob.status)" type="warning" plain :loading="jobActionPending" @click="runJobAction('cancel')">取消任务</el-button><el-button v-if="['failed', 'timed_out', 'cancelled'].includes(activeJob.status)" type="primary" :loading="jobActionPending" @click="runJobAction('retry')">重试任务</el-button></footer>
      </div>
    </el-drawer>

    <el-dialog :model-value="Boolean(previewAsset)" title="图片预览" width="min(840px, 92vw)" class="admin-media-preview" @update:model-value="(visible: boolean) => !visible && (previewAsset = null)">
      <template v-if="previewAsset"><img :src="`/api/admin/image/assets/${previewAsset.id}/file`" alt="生图结果" /><dl><div><dt>对象 ID</dt><dd>{{ previewAsset.id }}</dd></div><div><dt>任务 ID</dt><dd>{{ previewAsset.job_id }}</dd></div><div><dt>尺寸</dt><dd>{{ previewAsset.width && previewAsset.height ? `${previewAsset.width}×${previewAsset.height}` : '—' }}</dd></div><div><dt>大小</dt><dd>{{ (previewAsset.bytes / 1024).toFixed(1) }} KB</dd></div></dl></template>
    </el-dialog>

    <el-drawer v-model="logicalDrawerVisible" :with-header="false" size="min(720px, 94vw)" class="admin-logical-drawer">
      <div v-if="logicalEditing" class="logical-drawer-shell">
        <header class="channel-drawer-header"><div class="channel-drawer-title"><div class="image-eyebrow"><el-icon><Setting /></el-icon>逻辑模型配置</div><h2>{{ logicalDraft.nickname || logicalDraft.id }}</h2><code>{{ logicalDraft.id }}</code></div><el-button circle aria-label="关闭逻辑模型配置" @click="logicalDrawerVisible = false">×</el-button></header>
        <div class="logical-drawer-content">
          <el-form label-position="top" class="logical-config-form">
            <div class="logical-config-grid">
              <el-form-item label="模型昵称"><el-input v-model="logicalDraft.nickname" maxlength="120" placeholder="用于工作台显示的名称" /></el-form-item>
              <el-form-item label="模型状态"><el-switch v-model="logicalDraft.enabled" active-text="启用" inactive-text="停用" /></el-form-item>
              <el-form-item label="设为工作台默认模型"><el-switch v-model="logicalDraft.is_default" :disabled="!logicalDraft.enabled" /></el-form-item>
              <el-form-item label="基础积分"><el-input-number v-model="logicalDraft.base_points" :min="0" :max="1000000" controls-position="right" /></el-form-item>
            </div>
            <section class="logical-binding-editor"><div><h3>上游渠道绑定</h3><p>优先级数字越小越先尝试，同优先级按权重随机分配。</p></div><div v-for="binding in logicalBindings" :key="`${binding.channel_id}-${binding.upstream_model}`" class="logical-binding-row"><div><strong>{{ binding.channel_name }}</strong><code>{{ binding.upstream_model }}</code></div><el-input-number v-model="binding.priority" :min="0" :max="10000" controls-position="right" /><el-input-number v-model="binding.weight" :min="1" :max="1000" controls-position="right" /><el-switch v-model="binding.enabled" /></div><el-empty v-if="!logicalBindings.length" description="当前没有渠道绑定，请同步模型目录" /></section>
            <section class="logical-binding-editor"><div><h3>生成能力</h3><p>能力限制会同时用于工作台控件和服务端请求校验。</p></div><div class="logical-config-grid"><el-form-item label="单次最多张数"><el-input-number v-model="logicalDraft.max_images_per_job" :min="1" :max="4" controls-position="right" /></el-form-item><el-form-item label="支持参考图"><el-switch v-model="logicalDraft.supports_reference_image" /></el-form-item><el-form-item label="支持遮罩"><el-switch v-model="logicalDraft.supports_mask" /></el-form-item><el-form-item label="允许比例"><el-input v-model="logicalDraft.sizes_text" placeholder="1:1, 4:3, 3:4, 16:9" /></el-form-item><el-form-item label="允许质量"><el-input v-model="logicalDraft.qualities_text" placeholder="auto, low, medium, high" /></el-form-item><el-form-item label="允许格式"><el-input v-model="logicalDraft.formats_text" placeholder="png, jpeg, webp" /></el-form-item></div></section>
            <el-form-item label="备用模型链"><el-select v-model="logicalDraft.fallback_chain" multiple filterable style="width: 100%" placeholder="按尝试顺序选择备用模型"><el-option v-for="model in logicalModels.filter((item) => item.id !== logicalDraft.id && item.enabled)" :key="model.id" :label="`${model.nickname} · ${model.id}`" :value="model.id" /></el-select><p class="logical-editor-help">仅在本模型所有绑定不可用时按顺序回退。不能选择自身。</p></el-form-item>
          </el-form>
        </div>
        <footer class="channel-drawer-footer"><el-button @click="logicalDrawerVisible = false">取消</el-button><el-button type="primary" :loading="logicalSaving" @click="saveLogicalModel">保存逻辑模型</el-button></footer>
      </div>
    </el-drawer>

    <el-drawer v-model="channelDrawerVisible" :with-header="false" size="min(760px, 94vw)" class="admin-channel-drawer">
      <div class="channel-drawer-shell">
        <header class="channel-drawer-header">
          <div class="channel-drawer-title">
            <div class="image-eyebrow"><el-icon><Setting /></el-icon>资源与集成</div>
            <h2>{{ editing?.name || form.name || '新模型渠道' }}</h2>
            <code>{{ form.base_url || '本地模拟渠道' }}</code>
          </div>
          <el-button circle aria-label="关闭" @click="channelDrawerVisible = false">×</el-button>
        </header>
        <el-tabs v-model="channelSection" class="channel-drawer-tabs">
          <el-tab-pane label="概览" name="overview">
            <div v-if="editing" class="channel-overview">
              <section class="channel-overview-summary">
                <div class="channel-name-line">
                  <span>{{ providerLabel(editing) }}</span>
                  <el-tag size="small" :type="editing.enabled ? 'success' : 'info'">{{ editing.enabled ? '已启用' : '已停用' }}</el-tag>
                  <el-tag size="small" effect="plain">{{ editing.models.length }} 个模型</el-tag>
                </div>
                <code>{{ editing.base_url || '本地模拟渠道' }}</code>
              </section>
              <div class="channel-info-grid">
                <article><span>渠道协议</span><strong>{{ providerLabel(editing) }}</strong></article>
                <article><span>鉴权方式</span><strong>{{ editing.auth_mode === 'none' ? '无需鉴权' : editing.auth_mode === 'x-api-key' ? 'X-API-Key' : editing.auth_mode === 'custom' ? editing.auth_header : 'Bearer' }}</strong></article>
                <article><span>默认模型</span><code>{{ editing.model }}</code></article>
                <article><span>优先级</span><strong>{{ editing.priority }}</strong></article>
                <article><span>API Key</span><strong>{{ editing.auth_mode === 'none' ? '无需配置' : editing.masked_api_key || '未配置' }}</strong></article>
                <article v-if="channelHasModelCategory(editing, 'image')"><span>单张上游成本</span><strong>{{ editing.cost_currency }} {{ (editing.cost_per_image_cents / 100).toFixed(2) }}</strong></article>
                <article><span>密钥更新时间</span><strong>{{ editing.api_key_updated_at ? new Date(editing.api_key_updated_at).toLocaleString() : '—' }}</strong></article>
                <article><span>健康状态</span><strong>{{ editing.health_status }}</strong></article>
                <article><span>连续失败</span><strong>{{ editing.consecutive_failures }}</strong></article>
                <article><span>最近探测</span><strong>{{ editing.last_probe_at ? (editing.last_probe_ok ? '通过' : '失败') : '尚未探测' }}</strong></article>
                <template v-if="channelHasModelCategory(editing, 'image')">
                  <article><span>文生图路径</span><code>{{ editing.create_path || '按协议默认' }}</code></article>
                  <article><span>图生图路径</span><code>{{ editing.edit_path || '按协议默认' }}</code></article>
                  <article v-if="editing.query_path"><span>异步查询路径</span><code>{{ editing.query_path }}</code></article>
                </template>
              </div>
              <p v-if="editing.last_probe_message" class="channel-notice">{{ editing.last_probe_message }}</p>
              <p v-if="editing.last_error" class="channel-notice is-error">{{ editing.last_error }}</p>
            </div>
            <el-empty v-else description="先保存渠道配置，之后可以查看渠道状态。" />
          </el-tab-pane>
          <el-tab-pane label="渠道配置" name="config">
            <el-form label-position="top" class="channel-config-form">
              <div class="channel-form-grid">
                <el-form-item label="渠道名称" required><el-input v-model="form.name" placeholder="例如：主生图渠道" /></el-form-item>
                <el-form-item label="协议">
                  <el-select :model-value="form.protocol" style="width: 100%" @update:model-value="setProtocol">
                    <el-option v-for="protocol in protocolDefinitions" :key="protocol.id" :label="protocol.label" :value="protocol.id" />
                    <el-option label="本地 Fake（开发验收）" value="fake" />
                  </el-select>
                </el-form-item>
                <el-form-item label="优先级"><el-input-number v-model="form.priority" :min="0" :max="10000" controls-position="right" /></el-form-item>
                <template v-if="hasImageModelInForm">
                  <el-form-item label="单张上游成本"><el-input-number v-model="form.cost_per_image" :min="0" :max="1000000" :precision="2" :step="0.01" controls-position="right" /></el-form-item>
                  <el-form-item label="成本币种"><el-input v-model="form.cost_currency" maxlength="3" placeholder="USD" /></el-form-item>
                </template>
                <el-form-item label="Base URL" :required="form.protocol !== 'fake'" class="wide-field"><el-input v-model="form.base_url" :disabled="form.protocol === 'fake'" :placeholder="selectedProtocol.baseUrl" /></el-form-item>
                <el-form-item label="API Key" class="wide-field"><el-input v-model="form.api_key" type="password" show-password :disabled="form.protocol === 'fake' || form.auth_mode === 'none'" :placeholder="form.auth_mode === 'none' ? '当前鉴权方式无需 API Key' : editing?.has_api_key ? `${editing.masked_api_key}，留空表示保持原密钥` : '输入 API Key'" /></el-form-item>
                <el-form-item label="鉴权方式">
                  <el-select v-model="form.auth_mode" style="width: 100%" :disabled="form.protocol === 'fake'">
                    <el-option label="Authorization: Bearer" value="bearer" /><el-option label="X-API-Key" value="x-api-key" /><el-option label="自定义请求头" value="custom" /><el-option label="无需鉴权" value="none" />
                  </el-select>
                </el-form-item>
                <el-form-item v-if="form.auth_mode === 'custom'" label="鉴权请求头"><el-input v-model="form.auth_header" placeholder="例如 X-Token" /></el-form-item>
                <el-form-item v-if="form.auth_mode === 'custom' || form.auth_mode === 'bearer'" label="鉴权值前缀"><el-input v-model="form.auth_prefix" :placeholder="form.auth_mode === 'bearer' ? 'Bearer' : '例如 Token'" /></el-form-item>
                <el-form-item label="渠道状态"><el-switch v-model="form.enabled" active-text="启用" inactive-text="停用" /></el-form-item>
                <el-form-item label="默认模型" class="wide-field"><el-select v-model="form.model" filterable allow-create default-first-option style="width: 100%" placeholder="先拉取或填写模型名"><el-option v-for="item in modelOptions" :key="item" :label="item" :value="item" /></el-select></el-form-item>
                <el-form-item label="上游模型目录" class="wide-field">
                  <el-input v-model="form.models_text" type="textarea" :rows="5" resize="vertical" placeholder="一行一个模型名称" />
                  <template #label><div class="model-list-label"><span>模型列表</span><el-button link type="primary" :loading="discoveringModels" :disabled="form.protocol === 'fake' || !form.base_url" @click="discoverModels">{{ discoveringModels ? '正在拉取…' : '拉取模型' }}</el-button></div></template>
                </el-form-item>
              </div>
              <p v-if="discoveryMessage" class="channel-notice" :class="{ 'is-error': !discoveryMessage.ok }">{{ discoveryMessage.text }}</p>
              <p class="channel-config-note">{{ hasImageModelInForm ? '图片模型使用 Images API，文字和视觉模型使用 Chat Completions。' : 'OpenAI 兼容 Chat Completions 接口。' }} API Key 会加密存储。</p>
              <details v-if="hasImageModelInForm" class="channel-advanced-settings">
                <summary>高级设置</summary>
                <div class="channel-advanced-grid">
                  <el-form-item label="文生图路径"><el-input v-model="form.create_path" :disabled="form.protocol === 'fake'" :placeholder="form.protocol === 'stable-diffusion' ? 'sdapi/v1/txt2img' : 'images/generations'" /></el-form-item>
                  <el-form-item label="图生图路径"><el-input v-model="form.edit_path" :disabled="form.protocol === 'fake'" :placeholder="form.protocol === 'stable-diffusion' ? 'sdapi/v1/img2img' : 'images/edits'" /></el-form-item>
                  <el-form-item v-if="form.protocol !== 'stable-diffusion'" label="异步查询路径"><el-input v-model="form.query_path" :disabled="form.protocol === 'fake'" placeholder="例如 tasks/:task_id" /></el-form-item>
                </div>
                <div class="model-route-editor">
                  <div class="model-route-heading"><div><h3>模型级路由</h3><p>单个模型可覆盖渠道协议、请求格式和接口路径。</p></div><el-tag size="small" effect="plain">{{ modelRoutes.length }} 个覆盖</el-tag></div>
                  <el-form-item label="路由模型"><el-select :model-value="routeModel" style="width: 100%" placeholder="先添加上游模型" @update:model-value="loadRouteDraft"><el-option v-for="item in imageModelOptions" :key="item" :label="item" :value="item" /></el-select></el-form-item>
                  <div class="channel-route-grid">
                    <el-form-item label="API 格式"><el-select v-model="routeDraft.api_format" style="width: 100%"><el-option label="OpenAI Images" value="openai" /><el-option label="JSON 参考图兼容格式" value="compatible" /></el-select></el-form-item>
                    <el-form-item label="路由协议"><el-select v-model="routeDraft.protocol" clearable style="width: 100%"><el-option v-for="protocol in protocolDefinitions" :key="protocol.id" :label="protocol.label" :value="protocol.id" /></el-select></el-form-item>
                    <el-form-item label="文生图路径"><el-input v-model="routeDraft.create_path" placeholder="沿用渠道默认值" /></el-form-item>
                    <el-form-item label="图生图路径"><el-input v-model="routeDraft.edit_path" placeholder="沿用渠道默认值" /></el-form-item>
                    <el-form-item label="模型查询路径"><el-input v-model="routeDraft.query_path" placeholder="例如 tasks/:task_id" /></el-form-item>
                    <el-form-item label="结果字段"><el-input v-model="routeDraft.result_field" placeholder="data[*].url 或 data[*].b64_json" /></el-form-item>
                  </div>
                  <el-form-item label="请求字段模板"><el-input v-model="routeDraft.request_template" type="textarea" :rows="4" resize="vertical" placeholder="留空使用所选 API 格式默认请求" /></el-form-item>
                  <p class="template-help">支持 model、prompt、negativePrompt、size、quality、count、outputFormat、image_urls、image_url 和 mask_url 模板变量。</p>
                  <div class="route-editor-actions"><el-checkbox v-model="routeDraft.supports_reference_image">支持参考图</el-checkbox><el-checkbox v-model="routeDraft.stream_previews" :disabled="routeDraft.api_format !== 'openai' || (routeDraft.protocol ? routeDraft.protocol !== 'openai' : form.protocol !== 'openai')">生成中预览</el-checkbox><div><el-button v-if="modelRoutes.some((route) => route.model === routeModel)" text type="danger" @click="clearModelRoute">清除专属路由</el-button><el-button type="primary" plain @click="saveModelRoute">保存此模型路由</el-button></div></div>
                </div>
              </details>
            </el-form>
          </el-tab-pane>
          <el-tab-pane label="上游模型" name="models">
            <div class="model-catalog-head">
              <div><h3>上游模型目录</h3><p>工作台模型选择与渠道默认模型来自此目录。</p></div>
              <el-tag effect="plain">{{ modelOptions.length }} 个模型</el-tag>
            </div>
            <div v-if="modelOptions.length" class="model-catalog-list">
              <div v-for="item in modelOptions" :key="item" class="model-catalog-row">
                <div>
                  <code>{{ item }}</code>
                  <span>{{ modelCategoryLabel(formModelCategory(item)) }} · {{ modelCategoryOverrides[item] ? '手动' : '自动识别' }}</span>
                </div>
                <div class="model-catalog-actions">
                  <el-select :model-value="modelCategoryOverrides[item] || ''" size="small" style="width: 118px" @update:model-value="setModelCategoryOverride(item, $event)">
                    <el-option label="自动识别" value="" />
                    <el-option label="图片模型" value="image" />
                    <el-option label="文字模型" value="text" />
                    <el-option label="视觉模型" value="vision" />
                  </el-select>
                  <el-tag v-if="item === form.model" size="small" type="primary">默认</el-tag>
                </div>
              </div>
            </div>
            <el-empty v-else description="渠道模型目录为空，请先在渠道配置中添加模型。" />
          </el-tab-pane>
        </el-tabs>
        <footer class="channel-drawer-footer">
          <el-button @click="channelDrawerVisible = false">关闭</el-button>
          <el-button v-if="channelSection !== 'config' && editing" @click="channelSection = 'config'">编辑配置</el-button>
          <el-button v-if="editing && editing.provider === 'openai-compatible' && channelSection === 'overview'" @click="probe(editing)">测试渠道</el-button>
          <el-button v-if="editing && editing.provider === 'openai-compatible' && channelSection === 'models'" @click="probe(editing, true)">同步上游模型</el-button>
          <el-button v-if="channelSection === 'config'" type="primary" :loading="saving" @click="saveChannel">保存渠道</el-button>
        </footer>
      </div>
    </el-drawer>

    <el-dialog
      v-model="ecomTemplateDialogVisible"
      :title="ecomTemplateEditing ? '编辑电商模板' : '新增电商模板'"
      width="min(920px, 94vw)"
    >
      <el-form label-position="top" class="ecom-admin-dialog-form">
        <div class="ecom-admin-dialog-grid">
          <el-form-item label="模板 ID">
            <el-input v-model="ecomTemplateForm.id" :disabled="Boolean(ecomTemplateEditing)" maxlength="80" placeholder="例如 flat-lay-pro" />
          </el-form-item>
          <el-form-item label="模板名称">
            <el-input v-model="ecomTemplateForm.name" maxlength="120" />
          </el-form-item>
          <el-form-item label="适用分组">
            <el-select v-model="ecomTemplateForm.groups" multiple style="width: 100%">
              <el-option v-for="item in ECOM_GROUP_OPTIONS" :key="item.value" :label="item.label" :value="item.value" />
            </el-select>
          </el-form-item>
          <el-form-item label="参考图">
            <el-switch v-model="ecomTemplateForm.supportsReference" active-text="支持" inactive-text="不支持" />
          </el-form-item>
          <el-form-item label="关键词">
            <el-input v-model="ecomTemplateForm.keywordsText" placeholder="逗号或换行分隔" />
          </el-form-item>
          <el-form-item label="触发短语">
            <el-input v-model="ecomTemplateForm.triggersText" type="textarea" :rows="2" placeholder="每行一条" />
          </el-form-item>
        </div>

        <section class="ecom-admin-dialog-section">
          <div class="ecom-admin-dialog-section-head">
            <strong>提示词模板</strong>
            <el-button size="small" :icon="Plus" @click="addEcomPromptField">添加字段</el-button>
          </div>
          <div class="ecom-prompt-field-list">
            <div v-for="(field, index) in ecomTemplateForm.promptFields" :key="index" class="ecom-prompt-field-row">
              <el-input v-model="field.key" maxlength="80" placeholder="字段名" />
              <el-input v-model="field.value" type="textarea" :autosize="{ minRows: 2, maxRows: 6 }" placeholder="提示词内容" />
              <el-button circle type="danger" plain :icon="Delete" aria-label="删除提示词字段" @click="removeEcomPromptField(index)" />
            </div>
          </div>
        </section>

        <div class="ecom-admin-dialog-grid">
          <el-form-item label="风格变体（JSON）">
            <el-input v-model="ecomTemplateForm.variantsJson" type="textarea" :rows="5" class="ecom-json-input" />
          </el-form-item>
          <el-form-item label="默认字段（JSON）">
            <el-input v-model="ecomTemplateForm.defaultsJson" type="textarea" :rows="5" class="ecom-json-input" />
          </el-form-item>
          <el-form-item label="类目提示（JSON）">
            <el-input v-model="ecomTemplateForm.categoryTipsJson" type="textarea" :rows="4" class="ecom-json-input" />
          </el-form-item>
          <el-form-item label="动态结构（JSON）">
            <el-input v-model="ecomTemplateForm.structureSpecJson" type="textarea" :rows="5" class="ecom-json-input" />
          </el-form-item>
          <el-form-item label="示例（每行一条）">
            <el-input v-model="ecomTemplateForm.examplesText" type="textarea" :rows="4" />
          </el-form-item>
        </div>
        <el-form-item label="通用注意事项">
          <el-input v-model="ecomTemplateForm.antiAiTips" type="textarea" :rows="2" maxlength="4000" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="ecomTemplateDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="ecomTemplateSaving" @click="saveEcomTemplate">保存模板</el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="ecomPackageDialogVisible"
      :title="ecomPackageReadonly ? '查看套图方案' : ecomPackageEditing ? '编辑套图方案' : '新增套图方案'"
      width="min(860px, 94vw)"
    >
      <el-form label-position="top" class="ecom-admin-dialog-form">
        <div class="ecom-admin-dialog-grid">
          <el-form-item label="方案 ID">
            <el-input v-model="ecomPackageForm.key" :disabled="Boolean(ecomPackageEditing)" maxlength="64" placeholder="小写字母、数字、连字符" />
          </el-form-item>
          <el-form-item label="方案名称">
            <el-input v-model="ecomPackageForm.name" :disabled="ecomPackageReadonly" maxlength="120" />
          </el-form-item>
        </div>
        <el-form-item label="方案说明">
          <el-input v-model="ecomPackageForm.description" :disabled="ecomPackageReadonly" maxlength="500" />
        </el-form-item>
        <section class="ecom-admin-dialog-section">
          <div class="ecom-admin-dialog-section-head">
            <strong>方案槽位</strong>
            <el-button v-if="!ecomPackageReadonly" size="small" :icon="Plus" @click="addEcomPackageSlot">添加槽位</el-button>
          </div>
          <div class="ecom-package-slot-editor">
            <div v-for="(slot, index) in ecomPackageForm.slots" :key="`${slot.slot_key}-${index}`" class="ecom-package-slot-row">
              <el-select
                v-model="slot.template_id"
                :disabled="ecomPackageReadonly"
                filterable
                placeholder="选择模板"
                @change="applyEcomPackageTemplate(slot)"
              >
                <el-option v-for="template in ecomPackageTemplateOptions" :key="template.id" :label="template.name" :value="template.id" />
              </el-select>
              <el-input v-model="slot.title" :disabled="ecomPackageReadonly" placeholder="槽位名称" />
              <div class="ecom-package-slot-meta">
                <el-select v-model="slot.section" :disabled="ecomPackageReadonly">
                  <el-option v-for="item in ECOM_SECTION_OPTIONS" :key="item.value" :label="item.label" :value="item.value" />
                </el-select>
                <el-select v-model="slot.variant" :disabled="ecomPackageReadonly" clearable placeholder="默认风格">
                  <el-option label="默认风格" value="" />
                  <el-option
                    v-for="(variant, variantKey) in ecomSettings.templates.find((item) => item.id === slot.template_id)?.variants || {}"
                    :key="variantKey"
                    :label="variant.description || String(variantKey)"
                    :value="String(variantKey)"
                  />
                </el-select>
                <el-select v-model="slot.size" :disabled="ecomPackageReadonly">
                  <el-option v-for="size in ECOM_SIZE_OPTIONS" :key="size" :label="sizeLabel(size)" :value="size" />
                </el-select>
                <el-button v-if="!ecomPackageReadonly" circle type="danger" plain :icon="Delete" aria-label="删除槽位" @click="removeEcomPackageSlot(index)" />
              </div>
            </div>
            <el-empty v-if="!ecomPackageForm.slots.length" :image-size="56" description="暂无槽位" />
          </div>
        </section>
      </el-form>
      <template #footer>
        <el-button @click="ecomPackageDialogVisible = false">{{ ecomPackageReadonly ? '关闭' : '取消' }}</el-button>
        <el-button v-if="!ecomPackageReadonly" type="primary" :loading="ecomPackageSaving" @click="saveEcomPackageDraft">保存方案</el-button>
      </template>
    </el-dialog>
    <el-dialog v-model="platformZoneDialogVisible" :title="`${platformZoneTarget}固定像素预留`" width="900px" destroy-on-close>
      <div class="platform-zone-dialog">
        <div class="platform-zone-canvas">
          <span>参考画布</span>
          <el-input-number v-model="platformZoneDraft.reserved_canvas[0]" :min="100" :max="4096" :step="100" controls-position="right" />
          <span>×</span>
          <el-input-number v-model="platformZoneDraft.reserved_canvas[1]" :min="100" :max="4096" :step="100" controls-position="right" />
          <el-button type="primary" plain :icon="Plus" @click="addPlatformZone">添加区域</el-button>
        </div>
        <div v-if="platformZoneDraft.reserved_zones.length" class="platform-zone-list">
          <div v-for="(zone, index) in platformZoneDraft.reserved_zones" :key="zone.id" class="platform-zone-row">
            <el-input v-model="zone.name" placeholder="名称" maxlength="40" />
            <el-select v-model="zone.section">
              <el-option label="全部" value="all" />
              <el-option v-for="item in ECOM_GROUP_OPTIONS" :key="item.value" :label="item.label" :value="item.value" />
            </el-select>
            <el-select v-model="zone.position" @change="applyPlatformZonePosition(zone)">
              <el-option v-for="item in ECOM_RESERVED_POSITIONS" :key="item.value" :label="item.label" :value="item.value" />
            </el-select>
            <el-select v-model="zone.kind">
              <el-option label="界面 / 留白" value="ui" />
              <el-option label="品牌 Logo" value="logo" />
            </el-select>
            <el-input-number v-model="zone.x" :min="0" :max="4095" controls-position="right" />
            <el-input-number v-model="zone.y" :min="0" :max="4095" controls-position="right" />
            <el-input-number v-model="zone.width" :min="8" :max="4096" controls-position="right" />
            <el-input-number v-model="zone.height" :min="8" :max="4096" controls-position="right" />
            <el-button circle plain type="danger" :icon="Delete" @click="removePlatformZone(index)" />
          </div>
        </div>
        <el-button v-else type="primary" plain :icon="Plus" @click="addPlatformZone">添加固定预留区</el-button>
      </div>
      <template #footer>
        <el-button @click="platformZoneDialogVisible = false">取消</el-button>
        <el-button type="primary" @click="applyPlatformZones">应用</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.admin-image-page { display: flex; flex-direction: column; gap: 16px; }.admin-image-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 20px; }.admin-image-eyebrow { display: flex; gap: 6px; align-items: center; color: var(--primary); font-size: 12px; font-weight: 600; }.admin-image-head h1 { margin: 6px 0 4px; font-size: 24px; }.admin-image-head p { margin: 0; color: var(--text-muted); font-size: 13px; }.admin-image-head-actions { display: flex; gap: 10px; }.admin-image-tabs { margin-bottom: -4px; }.image-stat-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; }.image-stat-card, .admin-image-card { padding: 18px; background: #fff; border: 1px solid var(--border); border-radius: 10px; box-shadow: 0 1px 3px rgba(16,24,40,.04); }.image-stat-card { display: grid; gap: 8px; }.image-stat-card span { color: var(--text-muted); font-size: 12px; }.image-stat-card strong { font-size: 26px; }.image-stat-card.is-blue strong { color: var(--primary); }.image-stat-card.is-green strong { color: var(--success); }.image-stat-card.is-red strong { color: var(--danger); }.admin-image-overview-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }.admin-image-card-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; margin-bottom: 16px; }.admin-image-card-head h2 { margin: 0; font-size: 16px; }.admin-image-card-head p { margin: 5px 0 0; color: var(--text-muted); font-size: 12px; line-height: 1.5; }.channel-list { display: grid; gap: 10px; }.channel-row { display: flex; align-items: center; gap: 10px; padding: 11px 0; border-bottom: 1px solid var(--border); }.channel-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--success); }.channel-dot.off { background: var(--text-placeholder); }.channel-dot.warn { background: #f79009; }.channel-main { min-width: 0; flex: 1; display: grid; gap: 3px; }.channel-main strong { font-size: 13px; }.channel-main span, .channel-priority { color: var(--text-muted); font-size: 11px; }.image-ops-list { display: grid; gap: 16px; margin: 22px 0 0; padding: 0; list-style: none; }.image-ops-list li { display: flex; gap: 10px; color: var(--text-regular); font-size: 13px; line-height: 1.55; }.image-ops-list .el-icon { color: var(--primary); }.admin-image-filter { display: flex; gap: 10px; margin-bottom: 16px; }.admin-image-filter .el-input { width: min(360px, 100%); }.admin-image-filter .el-select { width: 130px; }.attempt-total { margin: 12px 0 0; color: var(--text-muted); font-size: 12px; }
.admin-image-head { justify-content: flex-end; }
.channel-management { padding: 0; overflow: hidden; }
.channel-management .admin-image-card-head { margin: 0; padding: 18px 20px; }
.channel-toolbar { display: grid; grid-template-columns: minmax(220px, 1fr) 150px 150px; gap: 8px; padding: 12px 16px; background: var(--surface-subtle); border-top: 1px solid var(--border); border-bottom: 1px solid var(--border); }
.channel-name-cell, .channel-model-cell { display: grid; min-width: 0; gap: 4px; }
.channel-model-line { display: flex; align-items: center; min-width: 0; gap: 6px; }
.channel-model-line code { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
.channel-name-line { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.channel-name-line strong { font-size: 13px; }
.channel-name-cell code, .channel-model-cell code { overflow: hidden; color: var(--text-muted); font-size: 11px; text-overflow: ellipsis; white-space: nowrap; }
.channel-model-cell span { color: var(--text-muted); font-size: 10px; }
.channel-drawer-shell { display: flex; height: 100%; min-height: 0; flex-direction: column; }
:deep(.admin-channel-drawer .el-drawer__body) { padding: 0; }
.channel-drawer-header { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; padding: 22px 24px 18px; border-bottom: 1px solid var(--border); }
.channel-drawer-title h2 { margin: 8px 0 4px; color: var(--text-strong); font-size: 20px; font-weight: 650; }
.channel-drawer-title code { color: var(--text-muted); font-size: 11px; overflow-wrap: anywhere; }
.image-eyebrow { display: flex; align-items: center; gap: 6px; color: var(--primary); font-size: 11px; font-weight: 600; }
.channel-drawer-tabs { display: flex; min-height: 0; flex: 1; flex-direction: column; padding: 0 24px; }
:deep(.channel-drawer-tabs .el-tabs__content) { min-height: 0; flex: 1; overflow: auto; }
:deep(.channel-drawer-tabs .el-tab-pane) { padding: 20px 0; }
.channel-drawer-footer { display: flex; justify-content: flex-end; gap: 8px; padding: 14px 24px; border-top: 1px solid var(--border); background: #fff; }
.channel-overview { display: grid; gap: 14px; }
.channel-overview-summary { display: grid; gap: 12px; padding: 16px; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 10px; }
.channel-overview-summary > code { color: var(--text-muted); font-size: 11px; overflow-wrap: anywhere; }
.channel-info-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.channel-info-grid article { display: grid; min-width: 0; gap: 5px; padding: 12px; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 8px; }
.channel-info-grid article span { color: var(--text-muted); font-size: 10px; }
.channel-info-grid article strong, .channel-info-grid article code { overflow-wrap: anywhere; color: var(--text-strong); font-size: 12px; }
.channel-config-form { max-width: 680px; margin: 0 auto; }
.channel-form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 14px; }
.wide-field { grid-column: 1 / -1; }
.channel-config-note, .channel-notice { padding: 10px 12px; color: var(--text-muted); background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 8px; font-size: 11px; line-height: 1.6; }
.channel-notice.is-error { color: var(--danger); border-color: color-mix(in srgb, var(--danger) 35%, var(--border)); }
.channel-workspace-tabs { margin-top: -6px; }
.image-stat-card.is-amber { background: linear-gradient(135deg, #fff9ed, #fff); border-color: #f3d39a; }
.image-stat-card.is-amber span { color: #95600e; }
.job-queue-card { padding: 0; overflow: hidden; }
.attempts-card { padding: 0; overflow: hidden; }
.attempts-card .admin-image-filter { margin: 0; padding: 14px 16px; border-bottom: 1px solid var(--border); }
.attempt-thumbnail { width: 48px; height: 48px; overflow: hidden; padding: 0; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 6px; cursor: zoom-in; }
.attempt-thumbnail img { display: block; width: 100%; height: 100%; object-fit: cover; }
.job-queue-card .admin-image-filter { margin: 0; padding: 14px 16px; border-bottom: 1px solid var(--border); }
.job-status-counts { display: flex; gap: 6px; overflow-x: auto; padding: 12px 16px; border-bottom: 1px solid var(--border); }
.job-status-counts button { display: flex; flex: 0 0 auto; align-items: center; gap: 7px; padding: 7px 10px; color: var(--text-muted); background: #fff; border: 1px solid var(--border); border-radius: 8px; cursor: pointer; font: inherit; font-size: 11px; }
.job-status-counts button.active { color: var(--primary); background: color-mix(in srgb, var(--primary) 7%, white); border-color: color-mix(in srgb, var(--primary) 42%, var(--border)); }
.job-status-counts strong { color: var(--text-strong); font-size: 12px; }
.admin-job-primary { display: grid; min-width: 0; gap: 4px; }
.admin-job-primary strong { overflow: hidden; color: var(--text-strong); font-size: 12px; font-weight: 550; text-overflow: ellipsis; white-space: nowrap; }
.admin-job-primary code, .admin-job-primary span { overflow: hidden; color: var(--text-muted); font-size: 10px; text-overflow: ellipsis; white-space: nowrap; }
.admin-job-error { color: var(--danger) !important; }
.job-pagination { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 12px 16px; color: var(--text-muted); font-size: 11px; }
.admin-job-detail { display: flex; height: 100%; min-height: 0; flex-direction: column; }
.admin-job-detail > header { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; padding: 22px 24px 18px; border-bottom: 1px solid var(--border); }
.admin-job-detail > header h2 { margin: 7px 0 4px; color: var(--text-strong); font-size: 19px; }
.admin-job-detail > header code { color: var(--text-muted); font-size: 11px; }
.admin-job-detail-content { min-height: 0; flex: 1; overflow: auto; padding: 20px 24px; }
.admin-job-detail-section { display: grid; gap: 10px; margin-bottom: 20px; }
.review-resolution-panel { padding: 14px; background: #fffaf0; border: 1px solid #f3d69a; border-radius: 10px; }
.review-resolution-panel > div:first-child p { margin: 4px 0 0; color: #775a24; font-size: 11px; line-height: 1.5; }
.review-resolution-panel label { display: grid; gap: 6px; color: var(--text-regular); font-size: 11px; font-weight: 550; }
.review-resolution-actions { display: flex; flex-wrap: wrap; gap: 8px; }
.admin-job-detail-section h3 { margin: 0; color: var(--text-strong); font-size: 13px; }
.admin-job-detail-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; margin: 0; }
.admin-job-detail-grid div { display: grid; gap: 5px; min-width: 0; padding: 10px; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 8px; }
.admin-job-detail-grid dt { color: var(--text-muted); font-size: 10px; }
.admin-job-detail-grid dd { overflow-wrap: anywhere; margin: 0; color: var(--text-strong); font-size: 11px; }
.admin-job-prompt, .admin-job-prompt-muted, .admin-job-error-text { margin: 0; color: var(--text-regular); font-size: 12px; line-height: 1.6; overflow-wrap: anywhere; }
.admin-job-prompt-muted, .admin-job-error-text { color: var(--text-muted); }
.admin-job-detail-section pre { max-height: 260px; overflow: auto; margin: 0; padding: 12px; color: var(--text-regular); background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 8px; font-size: 10px; }
.admin-job-assets { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
.admin-job-assets button { overflow: hidden; padding: 0; background: #fff; border: 1px solid var(--border); border-radius: 8px; cursor: pointer; }
.admin-job-assets img { display: block; width: 100%; aspect-ratio: 1; object-fit: cover; }
.admin-job-assets span { display: block; padding: 6px; color: var(--text-muted); font-size: 10px; }
.admin-job-attempt { display: grid; gap: 4px; padding: 10px; border: 1px solid var(--border); border-radius: 8px; }
.admin-job-attempt strong { color: var(--text-strong); font-size: 11px; }
.admin-job-attempt span, .admin-job-attempt p { margin: 0; color: var(--text-muted); font-size: 10px; overflow-wrap: anywhere; }
.admin-job-detail > footer { display: flex; justify-content: flex-end; gap: 8px; padding: 14px 24px; border-top: 1px solid var(--border); }
.media-library-card { padding: 0; overflow: hidden; }
.media-library-card .admin-image-card-head { margin: 0; padding: 18px 20px; }
.admin-media-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 12px; padding: 16px; }
.media-search-row { display: flex; gap: 8px; padding: 12px 16px 0; }
.media-search-row .el-input { max-width: 420px; }
.admin-media-item { position: relative; min-width: 0; overflow: hidden; aspect-ratio: 1; background: #fff; border: 1px solid var(--border); border-radius: 10px; }
.admin-media-item.selected { border-color: var(--primary); box-shadow: 0 0 0 2px color-mix(in srgb, var(--primary) 22%, transparent); }
.admin-media-preview-button { display: block; width: 100%; height: 100%; padding: 0; background: var(--surface-subtle); border: 0; cursor: zoom-in; }
.admin-media-preview-button > img { display: block; width: 100%; height: 100%; object-fit: cover; transition: transform .2s; }
.admin-media-preview-button:hover > img { transform: scale(1.04); }
.admin-media-meta { position: absolute; right: 0; bottom: 0; left: 0; display: grid; gap: 2px; padding: 16px 8px 7px; color: #fff; background: linear-gradient(transparent, rgba(0,0,0,.7)); text-align: left; }
.admin-media-meta strong { font-size: 10px; font-weight: 500; }
.admin-media-meta small { font-size: 9px; opacity: .85; }
.admin-media-select { position: absolute; top: 7px; right: 7px; display: grid; width: 24px; height: 24px; place-items: center; color: var(--text-muted); background: rgba(255,255,255,.92); border: 1px solid rgba(16,24,40,.18); border-radius: 6px; cursor: pointer; }
.admin-media-item.selected .admin-media-select { color: #fff; background: var(--primary); border-color: var(--primary); }
.admin-media-missing { display: grid; height: 100%; place-content: center; justify-items: center; gap: 8px; color: var(--danger); font-size: 11px; }
.admin-media-grid :deep(.el-empty) { grid-column: 1 / -1; }
.admin-media-preview img { display: block; max-width: 100%; max-height: 58vh; margin: 0 auto; object-fit: contain; }
.admin-media-preview dl { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; margin: 16px 0 0; }
.admin-media-preview dl div { min-width: 0; padding: 8px; background: var(--surface-subtle); border-radius: 6px; }
.admin-media-preview dt { color: var(--text-muted); font-size: 10px; }
.admin-media-preview dd { overflow-wrap: anywhere; margin: 4px 0 0; color: var(--text-strong); font-size: 10px; }
.admin-media-preview :deep(.el-dialog__body) { padding: 12px 20px 20px; }
.billing-workspace { display: grid; gap: 16px; padding: 0 0 18px; overflow: hidden; }
.billing-workspace > .admin-image-card-head { margin: 0; padding: 18px 20px 0; }
.billing-workspace > .admin-image-card-head .el-date-editor { width: 170px; }
.billing-summary-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 10px; padding: 0 18px; }
.billing-summary-grid article { display: grid; gap: 6px; padding: 14px; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 9px; }
.billing-summary-grid article span, .billing-summary-grid article small { color: var(--text-muted); font-size: 10px; }
.billing-summary-grid article strong { color: var(--text-strong); font-size: 16px; }
.billing-summary-grid article small.is-over { color: var(--danger); }
.billing-summary-grid article small.is-under { color: var(--success, #16803c); }
.billing-summary-grid :deep(.el-empty) { grid-column: 1 / -1; }
.billing-inner-panel { margin: 0 18px; border: 1px solid var(--border); border-radius: 9px; overflow: hidden; }
.billing-inner-head { padding: 12px 14px; border-bottom: 1px solid var(--border); background: var(--surface-subtle); }
.billing-inner-head h3 { margin: 0; color: var(--text-strong); font-size: 13px; }
.billing-inner-head p { margin: 4px 0 0; color: var(--text-muted); font-size: 10px; }
.billing-entry-form { display: grid; grid-template-columns: minmax(160px, 1fr) 160px 100px minmax(180px, 1.4fr) auto; align-items: end; gap: 12px; padding: 14px; }
.billing-entry-form :deep(.el-form-item) { margin: 0; }
.billing-entry-form :deep(.el-input-number) { width: 100%; }
.billing-entry-form > .el-button { margin-bottom: 0; }
.storage-config-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 14px; }
.storage-config-card { display: grid; align-content: start; gap: 14px; }
.storage-governance-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 14px; margin-top: 14px; }
.storage-governance-card { display: grid; align-content: start; gap: 12px; }
.storage-governance-copy { margin: 0; color: var(--text-muted); font-size: 12px; line-height: 1.55; }
.storage-governance-error { margin: 0; color: var(--danger); font-size: 12px; overflow-wrap: anywhere; }
.storage-governance-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 9px; }
.storage-lifecycle-controls { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.storage-lifecycle-controls .el-input-number { width: 112px; }
.storage-config-heading { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.storage-config-heading h2 { margin: 5px 0 0; color: var(--text-strong); font-size: 15px; }
.storage-config-list { display: grid; gap: 0; margin: 0; }
.storage-config-list > div { display: grid; grid-template-columns: 100px minmax(0, 1fr); gap: 10px; padding: 9px 0; border-top: 1px solid var(--border); }
.storage-config-list dt { color: var(--text-muted); font-size: 10px; }
.storage-config-list dd { min-width: 0; margin: 0; color: var(--text-regular); font-size: 10px; overflow-wrap: anywhere; }
.storage-config-list code { color: var(--text-strong); }
.backup-scan-panel { padding: 0 0 16px; overflow: hidden; }
.backup-scan-panel .admin-image-card-head { margin: 0; padding: 18px 20px; }
.backup-stat-grid { grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); padding: 0 16px 14px; }
.backup-stat-grid .image-stat-card { min-height: 78px; }
.backup-scan-panel > .channel-notice { margin: 0 16px 12px; }
.backup-scan-panel > .el-table { margin-top: 8px; }
.backup-row-thumb { display: block; width: 52px; height: 52px; object-fit: cover; border-radius: 6px; }
.backup-orphans { display: grid; gap: 7px; margin: 14px 16px 0; padding: 12px; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 8px; }
.backup-orphans h3 { display: flex; justify-content: space-between; margin: 0; color: var(--text-strong); font-size: 12px; }
.backup-orphans code { overflow: hidden; color: var(--text-muted); font-size: 10px; text-overflow: ellipsis; white-space: nowrap; }
.points-admin-grid { grid-template-columns: minmax(0, 1.2fr) minmax(280px, .8fr); align-items: start; }
.points-rule-card, .points-grant-card { display: grid; align-content: start; }
.points-rule-form, .points-grant-form { padding: 0 18px 18px; }
.points-multiplier-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 12px; }
.points-total-balance { color: var(--primary); font-size: 18px; }
.points-ledger-card { padding: 0; overflow: hidden; }
.points-ledger-card .admin-image-card-head { margin: 0; padding: 16px 20px; }
.basic-settings-grid { grid-template-columns: minmax(0, 1.35fr) minmax(280px, .65fr); align-items: start; }
.ecom-admin-config { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); align-items: start; gap: 16px; }
.ecom-assistant-config { grid-column: 1 / -1; }
.ecom-assistant-config .admin-image-card-head, .ecom-template-config .admin-image-card-head, .ecom-package-config .admin-image-card-head { margin-bottom: 12px; }
.ecom-admin-head-actions { display: flex; align-items: center; gap: 8px; }
.ecom-platform-config { grid-column: 1 / -1; }
.ecom-platform-config .admin-image-card-head { margin-bottom: 12px; }
.ecom-statistics-card { grid-column: 1 / -1; }
.ecom-statistics-card .admin-image-card-head { margin-bottom: 12px; }
.ecom-statistics-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; margin-top: 12px; }
.ecom-issue-distribution { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 12px; }
.ecom-issue-distribution span { padding: 4px 8px; color: var(--text-muted); background: var(--surface-subtle); border-radius: 6px; font-size: 10px; }
.ecom-candidate-statistics { grid-column: 1 / -1; }
.ecom-platform-rule-grid { display: grid; gap: 6px; }
.ecom-platform-rule-head, .ecom-platform-rule-row { display: grid; grid-template-columns: minmax(90px, 1fr) minmax(120px, 1.2fr) minmax(120px, 1.2fr) minmax(104px, .8fr) minmax(104px, .8fr) 64px; align-items: center; gap: 10px; }
.ecom-platform-rule-head { padding: 0 10px; color: var(--text-muted); font-size: 10px; }
.ecom-platform-rule-row { padding: 7px 10px; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 7px; }
.ecom-platform-rule-row strong { color: var(--text-strong); font-size: 12px; }
.ecom-platform-rule-row :deep(.el-select), .ecom-platform-rule-row :deep(.el-input-number) { width: 100%; }
.platform-zone-dialog { display: grid; gap: 12px; }
.platform-zone-canvas { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.platform-zone-canvas > span { color: var(--text-muted); font-size: 12px; }
.platform-zone-canvas :deep(.el-input-number) { width: 130px; }
.platform-zone-list { display: grid; gap: 8px; max-height: 420px; overflow: auto; }
.platform-zone-row { display: grid; grid-template-columns: minmax(100px, 1fr) 84px 100px 92px repeat(4, 88px) 34px; align-items: center; gap: 5px; padding: 8px; border: 1px solid var(--border); border-radius: 8px; }
.platform-zone-row :deep(.el-input-number), .platform-zone-row :deep(.el-select) { width: 100%; }
.ecom-template-admin-grid, .ecom-package-admin-list { max-height: 500px; display: grid; grid-template-columns: 1fr; align-content: start; gap: 6px; overflow-y: auto; padding-right: 3px; }
.ecom-package-admin-list { max-height: 270px; }
.ecom-template-admin-row, .ecom-package-admin-row { min-width: 0; display: grid; grid-template-columns: auto minmax(0, 1fr) auto; align-items: center; gap: 8px; padding: 8px 10px; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 7px; }
.ecom-admin-row-main { min-width: 0; }
.ecom-admin-row-main strong, .ecom-admin-row-main small { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ecom-admin-row-main strong { color: var(--text-strong); font-size: 11px; }
.ecom-admin-row-main small { margin-top: 2px; color: var(--text-muted); font-size: 9px; }
.ecom-admin-row-actions { display: flex; align-items: center; gap: 4px; }
.ecom-admin-row-actions .el-button { height: 24px; margin-left: 0; padding: 0 3px; font-size: 11px; }
.ecom-admin-dialog-form { display: grid; gap: 10px; }
.ecom-admin-dialog-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 14px; }
.ecom-admin-dialog-section { display: grid; gap: 8px; margin-bottom: 14px; padding: 12px; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 9px; }
.ecom-admin-dialog-section-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.ecom-admin-dialog-section-head strong { color: var(--text-strong); font-size: 12px; }
.ecom-prompt-field-list, .ecom-package-slot-editor { display: grid; gap: 8px; max-height: 42vh; overflow-y: auto; }
.ecom-prompt-field-row { display: grid; grid-template-columns: 150px minmax(0, 1fr) 32px; align-items: start; gap: 8px; }
.ecom-package-slot-row { display: grid; grid-template-columns: minmax(160px, 1fr) minmax(160px, 1fr); gap: 7px; padding: 9px; background: #fff; border: 1px solid var(--border); border-radius: 8px; }
.ecom-package-slot-meta { grid-column: 1 / -1; display: grid; grid-template-columns: 100px minmax(120px, 1fr) 110px 32px; gap: 6px; }
.ecom-json-input :deep(textarea) { font: 11px/1.5 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
.image-basic-form { display: grid; gap: 2px; }
.image-basic-form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 14px; }
.image-basic-form-grid .wide-field { grid-column: 1 / -1; }
.image-retention-panel { margin: 2px 0 16px; padding: 14px; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 10px; }
.image-retention-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; }
.image-retention-head strong { display: block; color: var(--text-strong); font-size: 13px; }
.image-retention-head p { margin: 4px 0 0; color: var(--text-muted); font-size: 11px; line-height: 1.55; }
.image-retention-panel :deep(.el-form-item) { margin: 14px 0 0; }
.image-retention-control { display: flex; align-items: center; gap: 8px; color: var(--text-muted); font-size: 12px; }
.image-retention-control .el-input-number { width: 132px; }
.image-retention-note { margin: 12px 0 0; padding-top: 12px; color: var(--text-muted); border-top: 1px solid var(--border); font-size: 11px; line-height: 1.6; }
.image-basic-form :deep(.el-form-item) { margin-bottom: 16px; }
.image-basic-form-actions { display: flex; justify-content: flex-end; padding-top: 4px; }
.basic-preview-list { display: grid; gap: 0; margin: 0; }
.basic-preview-list > div { display: grid; grid-template-columns: 92px minmax(0, 1fr); gap: 12px; padding: 11px 0; border-bottom: 1px solid var(--border); }
.basic-preview-list > div:last-child { border-bottom: 0; }
.basic-preview-list dt { color: var(--text-muted); font-size: 12px; }
.basic-preview-list dd { margin: 0; color: var(--text-strong); font-size: 13px; overflow-wrap: anywhere; }
.image-basic-tip { margin: 14px 0 0; padding: 10px 12px; color: var(--text-muted); background: var(--surface-subtle); border-radius: 8px; font-size: 12px; line-height: 1.6; }
@media (max-width: 900px) { .points-admin-grid { grid-template-columns: 1fr; } }
@media (max-width: 760px) { .billing-entry-form { grid-template-columns: 1fr 1fr; }.billing-entry-form > .el-button { grid-column: 1 / -1; }.billing-workspace > .admin-image-card-head { align-items: flex-start; flex-direction: column; }.billing-workspace > .admin-image-card-head > .media-library-actions { width: 100%; justify-content: flex-start; } }
.protocol-center-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.protocol-card { display: flex; min-width: 0; flex-direction: column; gap: 12px; }
.protocol-card header { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.protocol-card h2, .model-route-heading h3 { margin: 4px 0 0; color: var(--text-strong); font-size: 15px; }
.protocol-card-kicker { color: var(--primary); font-size: 10px; font-weight: 650; letter-spacing: .04em; }
.protocol-card > p { margin: 0; color: var(--text-regular); font-size: 12px; line-height: 1.55; }
.protocol-card dl { display: grid; gap: 8px; margin: 0; }
.protocol-card dl > div { display: grid; grid-template-columns: 110px minmax(0, 1fr); gap: 10px; padding-top: 8px; border-top: 1px solid var(--border); }
.protocol-card dt { color: var(--text-muted); font-size: 11px; }
.protocol-card dd { min-width: 0; margin: 0; color: var(--text-regular); font-size: 11px; line-height: 1.5; overflow-wrap: anywhere; }
.protocol-card dd code, .logical-models-card code { color: var(--text-strong); font-size: 11px; }
.protocol-card .el-button { align-self: flex-start; margin-top: auto; }
.logical-models-card { padding: 0; overflow: hidden; }
.logical-models-card .admin-image-card-head { margin: 0; padding: 18px 20px; }
.logical-channel-list { display: flex; flex-wrap: wrap; gap: 5px; }
.logical-capability-summary, .logical-editor-help { color: var(--text-muted); font-size: 10px; line-height: 1.5; }
.logical-drawer-shell { display: flex; height: 100%; min-height: 0; flex-direction: column; }
.logical-drawer-content { min-height: 0; flex: 1; overflow: auto; padding: 20px 24px; }
.logical-config-form { display: grid; gap: 18px; }
.logical-config-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 14px; }
.logical-binding-editor { display: grid; gap: 10px; padding: 14px; border: 1px solid var(--border); border-radius: 9px; background: color-mix(in srgb, var(--surface-subtle) 55%, #fff); }
.logical-binding-editor h3 { margin: 0; color: var(--text-strong); font-size: 13px; }
.logical-binding-editor p { margin: 4px 0 0; color: var(--text-muted); font-size: 10px; }
.logical-binding-row { display: grid; grid-template-columns: minmax(0, 1fr) 100px 100px 50px; align-items: center; gap: 8px; padding-top: 10px; border-top: 1px solid var(--border); }
.logical-binding-row > div { display: grid; min-width: 0; gap: 4px; }
.logical-binding-row strong { overflow: hidden; color: var(--text-strong); font-size: 11px; text-overflow: ellipsis; white-space: nowrap; }
.logical-binding-row code { color: var(--text-muted); font-size: 10px; }
.logical-editor-help { margin: 4px 0 0; }
.channel-advanced-settings { margin-top: 14px; padding: 0 14px; border: 1px solid var(--border); border-radius: 9px; background: color-mix(in srgb, var(--surface-subtle) 55%, #fff); }
.channel-advanced-settings > summary { padding: 13px 0; color: var(--text-strong); font-size: 12px; font-weight: 600; cursor: pointer; }
.channel-advanced-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 14px; padding-top: 12px; border-top: 1px solid var(--border); }
.model-route-editor { display: grid; gap: 12px; margin: 4px 0 14px; padding: 14px; border: 1px solid var(--border); border-radius: 9px; background: #fff; }
.model-route-heading { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.model-route-heading h3 { margin: 0; font-size: 13px; }
.model-route-heading p, .template-help { margin: 4px 0 0; color: var(--text-muted); font-size: 11px; line-height: 1.5; }
.channel-route-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 12px; }
.template-help { margin-top: -8px; }
.route-editor-actions { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.route-editor-actions > div { display: flex; align-items: center; gap: 4px; }
.model-list-label { display: flex; width: 100%; align-items: center; justify-content: space-between; gap: 8px; }
.model-catalog-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; margin-bottom: 14px; padding: 14px; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 9px; }
.model-catalog-head h3 { margin: 0; color: var(--text-strong); font-size: 13px; }
.model-catalog-head p { margin: 4px 0 0; color: var(--text-muted); font-size: 11px; }
.model-catalog-list { border: 1px solid var(--border); border-radius: 9px; overflow: hidden; }
.model-catalog-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 12px 14px; border-bottom: 1px solid var(--border); }
.model-catalog-row:last-child { border-bottom: 0; }
.model-catalog-row > div { display: grid; min-width: 0; gap: 4px; }
.model-catalog-actions { display: flex !important; align-items: center; flex-shrink: 0; gap: 8px; }
.model-catalog-row code { overflow-wrap: anywhere; color: var(--text-strong); font-size: 11px; }
.model-catalog-row span, .model-index { color: var(--text-muted); font-size: 10px; }
@media (max-width: 850px) { .image-stat-grid { grid-template-columns: repeat(2, 1fr); }.admin-image-overview-grid { grid-template-columns: 1fr; }.admin-image-head { flex-direction: column; }.admin-image-head-actions { align-self: stretch; }.admin-image-filter { flex-wrap: wrap; }.admin-image-filter .el-input { width: 100%; } }
@media (max-width: 900px) { .basic-settings-grid, .ecom-admin-config, .ecom-admin-dialog-grid { grid-template-columns: 1fr; }.ecom-platform-rule-head { display: none; }.ecom-platform-rule-row { grid-template-columns: repeat(2, minmax(0, 1fr)); }.ecom-platform-rule-row strong { grid-column: 1 / -1; } }
@media (max-width: 620px) { .channel-toolbar { grid-template-columns: 1fr; }.channel-form-grid, .channel-info-grid, .logical-config-grid, .image-basic-form-grid, .ecom-template-admin-grid, .ecom-package-slot-row { grid-template-columns: 1fr; }.ecom-package-slot-meta { grid-template-columns: 1fr 1fr; }.ecom-prompt-field-row { grid-template-columns: 1fr; }.wide-field, .image-basic-form-grid .wide-field { grid-column: auto; }.channel-drawer-header, .channel-drawer-tabs, .logical-drawer-content { padding-right: 16px; padding-left: 16px; }.channel-drawer-footer { padding-right: 16px; padding-left: 16px; }.logical-binding-row { grid-template-columns: minmax(0, 1fr) 80px 80px 40px; gap: 5px; } }
@media (max-width: 720px) { .protocol-center-grid, .channel-advanced-grid, .channel-route-grid { grid-template-columns: 1fr; }.route-editor-actions { align-items: flex-start; flex-direction: column; }.route-editor-actions > div { width: 100%; justify-content: flex-end; } }

.admin-image-card,
.image-stat-card {
  border-color: var(--tb-color-border, #e4e7ec);
  border-radius: var(--tb-radius-lg, 12px);
  box-shadow: var(--tb-shadow-xs, 0 1px 2px rgba(16, 24, 40, .05));
  transition: border-color var(--tb-motion-fast, 120ms) ease, box-shadow var(--tb-motion-base, 180ms) ease;
}

.admin-image-card:hover,
.image-stat-card:hover {
  border-color: rgba(37, 99, 235, .18);
  box-shadow: var(--tb-shadow-sm, 0 1px 3px rgba(16, 24, 40, .06));
}

.admin-image-card-head h2,
.image-stat-card strong {
  color: var(--tb-color-text-strong, #101828);
}

.admin-image-card-head p,
.image-stat-card span {
  color: var(--tb-color-text-muted, #667085);
}

.channel-row {
  border-bottom-color: var(--tb-color-border-subtle, #edf0f4);
}

.admin-image-page .el-scrollbar__bar {
  opacity: .8;
}
</style>
