import axios, { type InternalAxiosRequestConfig } from 'axios'
import { activeCompanyId } from './companyState'
import type { ActivityIdProfitRule, ActivitySkuPreview, ActivitySkuPreviewItem, ActivitySkuRules, ActivityTaskItem, AdminStoreSession, AppSettings, AuditLogPage, BulkActivityResult, CleanupResult, FeishuColumnOrderInfo, FeishuColumnWidthsPayload, FeishuSettingsInfo, FeishuSettingsPayload, FeishuTableRecordsResponse, FeishuTableSource, HalfHeadcostItem, InventoryDiffItem, InventoryPreview, InventoryStatus, MonitoringSnapshot, ProductCategoryChildren, ProductCategoryPathInfo, ProductConstants, ProductRegions, ProductSizeSpecConfig, ProductSizeTemplate, ProductCategorySuggest, ProductBatchState, ProductCreateForm, ProductCreateResult, ProductDescribeResult, ProductMaterialImage, ProductPreviewResult, PermissionCatalog, ProductStoreEnv, ProductTemplateInfo, RegionProfile, RegionSummary, SkuResult, AdminUserStoreAccounts, AdminUserStoreBinding, StoreAccount, StoreGoodsDetail, StoreGoodsFilters, StoreGoodsLifecycle, StoreGoodsPage, StoreKefuAction, StoreKefuActionPayload, StoreKefuBatchPayload, StoreKefuBatchView, StoreKefuCard, StoreKefuMessage, StoreKefuQueryBatchResult, StoreKefuQueryResult, StoreKefuTool, StoreLoginLog, StoreSession, StoreSite, SystemSettings, SystemSettingsInfo, TableFilterCondition, TaskItem, User, UpdateJobResponse, UpdateStartResponse, UpdateStatusResponse, VersionInfo, WeightHeadcostItem } from './types'

const http = axios.create({
  baseURL: '/api',
  timeout: 15 * 1000,
})

function applyCompanyHeader(config: InternalAxiosRequestConfig): InternalAxiosRequestConfig {
  const companyId = activeCompanyId.value
  if (companyId) {
    config.headers['X-Company-Id'] = String(companyId)
  }
  return config
}

// 管理员切换公司视角时，所有接口都带上目标公司；普通用户带了也会被后端忽略
http.interceptors.request.use(applyCompanyHeader)

// 店铺接口返回 401 = 会话已失效：通知 storeState 立刻回落到登录卡
http.interceptors.response.use(
  (response) => response,
  (error) => {
    const status = error?.response?.status
    const url = String(error?.config?.url || '')
    // 登录/退出接口本身不参与（登录失败的 401 是凭据问题）
    if (status === 401 && url.startsWith('/store/') && !url.startsWith('/store/session')) {
      const detail = error?.response?.data?.detail
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new CustomEvent('store:session-invalid', { detail }))
      }
    }
    return Promise.reject(error)
  },
)

const uploadHttp = axios.create({
  baseURL: '/api',
  timeout: 30 * 60 * 1000,
})

uploadHttp.interceptors.request.use(applyCompanyHeader)

export function errorMessage(error: unknown): string {
  // 业务代码有时直接抛/传字符串，优先原样展示，避免被兜底成「请求失败」
  if (typeof error === 'string') return error
  if (axios.isAxiosError(error)) {
    if (error.code === 'ECONNABORTED' || error.code === 'ETIMEDOUT') return '请求超时，请检查服务器和数据库连接'
    const detail = error.response?.data?.detail
    if (typeof detail === 'string' && detail.trim()) return detail
    if (detail && typeof detail === 'object' && !Array.isArray(detail) && typeof detail.message === 'string' && detail.message.trim()) return detail.message
    // FastAPI 的 422 校验错误是数组，挑出可读的 msg，避免提示变成 [object Object]
    if (Array.isArray(detail)) {
      const messages = detail
        .map((item) => (item && typeof item === 'object' ? String(item.msg || '') : String(item || '')))
        .filter(Boolean)
      if (messages.length) return messages.join('；')
    }
    return error.message
  }
  return error instanceof Error ? error.message : '请求失败'
}

export function isUnauthorizedError(error: unknown): boolean {
  return axios.isAxiosError(error) && error.response?.status === 401
}

export async function getMe() {
  const { data } = await http.get<User>('/auth/me')
  return data
}

export type ImageModelCategory = 'image' | 'text' | 'vision'

export interface ImageChannel {
  id: string
  name: string
  provider: 'fake' | 'openai-compatible'
  protocol: 'openai' | 'sub2api' | 'stable-diffusion' | 'compatible'
  auth_mode: 'bearer' | 'x-api-key' | 'custom' | 'none'
  auth_header: string
  auth_prefix: string
  create_path: string
  edit_path: string
  query_path: string
  model_routes: Array<{
    model: string
    api_format: 'openai' | 'compatible'
    protocol: ImageChannel['protocol'] | null
    create_path: string | null
    edit_path: string | null
    query_path: string | null
    result_field: string
    request_template: string
    supports_reference_image: boolean
    stream_previews: boolean
  }>
  base_url: string
  model: string
  models: string[]
  model_categories: Record<string, {
    category: ImageModelCategory
    source: 'auto' | 'manual'
  }>
  model_category_overrides: Record<string, ImageModelCategory>
  enabled: boolean
  priority: number
  health_status: string
  consecutive_failures: number
  cooldown_until?: string | null
  last_error: string
  last_probe_at: string | null
  last_probe_ok: boolean | null
  last_probe_message: string
  has_api_key: boolean
  masked_api_key: string
  api_key_updated_at: string | null
  cost_per_image_cents: number
  cost_currency: string
}

export interface ImageLogicalModel {
  id: string
  model: string
  nickname: string
  enabled: boolean
  is_default: boolean
  capabilities: {
    supports_reference_image?: boolean
    supports_mask?: boolean
    max_images_per_job?: number
    sizes?: string[]
    qualities?: string[]
    output_formats?: string[]
  }
  fallback_chain: string[]
  base_points: number
  bindings: Array<{
    channel_id: string
    channel_name: string
    upstream_model: string
    priority: number
    weight: number
    enabled: boolean
    channel_enabled: boolean
    health_status: string
  }>
}

export interface ImageJobAsset {
  id: string
  url: string
  thumbnail_url?: string
  filename?: string
  mime: string
  bytes: number
  width: number | null
  height: number | null
  sort_order: number
  actual_params?: Record<string, unknown>
  revised_prompt?: string | null
}

export interface ImageJob {
  id: string
  status: string
  stage: string
  prompt: string
  negative_prompt: string
  params: Record<string, unknown>
  provider: string
  channel_id: string | null
  model: string
  requested_images: number
  progress: number | null
  error_code: string | null
  error_message: string | null
  retry_of_id: string | null
  created_at: string
  updated_at: string
  started_at: string | null
  finished_at: string | null
  assets_cleaned?: boolean
  outputs: Array<{ request_index: number; status: 'pending' | 'succeeded' | 'failed' | 'cancelled'; asset_id: string | null; error_message: string | null; prompt?: string }>
  assets: ImageJobAsset[]
  preview_images?: Array<{
    request_index: number
    url: string
    mime: string
    width: number | null
    height: number | null
    updated_at: string | null
  }>
  batch_jobs?: ImageJob[]
  logical_model_id?: string | null
  owner_id?: number
  username?: string
  worker_id?: string | null
  lease_until?: string | null
  latest_attempt?: Record<string, unknown> | null
  attempts?: Array<Record<string, unknown>>
}

export async function getImageAvailability() {
  const { data } = await http.get('/image/availability')
  return data
}

export interface ImageStudioDefaults {
  default_model_id: string
  default_size: string
  default_count: number
  default_quality: string
  default_output_format: string
  default_negative_prompt: string
  image_retention_enabled: boolean
  image_retention_days: number
}

export interface ImageUsage {
  daily_used: number
  daily_limit: number | null
  active_jobs: number
  active_limit: number
  storage_bytes: number
  storage_limit_bytes: number | null
  points_balance: number
  points_enabled: boolean
}

export async function getImageUsage() {
  const { data } = await http.get<ImageUsage>('/image/usage')
  return data
}

export interface ImagePreset {
  id: string
  system: boolean
  name: string
  prompt: string
  negative_prompt: string
  model: string
  size: string
  quality: string
  output_format: string
  count: number
  created_at: string | null
  updated_at: string | null
}

export interface ImagePresetPayload {
  name: string
  prompt: string
  negative_prompt: string
  model: string
  size: string
  quality: string
  output_format: string
  count: number
}

export interface ImageMaterial {
  id: string
  source_asset_id: string | null
  source_job_id: string | null
  url: string
  mime: string
  bytes: number
  width: number | null
  height: number | null
  filename: string
  last_used_at: string | null
  created_at: string | null
}

export async function getImageMaterials(sort: 'recent' | 'used' = 'recent') {
  const { data } = await http.get<{ items: ImageMaterial[]; total: number; total_bytes: number; limit: number }>('/image-materials', { params: { sort } })
  return data
}

export interface ImageGalleryExportBundle {
  manifest: import('./imageGalleryArchive').ImageGalleryManifest
  files: Array<{ assetId: string; url: string; fileName: string }>
  truncated: boolean
  nextCursor?: { createdAt: string; id: string } | null
}

export async function getImageGalleryExport(params: { jobIds?: string[]; cursor?: { createdAt: string; id: string } | null }) {
  const query = new URLSearchParams()
  for (const id of params.jobIds || []) query.append('job_id', id)
  if (params.cursor) {
    query.set('cursor_created_at', params.cursor.createdAt)
    query.set('cursor_id', params.cursor.id)
  }
  const path = `/image-gallery/export${query.size ? `?${query.toString()}` : ''}`
  const { data } = await http.get<ImageGalleryExportBundle>(path)
  return data
}

export async function importImageGallery(manifest: unknown, files: Array<{ file: string; uploadId: string }>) {
  const { data } = await http.post<{ importedJobs: number; skippedJobs: number; importedAssets: number; favoriteWarning: string | null; cleanupWarning: string | null }>('/image-gallery/import', { manifest, files })
  return data
}

export async function uploadImageMaterial(file: File) {
  const form = new FormData()
  form.append('file', file)
  const { data } = await uploadHttp.post<ImageMaterial>('/image-materials/upload', form)
  return data
}

export async function saveImageAssetsAsMaterials(assetIds: string[]) {
  const { data } = await http.post<{ items: ImageMaterial[]; saved: number }>('/image-materials/from-assets', { asset_ids: assetIds })
  return data
}

export async function markImageMaterialsUsed(materialIds: string[]) {
  const { data } = await http.post<{ used: number }>('/image-materials/use', { material_ids: materialIds })
  return data
}

export async function deleteImageMaterials(materialIds: string[]) {
  const { data } = await http.delete<{ deleted: number }>('/image-materials', { data: { material_ids: materialIds } })
  return data
}

export async function getImagePresets() {
  const { data } = await http.get<{ items: ImagePreset[] }>('/image-presets')
  return data.items
}

export async function createImagePreset(payload: ImagePresetPayload) {
  const { data } = await http.post<ImagePreset>('/image-presets', payload)
  return data
}

export async function updateImagePreset(id: string, payload: ImagePresetPayload) {
  const { data } = await http.put<ImagePreset>(`/image-presets/${encodeURIComponent(id)}`, payload)
  return data
}

export async function deleteImagePreset(id: string) {
  await http.delete(`/image-presets/${encodeURIComponent(id)}`)
}

export async function uploadImageReference(file: File) {
  const form = new FormData()
  form.append('file', file)
  const { data } = await uploadHttp.post('/image-uploads', form)
  return data
}

export async function deleteImageUpload(id: string) {
  await http.delete(`/image-uploads/${encodeURIComponent(id)}`)
}

export async function getImageJobs(params: { query?: string; status?: string; limit?: number; cursor?: string } = {}) {
  const { data } = await http.get<{ items: ImageJob[]; total: number; next_cursor: string | null; synced_at: string }>('/image-jobs', { params })
  return data
}

export async function getImageJob(id: string) {
  const { data } = await http.get<{ job: ImageJob }>(`/image-jobs/${encodeURIComponent(id)}`)
  return data.job
}

export async function createImageJob(payload: Record<string, unknown>, idempotencyKey?: string) {
  const { data } = await http.post<{ job: ImageJob }>('/image-jobs', payload, idempotencyKey ? { headers: { 'Idempotency-Key': idempotencyKey } } : undefined)
  return data.job
}

export interface ImageBatch {
  id: string
  status: 'active' | 'paused' | 'completed' | 'cancelled' | 'failed'
  prompts: string[]
  prompt_counts: number[]
  params?: Record<string, unknown>
  next_index: number
  created_jobs: number
  completed_jobs: number
  last_error: string | null
  created_at: string | null
  updated_at: string | null
  finished_at: string | null
  jobs: ImageJob[]
}

export async function getImageBatch(id?: string) {
  const path = id ? `/image-batches/${encodeURIComponent(id)}` : '/image-batches'
  const { data } = await http.get<{ batch: ImageBatch | null }>(path)
  return data.batch
}

export async function createImageBatch(payload: Record<string, unknown>, idempotencyKey: string) {
  const { data } = await http.post<{ batch: ImageBatch }>('/image-batches', payload, { headers: { 'Idempotency-Key': idempotencyKey } })
  return data.batch
}

export async function controlImageBatch(id: string, action: 'pause' | 'resume' | 'cancel') {
  const { data } = await http.post<{ batch: ImageBatch }>(`/image-batches/${encodeURIComponent(id)}/control`, { action })
  return data.batch
}

export interface EcomTemplate {
  id: string
  name: string
  groups: Array<'hero' | 'detail' | 'marketing'>
  keywords: string[]
  trigger_phrases: string[]
  variants: Array<{ key: string; description: string }>
  supports_image_reference: boolean
  structure_spec?: EcomStructureSpec
  version: string
}

export interface EcomSlotCopy {
  headline?: string
  subtitle?: string
  selling_points?: string[]
  usage_steps?: string
  cta?: string
  price?: string
  dimensions?: string
  labels?: string[]
}

export interface EcomReferenceState {
  key: string
  label: string
  description: string
  reference_indexes: number[]
}

export interface EcomVisualPlan {
  subject_state?: string
  subject_state_label?: string
  instances?: number
  scene?: string
  pose?: string
  camera_angle?: string
  framing?: string
  composition?: string
  background?: string
  background_hex?: string
  lighting?: string
  props?: string
  focus?: string
  copy_space?: string
  creative_direction?: string
  category_direction?: string
  creative_prompt?: string
  final_prompt?: string
  prompt_mode?: 'compiled' | 'direct'
  subject_ratio_pct?: number
  whitespace_pct?: number
  headline_pt?: number
  label_pt?: number
  reference_indexes?: number[]
  origin?: 'template' | 'ai'
}

export interface EcomStructureSpec {
  version?: number
  name?: string
  purpose?: string
  image_type?: string
  required_elements?: string[]
  information_elements?: string[]
  layout?: string
  composition?: string
  scene?: string
  background?: string
  background_hex?: string
  lighting?: string
  props?: string
  focus?: string
  visual_direction?: string
  allowed_camera_angles?: string[]
  default_framing?: string
  framing_flexible?: boolean
  presentation?: string
  subject_ratio_pct?: number
  whitespace_pct?: number
  headline_pt?: number
  label_pt?: number
  avoid?: string[]
  quality_rubric?: string[]
  identity_mode?: 'same_product' | 'comparison_competitor' | 'multi_component'
}

export interface EcomPackageSlot {
  slot_key: string
  section: 'hero' | 'detail' | 'marketing'
  title: string
  template_id: string
  template_name: string
  variant: string
  size: string
  candidate_count: number
  enabled?: boolean
  use_reference?: boolean
  purpose?: string
  copy?: EcomSlotCopy
  visual_plan?: EcomVisualPlan
  structure_spec?: EcomStructureSpec
  template_basis?: string[]
  reference_ids?: string[]
}

export interface EcomPackage {
  key: string
  name: string
  description: string
  slots: EcomPackageSlot[]
}

export interface EcomPlatformRule {
  hero_size: string
  detail_size: string
  safe_margin_pct: number
  whitespace_pct: number
  reserved_canvas: number[]
  reserved_zones: EcomReservedZone[]
}

export interface EcomReservedZone {
  id: string
  name: string
  section: 'all' | 'hero' | 'detail' | 'marketing'
  position: string
  x: number
  y: number
  width: number
  height: number
  kind: string
}

export interface EcomStylePreset {
  id: string
  name: string
  style_lock: {
    visual_direction: string
    palette: string[]
    color_temperature: string
    lighting: string
    background: string
    typography: string
    layout_system: string
    icon_system: string
    product_presentation: string
    camera: string
    negative: string
  }
  created_at: string | null
  updated_at: string | null
}

export interface EcomProductArchive {
  id: string
  name: string
  platform: string
  category: string
  copy_language: string
  product: Record<string, unknown>
  references: string[]
  created_at: string | null
  updated_at: string | null
}

export interface ImageBrandAsset {
  id: string
  kind: 'logo' | 'font' | 'icon'
  name: string
  filename: string
  mime: string
  bytes: number
  metadata: Record<string, unknown>
  url: string
  created_at: string | null
}

export interface EcomLibraries {
  styles: EcomStylePreset[]
  products: EcomProductArchive[]
}

export interface EcomCatalog {
  templates: EcomTemplate[]
  packages: EcomPackage[]
  default_package_key: string
  default_candidate_count: number
  default_style_lock: {
    visual_direction: string
    palette: string[]
    color_temperature: string
    lighting: string
    background: string
    typography: string
    layout_system: string
    icon_system: string
    product_presentation: string
    camera: string
    negative: string
  }
  platforms: string[]
  platform_rules: Record<string, EcomPlatformRule>
  copy_languages: Array<{ key: 'auto' | 'en' | 'zh' | 'none'; label: string }>
  conversion_drivers: Array<{ key: 'auto' | 'visual' | 'pain' | 'emotion'; label: string }>
  section_labels: Record<string, string>
  assistant: {
    configured: boolean
    reason: string
    model: string
  }
  quality_learning?: {
    min_runs: number
    templates: Record<string, EcomQualityLearningItem>
    models: Record<string, EcomQualityLearningItem>
  }
}

export interface EcomQualityLearningItem {
  template_name?: string
  quality_score: number | null
  learning_status: 'insufficient' | 'recommended' | 'stable' | 'watch'
  qa_checked: number
  qa_avg_score: number | null
}

export interface EcomAssistSuggestion {
  mode: 'analyze' | 'plan' | 'chat'
  reply?: string
  product: {
    name: string
    description: string
    material: string
    selling_points: string[]
    brand_colors: string[]
    dimensions: string
    headline: string
    subtitle: string
    cta: string
    price: string
    usage_steps: string
    target_audience?: string
    usage_scenario?: string
    brand_restrictions?: string
    before_state?: string
    after_state?: string
    copy_language?: 'en' | 'zh' | 'none'
  }
  style_lock: {
    visual_direction: string
    palette: string[]
    color_temperature: string
    lighting: string
    background: string
    typography: string
    layout_system: string
    icon_system: string
    product_presentation: string
    camera: string
    negative: string
  }
  reason: string
  conversion_driver?: 'visual' | 'pain' | 'emotion'
  conversion_driver_source?: 'manual' | 'auto' | 'analyze'
  conversion_driver_reason?: string
  reference_views?: string[]
  reference_states?: EcomReferenceState[]
  package_key?: string
  title?: string
  slots?: EcomPackageSlot[]
  generate_slot_key?: string
  missing_info?: EcomMissingInfo[]
  standalone?: EcomStandalonePlan | null
  generated_results?: EcomAgentGeneratedResult[]
  generation_attempted?: boolean
  presentation?: EcomAgentPresentation
  trace?: EcomAgentTrace[]
  usage?: EcomAssistantUsage
  duration_ms?: number
}

export interface EcomAssistantUsage {
  prompt_tokens?: number
  completion_tokens?: number
  total_tokens?: number
  cost?: number
  cost_usd?: number
}

export interface EcomAgentTrace {
  id?: string
  name: string
  status: 'done' | 'error'
  detail: string
  duration_ms?: number
}

export interface EcomAgentGeneratedResult {
  kind: 'standalone' | 'slot'
  project_id: string
  slot_key: string
  job_id: string
  status: string
  assets: ImageJobAsset[]
  error?: string
  title?: string
  template_id?: string
  template_name?: string
  variant?: string
  model?: string
  size?: string
  quality?: string
  output_format?: string
  prompt?: string
  negative_prompt?: string
}

export interface EcomAgentPresentationPlanItem {
  slot_key: string
  title: string
  section?: string
  template_id?: string
  template_name?: string
  variant?: string
  size?: string
  purpose?: string
  status?: string
  prompt_ready?: boolean
  prompt?: string
  negative_prompt?: string
  assets?: ImageJobAsset[]
}

export interface EcomAgentPresentationResult {
  kind: 'standalone' | 'slot'
  slot_key: string
  title: string
  template_id?: string
  template_name?: string
  variant?: string
  size?: string
  quality?: string
  output_format?: string
  model?: string
  status: string
  prompt: string
  negative_prompt?: string
  assets: ImageJobAsset[]
}

export interface EcomAgentPresentation {
  visual_brief: {
    product_name: string
    description: string
    visual_direction: string
    palette: string[]
    color_temperature: string
    lighting: string
    background: string
    camera: string
  }
  conversion_driver: string
  conversion_driver_reason: string
  assumptions: string[]
  plan: EcomAgentPresentationPlanItem[]
  results: EcomAgentPresentationResult[]
}

export interface EcomStandalonePlan {
  prompt: string
  negative_prompt: string
  image_key?: string
  size: string
  quality: string
  output_format: 'png' | 'jpeg' | 'webp'
  count: number
}

export interface EcomChatMessage {
  role: 'user' | 'assistant' | 'tool' | 'system'
  content: string
  createdAt?: number
  productContextId?: string
  contextBreak?: boolean
  attachment?: {
    id: string
    url: string
    filename: string
  }
  attachments?: Array<{
    id: string
    url: string
    filename: string
  }>
  toolName?: string
  toolStatus?: 'running' | 'done' | 'error'
  toolDetail?: string
  toolCallId?: string
  durationMs?: number
  usage?: EcomAssistantUsage
  projectId?: string
  slotKey?: string
  reviewKey?: string
  standaloneJobId?: string
  retryTaskId?: string
  presentation?: EcomAgentPresentation
}

export interface EcomAgentConversationSummary {
  id: string
  title: string
  revision: number
  created_at: string
  updated_at: string
  message_count: number
  running_task_id?: string
  latest_task_id?: string
  latest_task_status?: 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled'
  latest_task_finished_at?: string
}

export interface EcomAgentConversation {
  id: string
  title: string
  title_custom: boolean
  revision: number
  created_at: string
  updated_at: string
  messages: EcomChatMessage[]
  state: Record<string, unknown>
}

export interface EcomMissingInfo {
  field: 'category' | 'description' | 'material' | 'dimensions' | 'selling_points' | 'usage_steps'
    | 'target_audience' | 'usage_scenario' | 'brand_restrictions' | 'before_state' | 'after_state'
  label: string
}

export interface EcomAssistTask {
  id: string
  action: 'analyze' | 'plan' | 'chat'
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled'
  progress?: {
    stage: string
    label: string
    detail?: Record<string, unknown>
    updated_at?: string
  } | null
  events?: Array<{
    stage: string
    label: string
    detail?: Record<string, unknown>
    seq?: number
    updated_at?: string
  }>
  result: EcomAssistSuggestion | null
  stream_text?: string
  event_seq?: number
  error_code: string
  error_message: string
  created_at: string | null
  updated_at: string | null
  finished_at: string | null
}

export interface EcomAdminTemplate {
  id: string
  name: string
  groups: Array<'hero' | 'detail' | 'marketing'>
  enabled: boolean
  custom: boolean
  overridden: boolean
  keywords: string[]
  trigger_phrases: string[]
  prompt_template: Record<string, string>
  defaults: Record<string, string>
  variants: Record<string, { description: string; overrides: Record<string, string> }>
  category_tips: Record<string, string>
  examples: string[]
  anti_ai_tips: string
  supports_image_reference: boolean
  structure_spec: EcomStructureSpec
  version: string
}

export interface EcomAdminPackageSlot {
  slot_key: string
  section: 'hero' | 'detail' | 'marketing'
  title: string
  template_id: string
  template_name?: string
  variant: string
  size: string
}

export interface EcomAdminPackage {
  key: string
  name: string
  description: string
  enabled: boolean
  builtin: boolean
  slots: EcomAdminPackageSlot[]
}

export interface AdminEcomSettings {
  default_package_key: string
  default_candidate_count: number
  analysis_channel_id: string
  analysis_model: string
  vision_channel_id: string
  vision_model: string
  assistant_capabilities?: Record<string, boolean>
  analysis_path: string
  qa_enabled: boolean
  disabled_template_ids: string[]
  disabled_package_keys: string[]
  custom_packages: Array<{
    key: string
    name: string
    description: string
    slots: EcomAdminPackageSlot[]
  }>
  platform_rules: Record<string, EcomPlatformRule>
  assistant: {
    configured: boolean
    reason: string
    model: string
    vision_channel_id?: string
    vision_model?: string
    capabilities?: Record<string, boolean>
    runtime?: 'pi'
    pi_available?: boolean
  }
  templates: EcomAdminTemplate[]
  packages: EcomAdminPackage[]
  channels: Array<{
    id: string
    name: string
    provider: string
    protocol: string
    enabled: boolean
    models: string[]
    model_categories: Record<string, {
      category: ImageModelCategory
      source: 'auto' | 'manual'
    }>
    model_category_overrides: Record<string, ImageModelCategory>
    has_api_key: boolean
  }>
}

export interface AdminEcomStatistics {
  summary: {
    projects: number
    slots: number
    generated_slots: number
    explicit_selections: number
    generated_images: number
    runs: number
    qa_checked: number
    qa_passed: number
    qa_warning: number
    qa_failed: number
    qa_avg_score: number | null
    qa_pass_rate: number
    identity_checked: number
    identity_failed: number
    vision_checked: number
    issue_distribution: Array<{ code: string; count: number }>
  }
  templates: Array<{
    template_id: string
    template_name: string
    runs: number
    succeeded: number
    images: number
    generated_slots: number
    explicit_selections: number
    retries: number
    success_rate: number
    retry_rate: number
    selection_rate: number
    qa_checked: number
    qa_passed: number
    qa_warning: number
    qa_failed: number
    qa_avg_score: number | null
    qa_pass_rate: number
    qa_failure_rate: number
    identity_checked: number
    identity_failed: number
    quality_score: number | null
    learning_status: 'insufficient' | 'recommended' | 'stable' | 'watch'
  }>
  models: Array<{
    model_id: string
    runs: number
    succeeded: number
    images: number
    success_rate: number
    avg_duration_seconds: number | null
    qa_checked: number
    qa_passed: number
    qa_warning: number
    qa_failed: number
    qa_avg_score: number | null
    qa_pass_rate: number
    qa_failure_rate: number
    identity_checked: number
    identity_failed: number
    selection_rate: number
    quality_score: number | null
    learning_status: 'insufficient' | 'recommended' | 'stable' | 'watch'
  }>
  candidate_usage: Array<{
    position: number
    selected: number
    explicit_selections: number
    share: number
  }>
  quality_learning: {
    min_runs: number
    templates: Record<string, EcomQualityLearningItem>
    models: Record<string, EcomQualityLearningItem>
  }
}

export interface ChannelCapabilityRow {
  channel_id: string
  channel_name: string
  channel_enabled: boolean
  health_status: string
  provider: string
  protocol: string
  api_format: string
  model: string
  route_protocol: string | null
  logical_models: string[]
  supports_reference_image: boolean
  supports_mask: boolean
  max_images_per_job: number
  sizes: string[]
  qualities: string[]
  output_formats: string[]
  stream_previews: boolean
  stream_previews_mode: 'enabled' | 'auto' | 'disabled'
  supports_async_query: boolean
}

export interface EcomProjectSlot extends EcomPackageSlot {
  id: string
  order_index: number
  template_version: string
  compiled_prompt?: string
  negative_prompt?: string
  render_spec?: Record<string, unknown>
  quality?: {
    status: 'checking' | 'passed' | 'warning' | 'failed' | 'skipped'
    score: number | null
    mode: 'local' | 'local+vision' | 'local+identity' | 'local+vision+identity'
    summary: string
    issues: Array<{
      asset_id?: string
      request_index?: number
      code: string
      severity: 'warning' | 'error'
      message: string
    }>
    assets?: Array<{
      asset_id: string
      request_index: number
      status: 'passed' | 'warning' | 'failed'
      score: number
      summary: string
      issues: Array<{ code: string; severity: 'warning' | 'error'; message: string }>
      identity?: {
        status: 'passed' | 'failed' | 'uncertain' | 'unverified'
        verdict: 'same' | 'different' | 'uncertain'
        confidence: number
        summary: string
        differences: string[]
      } | null
    }>
    identity_status?: 'passed' | 'failed' | 'uncertain' | 'unverified'
    identity_note?: string
    vision_note?: string
    checked_at: string
  } | null
  status: string
  job_id: string | null
  selected_asset_id: string | null
  assets: ImageJobAsset[]
  preview_images?: ImageJob['preview_images']
  error_message: string | null
}

export type EcomWorkflowMode = 'batch' | 'step' | 'auto'
export type EcomWorkflowState =
  | 'running'
  | 'ready'
  | 'generating'
  | 'reviewing'
  | 'awaiting_confirmation'
  | 'paused'
  | 'failed'
  | 'completed'
  | 'cancelled'

export interface EcomWorkflowReview {
  decision: 'accept' | 'retry' | 'replan'
  summary: string
  issues: string[]
  retry_instruction: string
  next_instruction: string
  retry_plan?: Record<string, unknown>
  next_plan?: Record<string, unknown>
  next_slot_key?: string
  source: 'ai' | 'rules' | 'system'
  reviewed_at: string
  applied_next?: boolean
  auto_action?: string
}

export interface EcomWorkflow {
  mode: EcomWorkflowMode
  state: EcomWorkflowState
  current_order_index?: number | null
  current_slot_key?: string
  current_job_id?: string | null
  last_job_id?: string | null
  max_retries?: number
  retry_counts?: Record<string, number>
  max_replans?: number
  replan_counts?: Record<string, number>
  review?: EcomWorkflowReview | null
  last_review?: EcomWorkflowReview | null
  pending_action?: { type: 'next' | 'retry_current'; slot_key?: string; slot_id?: string } | null
  pause_requested?: boolean
  history?: Array<Record<string, unknown>>
  updated_at?: string
}

export interface EcomProject {
  id: string
  owner_id: number
  title: string
  platform: string
  category: string
  product_name: string
  product: Record<string, unknown>
  style_lock: Record<string, unknown>
  style_lock_hash: string
  package_key: string
  params: Record<string, unknown>
  workflow: EcomWorkflow
  status: string
  batch_id: string | null
  batch_status: string | null
  last_error: string | null
  slot_total: number
  slot_completed: number
  slot_failed: number
  slots: EcomProjectSlot[]
  created_at: string | null
  updated_at: string | null
}

export async function getEcommerceCatalog() {
  const { data } = await http.get<EcomCatalog>('/image/ecom/catalog')
  return data
}

export async function getEcommerceLibraries() {
  const { data } = await http.get<EcomLibraries>('/image/ecom/libraries')
  return data
}

export async function getImageBrandAssets(kind = '') {
  const { data } = await http.get<{ items: ImageBrandAsset[] }>('/image/brand-assets', { params: { kind } })
  return data.items
}

export async function uploadImageBrandAsset(kind: ImageBrandAsset['kind'], name: string, file: File) {
  const form = new FormData()
  form.append('kind', kind)
  form.append('name', name)
  form.append('file', file)
  const { data } = await uploadHttp.post<{ asset: ImageBrandAsset }>('/image/brand-assets', form)
  return data.asset
}

export async function renameImageBrandAsset(id: string, name: string) {
  const { data } = await http.put<{ asset: ImageBrandAsset }>(`/image/brand-assets/${encodeURIComponent(id)}`, { name })
  return data.asset
}

export async function deleteImageBrandAsset(id: string) {
  await http.delete(`/image/brand-assets/${encodeURIComponent(id)}`)
}

export async function saveEcommerceStylePreset(payload: Record<string, unknown>, presetId = '') {
  const path = presetId ? `/image/ecom/style-presets/${encodeURIComponent(presetId)}` : '/image/ecom/style-presets'
  const { data } = await http.request<{ preset: EcomStylePreset }>({ url: path, method: presetId ? 'put' : 'post', data: payload })
  return data.preset
}

export async function deleteEcommerceStylePreset(presetId: string) {
  await http.delete(`/image/ecom/style-presets/${encodeURIComponent(presetId)}`)
}

export async function saveEcommerceProductArchive(payload: Record<string, unknown>, archiveId = '') {
  const path = archiveId ? `/image/ecom/product-archives/${encodeURIComponent(archiveId)}` : '/image/ecom/product-archives'
  const { data } = await http.request<{ archive: EcomProductArchive }>({ url: path, method: archiveId ? 'put' : 'post', data: payload })
  return data.archive
}

export async function deleteEcommerceProductArchive(archiveId: string) {
  await http.delete(`/image/ecom/product-archives/${encodeURIComponent(archiveId)}`)
}

export async function previewEcommerceProject(payload: Record<string, unknown>) {
  const { data } = await http.post<{
    plan: {
      title: string
      conversion_driver: 'visual' | 'pain' | 'emotion'
      reference_states?: EcomReferenceState[]
      shot_sequence: { categories: string[]; framing: string[]; warnings?: string[] }
      slots: Array<EcomProjectSlot & { order_index: number; planning?: { category?: string; framing?: string }; visual_plan?: EcomVisualPlan }>
    }
  }>('/image/ecom/plan/preview', payload)
  return data.plan
}

export async function assistEcommerceProject(payload: Record<string, unknown>) {
  const { data } = await http.post<{ suggestion: EcomAssistSuggestion }>('/image/ecom/assist', payload, { timeout: 120 * 1000 })
  return data.suggestion
}

export async function createEcommerceAssistTask(payload: Record<string, unknown>) {
  const { data } = await http.post<{ task: EcomAssistTask }>('/image/ecom/assist/tasks', payload, { timeout: 15 * 1000 })
  return data.task
}

export async function optimizeEcommercePrompt(prompt: string, mode: 'auto' | 'image' | 'ecommerce' = 'image') {
  const { data } = await http.post<{ prompt: string }>(
    '/image/ecom/prompt/optimize',
    { prompt, mode },
    { timeout: 60 * 1000 },
  )
  return data.prompt
}

export async function getEcommerceAssistTask(taskId: string) {
  const { data } = await http.get<{ task: EcomAssistTask }>(`/image/ecom/assist/tasks/${encodeURIComponent(taskId)}`, { timeout: 15 * 1000 })
  return data.task
}

export async function cancelEcommerceAssistTask(taskId: string) {
  const { data } = await http.post<{ task: EcomAssistTask }>(
    `/image/ecom/assist/tasks/${encodeURIComponent(taskId)}/cancel`,
    undefined,
    { timeout: 15 * 1000 },
  )
  return data.task
}

export async function retryEcommerceAssistTask(taskId: string) {
  const { data } = await http.post<{ task: EcomAssistTask }>(
    `/image/ecom/assist/tasks/${encodeURIComponent(taskId)}/retry`,
    undefined,
    { timeout: 15 * 1000 },
  )
  return data.task
}

export interface EcomAssistStreamOptions {
  afterSeq?: number
  initialTask?: EcomAssistTask
  onConnection?: (state: 'reconnecting' | 'reconnected') => void
}

export async function streamEcommerceAssistTask(
  taskId: string,
  onTask: (task: EcomAssistTask) => void,
  signal?: AbortSignal,
  options: EcomAssistStreamOptions = {},
) {
  const headers: Record<string, string> = {}
  if (activeCompanyId.value) headers['X-Company-Id'] = String(activeCompanyId.value)
  const controller = new AbortController()
  let timedOut = false
  const timer = globalThis.setTimeout(() => {
    timedOut = true
    controller.abort()
  }, 420 * 1000)
  const abortFromCaller = () => controller.abort()
  if (signal?.aborted) controller.abort()
  else signal?.addEventListener('abort', abortFromCaller, { once: true })
  const cloneTask = (task: EcomAssistTask): EcomAssistTask => ({
    ...task,
    progress: task.progress ? { ...task.progress } : task.progress,
    events: (task.events || []).map((event) => ({
      ...event,
      detail: event.detail ? { ...event.detail } : event.detail,
    })),
  })
  let latest: EcomAssistTask | null = options.initialTask ? cloneTask(options.initialTask) : null
  let cursor = Math.max(
    0,
    Number(options.afterSeq ?? options.initialTask?.event_seq ?? 0) || 0,
  )
  let reconnecting = false
  let retryDelay = 800
  try {
    while (!controller.signal.aborted) {
      try {
        const requestHeaders = { ...headers }
        if (cursor > 0) requestHeaders['Last-Event-ID'] = String(cursor)
        const query = cursor > 0 ? `?after=${cursor}` : ''
        const response = await fetch(
          `/api/image/ecom/assist/tasks/${encodeURIComponent(taskId)}/events${query}`,
          {
            credentials: 'same-origin',
            headers: requestHeaders,
            signal: controller.signal,
          },
        )
        if (!response.ok || !response.body) {
          const error = new Error(`AI 实时进度连接失败（HTTP ${response.status}）`)
          if (response.status >= 400 && response.status < 500) {
            error.name = 'EcomAssistServerError'
          }
          throw error
        }
        if (reconnecting) {
          reconnecting = false
          retryDelay = 800
          options.onConnection?.('reconnected')
        }
        const reader = response.body.getReader()
        const decoder = new TextDecoder()
        let buffer = ''
        while (true) {
          const { done, value } = await reader.read()
          if (done) break
          buffer += decoder.decode(value, { stream: true })
          const blocks = buffer.split(/\r?\n\r?\n/)
          buffer = blocks.pop() || ''
          for (const block of blocks) {
            let blockCursor = 0
            let eventName = ''
            const dataLines: string[] = []
            for (const line of block.split(/\r?\n/)) {
              if (line.startsWith('id:')) {
                const parsed = Number(line.slice(3).trim())
                if (Number.isFinite(parsed) && parsed > blockCursor) blockCursor = parsed
              } else if (line.startsWith('event:')) {
                eventName = line.slice(6).trim()
              } else if (line.startsWith('data:')) {
                dataLines.push(line.slice(5).trim())
              }
            }
            if (!dataLines.length) continue
            const payload = JSON.parse(dataLines.join('\n')) as Record<string, unknown> & {
              message?: string
            }
            const isTaskSnapshot = typeof payload.id === 'string'
              && typeof payload.action === 'string'
              && typeof payload.status === 'string'
              && 'result' in payload
            if (!isTaskSnapshot && payload.message) {
              const error = new Error(payload.message)
              error.name = 'EcomAssistServerError'
              throw error
            }
            if (blockCursor > cursor) cursor = blockCursor
            if (isTaskSnapshot) {
              const snapshot = payload as unknown as EcomAssistTask
              if (typeof snapshot.event_seq === 'number' && snapshot.event_seq > cursor) {
                cursor = snapshot.event_seq
              }
              latest = cloneTask(snapshot)
              onTask(latest)
              if (['succeeded', 'failed', 'cancelled'].includes(latest.status)) {
                return latest
              }
              continue
            }
            if (!latest) latest = cloneTask(await getEcommerceAssistTask(taskId))
            const eventSeq = Math.max(blockCursor, Number(payload.seq || 0) || 0)
            const currentSeq = Math.max(0, Number(latest.event_seq || 0) || 0)
            if (eventSeq > 0 && eventSeq <= currentSeq) {
              cursor = Math.max(cursor, eventSeq)
              continue
            }
            const nextSeq = eventSeq || currentSeq
            if (eventName === 'text_delta') {
              const delta = typeof payload.delta === 'string' ? payload.delta : ''
              if (!delta) continue
              latest = {
                ...latest,
                stream_text: (latest.stream_text || '') + delta,
                event_seq: nextSeq,
              }
            } else if (eventName === 'progress' || eventName === 'file_output') {
              const eventItem = {
                stage: typeof payload.stage === 'string' ? payload.stage : '',
                label: typeof payload.label === 'string' ? payload.label : '',
                detail: payload.detail && typeof payload.detail === 'object' && !Array.isArray(payload.detail)
                  ? payload.detail as Record<string, unknown>
                  : {},
                seq: nextSeq,
                ...(typeof payload.updated_at === 'string' ? { updated_at: payload.updated_at } : {}),
              }
              latest = {
                ...latest,
                events: [...(latest.events || []), eventItem].slice(-50),
                ...(eventName === 'progress' ? { progress: eventItem } : {}),
                event_seq: nextSeq,
              }
            } else if (eventName === 'status') {
              const status = typeof payload.status === 'string'
                ? payload.status
                : latest.status
              latest = {
                ...latest,
                status: status as EcomAssistTask['status'],
                event_seq: nextSeq,
              }
            } else {
              continue
            }
            if (nextSeq > cursor) cursor = nextSeq
            onTask(latest)
            if (['succeeded', 'failed', 'cancelled'].includes(latest.status)) {
              return latest
            }
          }
        }
        if (latest && ['succeeded', 'failed', 'cancelled'].includes(latest.status)) return latest
        throw new Error('AI 实时进度连接已中断')
      } catch (error) {
        if (controller.signal.aborted) {
          if (signal?.aborted) throw new DOMException('Aborted', 'AbortError')
          if (timedOut) throw new Error('AI 处理超时，请稍后重试')
          throw error
        }
        if (error instanceof Error && error.name === 'EcomAssistServerError') throw error
        if (!reconnecting) {
          reconnecting = true
          options.onConnection?.('reconnecting')
        }
        await new Promise<void>((resolve) => {
          const waitTimer = globalThis.setTimeout(resolve, retryDelay)
          const stopWaiting = () => {
            globalThis.clearTimeout(waitTimer)
            resolve()
          }
          controller.signal.addEventListener('abort', stopWaiting, { once: true })
        })
        retryDelay = Math.min(5000, Math.round(retryDelay * 1.5))
      }
    }
    if (timedOut) throw new Error('AI 处理超时，请稍后重试')
    throw new DOMException('Aborted', 'AbortError')
  } finally {
    globalThis.clearTimeout(timer)
    signal?.removeEventListener('abort', abortFromCaller)
  }
}

export interface EcomGenerationStreamState {
  project_id?: string
  slot_id?: string
  slot_key?: string
  job_id?: string
  status?: string
  progress?: number
  assets?: ImageJobAsset[]
  quality?: Record<string, unknown> | null
  iteration?: number
  max_iterations?: number
  auto_pending?: boolean
  terminal?: boolean
  name?: string
  message?: string
}

async function streamEcommerceEvents(
  url: string,
  onEvent: (event: string, payload: EcomGenerationStreamState) => void,
  timeoutMs: number,
) {
  const headers: Record<string, string> = {}
  if (activeCompanyId.value) headers['X-Company-Id'] = String(activeCompanyId.value)
  const controller = new AbortController()
  const timer = globalThis.setTimeout(() => controller.abort(), timeoutMs)
  try {
    const response = await fetch(url, {
      credentials: 'same-origin',
      headers,
      signal: controller.signal,
    })
    if (!response.ok || !response.body) {
      throw new Error(`实时进度连接失败（HTTP ${response.status}）`)
    }
    const reader = response.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    let latest: EcomGenerationStreamState | null = null
    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const blocks = buffer.split(/\r?\n\r?\n/)
      buffer = blocks.pop() || ''
      for (const block of blocks) {
        let event = 'message'
        const dataLines: string[] = []
        for (const line of block.split(/\r?\n/)) {
          if (line.startsWith('event:')) event = line.slice(6).trim()
          else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim())
        }
        if (!dataLines.length) continue
        const payload = JSON.parse(dataLines.join('\n')) as EcomGenerationStreamState
        if (event === 'error') throw new Error(payload.message || '实时进度处理失败')
        latest = payload
        onEvent(event, payload)
        if (event === 'done') return payload
      }
    }
    if (latest) return latest
    throw new Error('实时进度连接已中断')
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw new Error('实时进度等待超时')
    }
    throw error
  } finally {
    globalThis.clearTimeout(timer)
  }
}

export function streamEcommerceSlotGeneration(
  projectId: string,
  slotId: string,
  onEvent: (event: string, payload: EcomGenerationStreamState) => void,
) {
  return streamEcommerceEvents(
    `/api/image/ecom/projects/${encodeURIComponent(projectId)}/slots/${encodeURIComponent(slotId)}/events`,
    onEvent,
    15 * 60 * 1000,
  )
}

export function streamImageJob(
  jobId: string,
  onEvent: (event: string, payload: EcomGenerationStreamState) => void,
) {
  return streamEcommerceEvents(
    `/api/image-jobs/${encodeURIComponent(jobId)}/events`,
    onEvent,
    15 * 60 * 1000,
  )
}

export async function getEcommerceChatDraft() {
  const { data } = await http.get<{
    messages: EcomChatMessage[]
    state?: Record<string, unknown>
    updated_at: string
    conversation?: EcomAgentConversationSummary
  }>('/image/ecom/chat-draft', { timeout: 15 * 1000 })
  return data
}

export async function saveEcommerceChatDraft(
  messages: EcomChatMessage[],
  state?: Record<string, unknown>,
  expectedRevision?: number,
  persistConversation = true,
) {
  const { data } = await http.put<{
    messages: EcomChatMessage[]
    state?: Record<string, unknown>
    updated_at: string
    conversation?: EcomAgentConversationSummary
  }>(
    '/image/ecom/chat-draft',
    {
      messages,
      ...(state ? { state } : {}),
      ...(typeof expectedRevision === 'number' && expectedRevision > 0
        ? { expected_revision: expectedRevision }
        : {}),
      ...(!persistConversation ? { persist_conversation: false } : {}),
    },
    { timeout: 15 * 1000 },
  )
  return data
}

export async function getEcommerceAgentConversations(params: { limit?: number; offset?: number } = {}) {
  const { data } = await http.get<{
    items: EcomAgentConversationSummary[]
    active_id: string
    has_more: boolean
    total: number
  }>('/image/ecom/agent/conversations', {
    params,
    timeout: 15 * 1000,
  })
  return data
}

export async function createEcommerceAgentConversation(
  payload: {
    messages?: EcomChatMessage[]
    state?: Record<string, unknown>
    title?: string
  } = {},
) {
  const { data } = await http.post<{ conversation: EcomAgentConversationSummary }>(
    '/image/ecom/agent/conversations',
    payload,
    { timeout: 15 * 1000 },
  )
  return data.conversation
}

export async function getEcommerceAgentConversation(conversationId: string) {
  const { data } = await http.get<{ conversation: EcomAgentConversation }>(
    `/image/ecom/agent/conversations/${encodeURIComponent(conversationId)}`,
    { timeout: 15 * 1000 },
  )
  return data.conversation
}

export async function saveEcommerceAgentConversation(
  conversationId: string,
  messages: EcomChatMessage[],
  state: Record<string, unknown>,
  expectedRevision?: number,
) {
  const { data } = await http.put<{
    conversation: EcomAgentConversationSummary
    messages: EcomChatMessage[]
    state: Record<string, unknown>
  }>(
    `/image/ecom/agent/conversations/${encodeURIComponent(conversationId)}`,
    {
      messages,
      state,
      ...(typeof expectedRevision === 'number' && expectedRevision > 0
        ? { expected_revision: expectedRevision }
        : {}),
    },
    { timeout: 20 * 1000 },
  )
  return data
}

export async function renameEcommerceAgentConversation(conversationId: string, title: string) {
  const { data } = await http.patch<{ conversation: EcomAgentConversationSummary }>(
    `/image/ecom/agent/conversations/${encodeURIComponent(conversationId)}`,
    { title },
    { timeout: 15 * 1000 },
  )
  return data.conversation
}

export async function deleteEcommerceAgentConversations(ids: string[]) {
  const normalized = [...new Set(ids.filter(Boolean))]
  if (!normalized.length) return { deleted: 0 }
  const { data } = normalized.length === 1
    ? await http.delete<{ deleted: number }>(
      `/image/ecom/agent/conversations/${encodeURIComponent(normalized[0])}`,
      { timeout: 15 * 1000 },
    )
    : await http.post<{ deleted: number }>(
      '/image/ecom/agent/conversations/bulk-delete',
      { ids: normalized },
      { timeout: 15 * 1000 },
    )
  return data
}

export async function getEcommerceProjects(limit = 30) {
  const { data } = await http.get<{ items: EcomProject[] }>('/image/ecom/projects', { params: { limit } })
  return data.items
}

export async function getEcommerceProject(id: string) {
  const { data } = await http.get<{ project: EcomProject }>(`/image/ecom/projects/${encodeURIComponent(id)}`)
  return data.project
}

export async function saveEcommerceProjectConversation(projectId: string, messages: EcomChatMessage[]) {
  const { data } = await http.put<{ project: EcomProject }>(
    `/image/ecom/projects/${encodeURIComponent(projectId)}/conversation`,
    { messages },
  )
  return data.project
}

export async function createEcommerceProject(payload: Record<string, unknown>, idempotencyKey: string) {
  const { data } = await http.post<{ project: EcomProject }>('/image/ecom/projects', payload, { headers: { 'Idempotency-Key': idempotencyKey } })
  return data.project
}

export async function retryEcommerceSlot(projectId: string, slotId: string) {
  const { data } = await http.post<{ project: EcomProject }>(`/image/ecom/projects/${encodeURIComponent(projectId)}/slots/${encodeURIComponent(slotId)}/retry`)
  return data.project
}

export async function generateEcommerceChatSlot(
  payload: Record<string, unknown>,
  slotKey: string,
  projectId = '',
  instruction = '',
) {
  const { data } = await http.post<{ project: EcomProject }>('/image/ecom/projects/chat-generate', {
    payload,
    slot_key: slotKey,
    project_id: projectId,
    instruction,
  }, { timeout: 30 * 1000 })
  return data.project
}

export async function selectEcommerceSlotAsset(projectId: string, slotId: string, assetId: string) {
  const { data } = await http.patch<{ project: EcomProject }>(`/image/ecom/projects/${encodeURIComponent(projectId)}/slots/${encodeURIComponent(slotId)}/select`, { asset_id: assetId })
  return data.project
}

export async function controlEcommerceProject(projectId: string, action: 'pause' | 'resume' | 'cancel') {
  const { data } = await http.post<{ project: EcomProject }>(`/image/ecom/projects/${encodeURIComponent(projectId)}/control`, { action })
  return data.project
}

export async function decideEcommerceWorkflow(
  projectId: string,
  payload: { action: 'continue' | 'retry' | 'replan'; note?: string; use_suggestion?: boolean },
) {
  const { data } = await http.post<{ project: EcomProject }>(`/image/ecom/projects/${encodeURIComponent(projectId)}/workflow/decision`, payload)
  return data.project
}

export async function deleteEcommerceProject(projectId: string) {
  await http.delete(`/image/ecom/projects/${encodeURIComponent(projectId)}`)
}

export async function cancelImageJob(id: string) {
  const { data } = await http.post<{ job: ImageJob }>(`/image-jobs/${encodeURIComponent(id)}/cancel`)
  return data.job
}

export async function retryImageJob(id: string, mode: 'all' | 'failed' = 'all') {
  const { data } = await http.post<{ job: ImageJob }>(`/image-jobs/${encodeURIComponent(id)}/retry`, { mode })
  return data.job
}

export async function deleteImageJob(id: string) {
  await http.delete(`/image-jobs/${encodeURIComponent(id)}`)
}

export async function bulkDeleteImageJobs(ids: string[]) {
  const { data } = await http.post<{ deleted: number; failed: number; failures: Array<{ id: string; message: string }> }>('/image-jobs/bulk-delete', { ids })
  return data
}

export async function getAdminImageSummary() {
  const { data } = await http.get('/admin/image/summary')
  return data as { total: number; counts: Record<string, number>; channels: ImageChannel[]; availability: Record<string, unknown> }
}

export async function getAdminImageBasicSettings() {
  const { data } = await http.get<ImageStudioDefaults>('/admin/image/basic-settings')
  return data
}

export async function updateAdminImageBasicSettings(payload: ImageStudioDefaults) {
  const { data } = await http.put<ImageStudioDefaults>('/admin/image/basic-settings', payload)
  return data
}

export async function getAdminEcommerceSettings() {
  const { data } = await http.get<AdminEcomSettings>('/admin/image/ecom/settings')
  return data
}

export async function updateAdminEcommerceSettings(payload: AdminEcomSettings) {
  const { data } = await http.put<AdminEcomSettings>('/admin/image/ecom/settings', payload)
  return data
}

export async function getAdminEcommerceStatistics() {
  const { data } = await http.get<AdminEcomStatistics>('/admin/image/ecom/statistics')
  return data
}

export async function createAdminEcommerceTemplate(payload: Record<string, unknown>) {
  const { data } = await http.post<AdminEcomSettings>('/admin/image/ecom/templates', payload)
  return data
}

export async function updateAdminEcommerceTemplate(templateId: string, payload: Record<string, unknown>) {
  const { data } = await http.put<AdminEcomSettings>(
    `/admin/image/ecom/templates/${encodeURIComponent(templateId)}`,
    payload,
  )
  return data
}

export async function deleteAdminEcommerceTemplate(templateId: string) {
  const { data } = await http.delete<AdminEcomSettings>(
    `/admin/image/ecom/templates/${encodeURIComponent(templateId)}`,
  )
  return data
}

export interface ImagePointsOverview {
  rule: { enabled: boolean; default_base_points: number; quality_multipliers: Record<'auto' | 'low' | 'medium' | 'high', number>; updated_by: number | null; updated_at: string | null }
  total_balance: number
  accounts: Array<{ owner_id: number; username: string; balance: number }>
  entries: Array<{ id: string; owner_id: number; username: string; job_id: string | null; kind: string; delta: number; balance_after: number; note: string; created_by: number | null; created_at: string | null }>
}

export async function getAdminImagePoints() {
  const { data } = await http.get<ImagePointsOverview>('/admin/image/points')
  return data
}

export async function updateAdminImagePointsRule(payload: Omit<ImagePointsOverview['rule'], 'updated_by' | 'updated_at'>) {
  const { data } = await http.put<ImagePointsOverview['rule']>('/admin/image/points/rule', payload)
  return data
}

export async function grantAdminImagePoints(payload: { owner_id: number; amount: number; note: string; request_key: string }) {
  const { data } = await http.post<{ owner_id: number; balance: number; delta: number; transaction_id: string }>('/admin/image/points/grant', payload)
  return data
}

export async function getAdminImageLogicalModels() {
  const { data } = await http.get<{ items: ImageLogicalModel[] }>('/admin/image/logical-models')
  return data.items
}

export async function getAdminImageCapabilityMatrix() {
  const { data } = await http.get<{ items: ChannelCapabilityRow[] }>('/admin/image/capability-matrix')
  return data.items
}

export async function syncAdminImageLogicalModels() {
  const { data } = await http.post<{ items: ImageLogicalModel[] }>('/admin/image/logical-models/sync')
  return data.items
}

export async function saveAdminImageLogicalModel(payload: ImageLogicalModel) {
  const { data } = await http.put<ImageLogicalModel>('/admin/image/logical-models', payload)
  return data
}

export async function getAdminImageJobs(params: { query?: string; status?: string; page?: number; page_size?: number } = {}) {
  const { data } = await http.get<{ items: ImageJob[]; total: number; counts: Record<string, number>; page: number; page_size: number; pages: number }>('/admin/image/jobs', { params })
  return data
}

export async function getAdminImageJob(id: string) {
  const { data } = await http.get<{ job: ImageJob }>(`/admin/image/jobs/${encodeURIComponent(id)}`)
  return data.job
}

export async function cancelAdminImageJob(id: string) {
  const { data } = await http.post<{ job: ImageJob }>(`/admin/image/jobs/${encodeURIComponent(id)}/cancel`)
  return data.job
}

export async function retryAdminImageJob(id: string) {
  const { data } = await http.post<{ job: ImageJob }>(`/admin/image/jobs/${encodeURIComponent(id)}/retry`)
  return data.job
}

export async function confirmAdminImageJobFailed(id: string, reason: string) {
  const { data } = await http.post<{ job: ImageJob }>(`/admin/image/jobs/${encodeURIComponent(id)}/review/confirm-failed`, { reason })
  return data.job
}

export async function provideAdminImageJobResults(id: string, urls: string[], note = '') {
  const { data } = await http.post<{ job: ImageJob }>(`/admin/image/jobs/${encodeURIComponent(id)}/review/provide-result`, { urls, note }, { timeout: 120 * 1000 })
  return data.job
}

export async function resumeAdminImageJobQuery(id: string, providerTaskId = '') {
  const { data } = await http.post<{ status: string; message: string; job?: ImageJob }>(`/admin/image/jobs/${encodeURIComponent(id)}/review/resume-query`, { provider_task_id: providerTaskId }, { timeout: 120 * 1000 })
  return data
}

export interface ImageJobAttempt {
  id: string
  job_id: string
  job_status: string
  prompt: string
  owner_id: number
  username: string
  attempt_no: number
  status: string
  provider: string
  channel_id: string | null
  model: string
  provider_task_id: string | null
  next_poll_at: string | null
  worker_id: string | null
  last_upstream_status: string | null
  error_code: string | null
  error_message: string | null
  assets: ImageJobAsset[]
  started_at: string | null
  finished_at: string | null
  created_at: string | null
}

export async function getAdminImageAttempts(params: { query?: string; status?: string; limit?: number; offset?: number } = {}) {
  const { data } = await http.get<{ items: ImageJobAttempt[]; total: number; limit: number; offset: number }>('/admin/image/attempts', { params })
  return data
}

export async function getAdminImageAssets(limit = 100, offset = 0, query = '') {
  const { data } = await http.get('/admin/image/assets', { params: { limit, offset, query } })
  return data as { items: Array<{ id: string; url: string; job_id: string; owner_id: number; storage_key: string; mime: string; bytes: number; width: number | null; height: number | null; exists: boolean; created_at: string | null }>; total: number; total_bytes: number; limit: number; offset: number; storage_mode: string }
}

export async function deleteAdminImageAssets(assetIds: string[]) {
  const { data } = await http.post<{ deleted: number; requested: number; missing: number; errors: Array<{ id: string; storage: string; error: string }> }>('/admin/image/assets/delete', { asset_ids: assetIds })
  return data
}

export interface ImageBillingSummary {
  period: string
  totals_by_currency: Array<{ currency: string; estimated_cost_cents: number; actual_cost_cents: number; difference_cents: number }>
  image_count: number
  channels: Array<{
    channel_id: string | null
    channel_name: string
    currency: string
    image_count: number
    estimated_cost_cents: number
    actual_cost_cents: number
    difference_cents: number
  }>
  entries: Array<{
    id: string
    period: string
    channel_id: string | null
    channel_name: string
    currency: string
    amount_cents: number
    reference: string
    created_by: number | null
    created_at: string | null
  }>
}

export async function getAdminImageBilling(period: string) {
  const { data } = await http.get<ImageBillingSummary>('/admin/image/billing', { params: { period } })
  return data
}

export async function addAdminImageBillingEntry(payload: { period: string; channel_id: string; currency: string; amount_cents: number; reference: string }) {
  const { data } = await http.post('/admin/image/billing', payload)
  return data
}

export async function deleteAdminImageBillingEntry(id: string) {
  await http.delete(`/admin/image/billing/${encodeURIComponent(id)}`)
}

export interface ImageStorageConfiguration {
  mode: string
  primary: { endpoint: string; region: string; bucket: string; prefix: string; credentials_configured: boolean; active: boolean; governance: ImageStorageGovernance }
  backup: { endpoint: string; region: string; bucket: string; prefix: string; credentials_configured: boolean; configured: boolean; governance: ImageStorageGovernance }
  restore: { endpoint: string; region: string; bucket: string; prefix: string; credentials_configured: boolean; configured: boolean }
}

export interface ImageStorageGovernance {
  versioning: 'enabled' | 'suspended' | 'disabled'
  noncurrent_version_expiration_days: number | null
  abort_incomplete_multipart_upload_days: number | null
  error: string | null
}

export interface ImageBackupScan {
  items: Array<{ id: string; job_id: string; owner_id: number; storage_key: string; mime: string; bytes: number; width: number | null; height: number | null; created_at: string | null; primary_exists: boolean; backup_exists: boolean; backup_key: string | null }>
  total_assets: number
  scanned_assets: number
  truncated: boolean
  primary_objects_truncated: boolean
  backup_objects_truncated: boolean
  orphan_scan_complete: boolean
  primary_missing: number
  backup_missing: number | null
  primary_orphans: Array<{ key: string; bytes: number; last_modified: string | null }>
  backup_orphans: Array<{ key: string; bytes: number; last_modified: string | null }>
  backup_configured: boolean
  limit: number
  storage_mode: string
}

export async function getAdminImageStorageConfiguration() {
  const { data } = await http.get<ImageStorageConfiguration>('/admin/image/storage/config')
  return data
}

export async function updateAdminImageStorageVersioning(target: 'primary' | 'backup', enabled: boolean) {
  const { data } = await http.post<{ target: 'primary' | 'backup'; governance: ImageStorageGovernance }>('/admin/image/storage/versioning', { target, enabled })
  return data
}

export async function updateAdminImageStorageLifecycle(target: 'primary' | 'backup', days: number | null) {
  const { data } = await http.post<{ target: 'primary' | 'backup'; governance: ImageStorageGovernance }>('/admin/image/storage/lifecycle', { target, days })
  return data
}

export async function scanAdminImageBackup() {
  const { data } = await http.get<ImageBackupScan>('/admin/image/storage/scan', { params: { limit: 5000 }, timeout: 120 * 1000 })
  return data
}

export async function backupAdminImageAsset(id: string) {
  const { data } = await http.post<{ id: string; backup_key: string; bytes: number; sha256: string }>(`/admin/image/assets/${encodeURIComponent(id)}/backup`)
  return data
}

export async function restoreAdminImageAsset(id: string) {
  const { data } = await http.post<{ id: string; bytes: number; sha256: string; restored: boolean }>(`/admin/image/assets/${encodeURIComponent(id)}/restore`)
  return data
}

export async function runAdminImageRestoreDrill() {
  const { data } = await http.post<{ verified: boolean; sha256: string; bytes: number }>('/admin/image/storage/restore-drill', null, { timeout: 60 * 1000 })
  return data
}

export async function createAdminImageChannel(payload: Record<string, unknown>) {
  const { data } = await http.post<ImageChannel>('/admin/image/channels', payload)
  return data
}

export async function updateAdminImageChannel(id: string, payload: Record<string, unknown>) {
  const { data } = await http.put<ImageChannel>(`/admin/image/channels/${encodeURIComponent(id)}`, payload)
  return data
}

export async function toggleAdminImageChannel(id: string, enabled: boolean) {
  const { data } = await http.patch<ImageChannel>(`/admin/image/channels/${encodeURIComponent(id)}/enabled`, { enabled })
  return data
}

export async function probeAdminImageChannel(id: string, syncModels = false) {
  const { data } = await http.post<{ ok: boolean; message: string; models: string[]; channel: ImageChannel }>(
    `/admin/image/channels/${encodeURIComponent(id)}/probe`,
    { sync_models: syncModels },
    { timeout: 20 * 1000 },
  )
  return data
}

export async function deleteAdminImageChannel(id: string) {
  await http.delete(`/admin/image/channels/${encodeURIComponent(id)}`)
}

export async function discoverAdminImageModels(payload: { base_url: string; api_key?: string; channel_id?: string; protocol?: string; auth_mode?: string; auth_header?: string; auth_prefix?: string }) {
  const { data } = await http.post<{ ok: boolean; models: string[]; count: number; endpoint: string }>('/admin/image/models/discover', payload, { timeout: 20 * 1000 })
  return data
}

// ==================== 店铺管理（每用户登录自己的店铺） ====================

export async function getStoreSession() {
  const { data } = await http.get<StoreSession>('/store/session')
  return data
}

export async function loginStore(payload: {
  account?: string
  account_id?: number
  password?: string
  mall_id?: string
  remember?: boolean; verify_code?: string
  use_remembered?: boolean
}) {
  // 登录要跑 anti-content + 换码，实测 0.2~3.4s 偶发更慢，单独放宽超时
  const { data } = await http.post<StoreSession>('/store/session/login', payload, { timeout: 130 * 1000 })
  return data
}

export async function sendStoreLoginCode(payload: { account: string; contact_type?: number }) {
  const { data } = await http.post<{ sent: boolean; contactType: number }>(
    '/store/session/send-code',
    payload,
    { timeout: 60 * 1000 },
  )
  return data
}

export async function logoutStore() {
  const { data } = await http.post<StoreSession>('/store/session/logout')
  return data
}

export async function refreshStoreSession() {
  const { data } = await http.post<StoreSession>('/store/session/refresh')
  return data
}

export async function forgetStorePassword() {
  const { data } = await http.delete<{ cleared: boolean }>('/store/session/remember')
  return data
}

// ==================== 商品创建 ====================
export async function suggestProductCategory(name: string) {
  const { data } = await http.post<ProductCategorySuggest>(
    '/store/products/category/suggest',
    { name },
    { timeout: 50 * 1000 },
  )
  return data
}

export async function searchProductCategories(keyword: string, isEn = false) {
  const { data } = await http.post<ProductCategorySuggest>(
    '/store/products/category/search',
    { keyword, is_en: isEn },
    { timeout: 50 * 1000 },
  )
  return data
}

export async function getCategoryConfig(leafCatId: number, siteId = 100) {
  const { data } = await http.get<{
    config: Record<string, unknown>
    english_name_required: boolean
    title_max_length: number
    spec_max_length: number
    sensitive_types: number[]
    extra_requirements: string[]
  }>('/store/products/category/config', {
    params: { leaf_cat_id: leafCatId, site_id: siteId },
    timeout: 40 * 1000,
  })
  return data
}

export async function getProductConstants() {
  const { data } = await http.get<ProductConstants>('/store/products/constants', {
    timeout: 30 * 1000,
  })
  return data
}

export async function getProductRegions(refresh = false) {
  const { data } = await http.get<ProductRegions>('/store/products/regions', {
    params: { refresh },
    timeout: 40 * 1000,
  })
  return data
}

export async function validateSizeTemplate(
  catId: number,
  ids: number[],
  generalSizeType = 0,
  sizeValues: string[] = [],
) {
  const { data } = await http.get<{
    ok: boolean
    bad: number[]
    typeBad?: number[]
    sizeBad?: { businessId: number; missing: string[]; sizes: string[] }[]
    available: ProductSizeTemplate[]
    suggestion: number | null
    reason: string
  }>('/store/products/size-template/validate', {
    params: {
      cat_id: catId,
      ids: ids.join(','),
      general_size_type: generalSizeType || undefined,
      size_values: sizeValues.length ? sizeValues.join(',') : undefined,
    },
    timeout: 60 * 1000,
  })
  return data
}

export async function getSizeTemplates(catId: number, siteId?: number) {
  const { data } = await http.get<{
    total: number
    group_id?: number | null
    list: ProductSizeTemplate[]
  }>('/store/products/size-templates', {
    // site_id 决定按哪个尺码组过滤（站点 100 → US 组），不传会拿到不能用的模板
    params: { cat_id: catId, site_id: siteId || undefined },
    timeout: 40 * 1000,
  })
  return data
}

export async function getSizeSpecConfig(catId: number) {
  const { data } = await http.get<ProductSizeSpecConfig>('/store/products/size-spec-config', {
    params: { cat_id: catId },
    timeout: 40 * 1000,
  })
  return data
}

export async function getCategoryHints() {
  const { data } = await http.get<ProductCategorySuggest>('/store/products/category/hints', {
    timeout: 40 * 1000,
  })
  return data
}

export async function getProductWarehouses(siteId?: number) {
  const { data } = await http.get<{
    total: number
    items: Array<{ warehouseId: string; warehouseName: string; siteIds: number[]; siteNames: string[] }>
  }>('/store/products/warehouses', {
    params: siteId ? { site_id: siteId } : undefined,
    timeout: 40 * 1000,
  })
  return data.items
}

export async function getCategoryChildren(parentCatId = 0) {
  const { data } = await http.get<ProductCategoryChildren>('/store/products/category/children', {
    params: { parent_cat_id: parentCatId },
    timeout: 40 * 1000,
  })
  return data
}

export async function getCategoryPath(catIds: number[]) {
  const { data } = await http.post<{ total: number; list: ProductCategoryPathInfo[] }>(
    '/store/products/category/path',
    { cat_ids: catIds },
    { timeout: 40 * 1000 },
  )
  return data
}

export async function getProductTemplate(catId: number, refresh = false) {
  const { data } = await http.get<ProductTemplateInfo>('/store/products/template', {
    params: { cat_id: catId, refresh },
    timeout: 40 * 1000,
  })
  return data
}

export async function describeProduct(catId: number, selected: Record<string, string | number>) {
  const { data } = await http.post<ProductDescribeResult>(
    '/store/products/describe',
    { cat_id: catId, selected },
    { timeout: 40 * 1000 },
  )
  return data
}

export async function getProductSites(refresh = false) {
  const { data } = await http.get<{ items: Array<Record<string, unknown>> }>('/store/products/sites', {
    params: { refresh },
    timeout: 40 * 1000,
  })
  return data.items
}

export async function getProductEnv(siteId?: number, refresh = false) {
  const { data } = await http.get<ProductStoreEnv>('/store/products/env', {
    params: { site_id: siteId, refresh },
    timeout: 40 * 1000,
  })
  return data
}

export async function getProductImages(params: {
  carousel?: boolean
  page_no?: number
  page_size?: number
  name?: string
  proportion?: string
  type?: number
  folder_id?: number
}) {
  const { data } = await http.get<{ total?: number; list?: ProductMaterialImage[] }>('/store/products/images', {
    params: {
      carousel: params.carousel ? true : undefined,
      page_no: params.page_no,
      page_size: params.page_size,
      name: params.name || undefined,
      proportion: params.proportion || undefined,
      type: params.type,
      folder_id: params.folder_id,
    },
    timeout: 50 * 1000,
  })
  return data
}

export async function previewProduct(form: ProductCreateForm) {
  const { data } = await http.post<ProductPreviewResult>('/store/products/preview', { form }, { timeout: 90 * 1000 })
  return data
}

export async function createProduct(form: ProductCreateForm, dryRun = true) {
  const { data } = await http.post<ProductCreateResult>(
    '/store/products/create',
    { form, dry_run: dryRun },
    { timeout: 200 * 1000 },
  )
  return data
}

export interface MaterialFolderNode {
  id: number
  name: string
  children: MaterialFolderNode[]
}

export interface ProductFormTemplateItem {
  id: number
  name: string
  note: string
  updated_at: string | null
  field_count: number
}

export async function listFormTemplates() {
  const { data } = await http.get<{ total: number; items: ProductFormTemplateItem[] }>(
    '/store/products/form-templates',
    { timeout: 30 * 1000 },
  )
  return data
}

export async function getFormTemplate(id: number) {
  const { data } = await http.get<{ id: number; name: string; note: string; values: Record<string, unknown> }>(
    `/store/products/form-templates/${id}`,
    { timeout: 30 * 1000 },
  )
  return data
}

export async function saveFormTemplate(name: string, note: string, form: unknown) {
  const { data } = await http.post<{ id: number; name: string; updated: boolean }>(
    '/store/products/form-templates',
    { name, note, form },
    { timeout: 30 * 1000 },
  )
  return data
}

export async function updateFormTemplate(
  id: number,
  payload: { name?: string; note?: string; form?: unknown },
) {
  const { data } = await http.patch<{ id: number; name: string; note: string; form_updated: boolean }>(
    `/store/products/form-templates/${id}`,
    payload,
    { timeout: 30 * 1000 },
  )
  return data
}

export async function deleteFormTemplate(id: number) {
  const { data } = await http.delete<{ ok: boolean }>(`/store/products/form-templates/${id}`, {
    timeout: 30 * 1000,
  })
  return data
}

export async function getMaterialFolders() {
  const { data } = await http.get<{ root: MaterialFolderNode | null }>('/store/products/folders', {
    timeout: 40 * 1000,
  })
  return data
}

export async function removeMaterial(imgIds: number[], videoIds: number[] = []) {
  const { data } = await http.post<{ ok: boolean; msg: string; count: number }>(
    '/store/products/material/remove',
    { img_ids: imgIds, video_ids: videoIds },
    { timeout: 60 * 1000 },
  )
  return data
}

export async function compressMaterial(urls: string[]) {
  const { data } = await http.post<{ compressMap: Record<string, string> }>(
    '/store/products/material/compress',
    { urls },
    { timeout: 120 * 1000 },
  )
  return data
}

export async function cropMaterial(url: string, cutConfig: { width: number; height: number; dx?: number; dy?: number }) {
  const { data } = await http.post<{ url: string; width: number; height: number; size: number }>(
    '/store/products/material/crop',
    { url, cut_config: cutConfig },
    { timeout: 60 * 1000 },
  )
  return data
}

export async function uploadProductVideo(contentBase64: string, fileName: string) {
  const { data } = await http.post<{
    url: string
    videoUrl: string
    coverUrl: string
    materialId: number | null
    vid: string
    width: number
    height: number
    split: boolean
    parts: number
  }>('/store/products/upload-video', { content_base64: contentBase64, file_name: fileName }, {
    timeout: 300 * 1000,
  })
  return data
}

/**
 * 素材图的同源代理地址。
 * 浏览器 canvas 画跨域图会被污染（toDataURL 抛 SecurityError），
 * 给 <img> 加 crossOrigin 又要求 CDN 带正确 CORS 头，缺一个整张图都加载不出来。
 * 裁剪器统一走这个代理，拿到的就是自家域名下的字节。
 */
export function imageProxyUrl(url: string): string {
  if (!url) return ''
  const base = http.defaults.baseURL || ''
  return `${base}/store/products/image-proxy?url=${encodeURIComponent(url)}`
}

/**
 * 批量上传图片。对齐官网 5 步流程：批量算 MD5 → 一次 queryByMd5 查重 → 分流 → 并发上传。
 * 返回 { uploaded, existList, failed }，其中 existList 是库里已有、可直接复用的素材。
 */
export async function uploadProductImages(
  files: Array<{ content_base64: string; file_name: string }>,
  concurrency = 4,
) {
  const { data } = await http.post<{
    uploaded: Array<{ md5: string; fileName: string; imgUrl: string; materialId: number }>
    existList: Array<{ md5: string; fileName: string; existId: number; existName: string }>
    failed: Array<{ md5: string; fileName: string; error: string }>
  }>('/store/products/upload-many', { files, concurrency }, { timeout: 600000 })
  return data
}

export async function uploadProductImage(
  contentBase64: string,
  fileName: string,
  crop?: { width: number; height: number },
) {
  const { data } = await http.post<{ imgUrl: string; materialId: number }>(
    '/store/products/upload',
    {
      content_base64: contentBase64,
      file_name: fileName,
      crop_width: crop?.width || 0,
      crop_height: crop?.height || 0,
    },
    { timeout: 150 * 1000 },
  )
  return data
}

export async function getProductBatchStatus() {
  const { data } = await http.get<ProductBatchState>('/store/products/batch')
  return data
}

export async function startProductBatch(items: Array<Record<string, unknown>>, dryRun = true) {
  const { data } = await http.post<ProductBatchState>(
    '/store/products/batch',
    { items, dry_run: dryRun },
    { timeout: 60 * 1000 },
  )
  return data
}

/** 清空已结束的批量任务记录（正在跑的不让清） */
/** 建品记录（操作记录页「商品创建」标签） */
export async function getProductLogs(params: {
  status?: string
  keyword?: string
  page?: number
  size?: number
}) {
  const { data } = await http.get<{
    items: Array<{
      id: number
      product_name: string
      status: string
      error: string
      product_id: number | null
      batch: boolean
      created_at: string
    }>
    total: number
    ok: number
    failed: number
    page: number
    size: number
  }>('/store/product-logs', { params })
  return data
}

export async function clearProductBatch() {
  const { data } = await http.delete<{ status: string }>('/store/products/batch')
  return data
}

export async function cancelProductBatch() {
  const { data } = await http.post<ProductBatchState>('/store/products/batch/cancel')
  return data
}

export async function getStoreAccounts() {
  const { data } = await http.get<{ items: StoreAccount[] }>('/store/accounts')
  return data.items
}

export async function addStoreAccount(payload: { account: string; password: string; label?: string }) {
  const { data } = await http.post<StoreAccount>('/store/accounts', payload)
  return data
}

export async function deleteStoreAccount(accountId: number) {
  const { data } = await http.delete<{ deleted: boolean }>(`/store/accounts/${accountId}`)
  return data
}

export async function getAdminUserStoreAccounts(userId: number, withPassword = false) {
  const { data } = await http.get<AdminUserStoreAccounts>(`/admin/users/${userId}/store-accounts`, {
    params: withPassword ? { with_password: true } : undefined,
  })
  return data
}

export async function getAdminUserStoreBinding(userId: number) {
  const { data } = await http.get<AdminUserStoreBinding>(`/admin/users/${userId}/store-binding`)
  return data
}

export async function getAdminUserStoreCredential(userId: number) {
  const { data } = await http.get<{ account: string; password: string; updated_at: string | null }>(
    `/admin/users/${userId}/store-credential`,
    { timeout: 20 * 1000 },
  )
  return data
}

export interface AdminStoreUserItem {
  user_id: number
  username: string
  display_name: string
  is_admin: boolean
  store_access: boolean
  template_count: number
  stats: { total_ok: number; today_ok: number; week_ok: number; failed: number }
  store: {
    account_masked: string
    status: string
    mall_name: string
    login_at: string | null
    expires_at: string | null
    last_seen_at: string | null
    remember: boolean
    last_error: string
  }
}

export async function getAdminStoreUsers() {
  const { data } = await http.get<{ items: AdminStoreUserItem[]; total: number }>('/admin/store-users')
  return data
}

export async function getAdminStoreUserTemplates(userId: number) {
  const { data } = await http.get<{ total: number; items: ProductFormTemplateItem[] }>(
    `/admin/store-users/${userId}/templates`,
  )
  return data
}

export async function deleteAdminStoreUserTemplate(userId: number, templateId: number) {
  const { data } = await http.delete<{ ok: boolean }>(
    `/admin/store-users/${userId}/templates/${templateId}`,
  )
  return data
}

export async function getAdminStoreSessions() {
  const { data } = await http.get<{ items: AdminStoreSession[] }>('/admin/store-sessions')
  return data.items
}

export async function revokeAdminStoreSession(userId: number) {
  const { data } = await http.delete<{ revoked: boolean }>(`/admin/store-sessions/${userId}`)
  return data
}

export async function getAdminStoreLogs(
  params: {
    limit?: number
    action?: string
    user_id?: number
    keyword?: string
    start?: string
    end?: string
  } = {},
) {
  const { data } = await http.get<{ items: StoreLoginLog[] }>('/admin/store-logs', { params })
  return data.items
}

export async function deleteAdminStoreLogs(ids: number[]) {
  const { data } = await http.delete<{ deleted: number }>('/admin/store-logs', { data: { ids } })
  return data
}

export async function getAdminKefuActions(
  params: { limit?: number; stage?: string; keyword?: string; start?: string; end?: string } = {},
) {
  const { data } = await http.get<{ items: StoreKefuAction[] }>('/admin/kefu-actions', { params })
  return data.items
}

export async function deleteAdminKefuActions(ids: string[]) {
  const { data } = await http.delete<{ deleted: number }>('/admin/kefu-actions', { data: { ids } })
  return data
}

export async function getStoreSites(force = false) {
  const { data } = await http.get<{ items: StoreSite[] }>('/store/sites', {
    params: force ? { force: 'true' } : undefined,
    timeout: 60 * 1000,
  })
  return data.items
}

export interface StoreGoodsQuery {
  page?: number
  page_size?: number
  site?: string
  keyword?: string
  /** name（商品名模糊）/ spu / skc / sku / extcode（SKC 货号） */
  search_type?: string
  /** 兼容旧字段：0 未发布 / 1 已加入站点 */
  site_status?: number
  /** 生命周期状态：9 待选品 / 10 待处理 / 12 已加入站点 / 13 待价格校验 */
  select_status?: number
  /** 时间类型：1 创建 / 4 价格确认 / 6 加入站点 / 7 下架 */
  time_type?: number
  time_begin?: number
  time_end?: number
  /** 逗号分隔的枚举列表 */
  price_review_status?: string
  sample_qc_status?: string
  todo_types?: string
  punish_status?: string
  limit_status?: string
  remove_status?: number
  force?: boolean
}

export async function getStoreGoods(params: StoreGoodsQuery = {}) {
  // 一次一页（服务端筛选）：平台连续 8~10 次请求/分钟会 40001
  const { data } = await http.get<StoreGoodsPage>('/store/goods', { params, timeout: 60 * 1000 })
  return data
}

export async function getStoreGoodsFilters() {
  const { data } = await http.get<StoreGoodsFilters>('/store/goods/filters', { timeout: 40 * 1000 })
  return data
}

export async function getProductLifecycle(productId: string) {
  const { data } = await http.get<StoreGoodsLifecycle>(`/store/goods/${productId}/lifecycle`, {
    timeout: 60 * 1000,
  })
  return data
}

export async function getStoreGoodsDetail(productId: string) {
  const { data } = await http.get<StoreGoodsDetail>(`/store/goods/${productId}`, { timeout: 60 * 1000 })
  return data
}

// ==================== 客服自助工具（只读） ====================

export async function getStoreKefuTools(force = false) {
  const { data } = await http.get<{ items: StoreKefuTool[] }>('/store/kefu/tools', {
    params: force ? { force: 'true' } : undefined,
    timeout: 45 * 1000,
  })
  return data.items
}

export async function getStoreKefuCard(toolId?: string, maxPages = 10) {
  // 卡片会被聊天记录挤出最近 50 条，服务端会按 toolId 精确找并自动向前翻页
  const { data } = await http.get<StoreKefuCard>('/store/kefu/card', {
    params: { tool_id: toolId || undefined, max_pages: maxPages },
    timeout: 90 * 1000,
  })
  return data
}

export async function getStoreKefuCards(maxPages = 10) {
  const { data } = await http.get<{ items: Array<{ tool_id: string; msg_id: string; option_title: string | null }> }>(
    '/store/kefu/cards',
    { params: { max_pages: maxPages }, timeout: 90 * 1000 },
  )
  return data.items
}

export async function getStoreKefuMessages(limit = 50) {
  const { data } = await http.get<{ total: number; items: StoreKefuMessage[]; limit: number }>(
    '/store/kefu/messages',
    { params: { limit }, timeout: 45 * 1000 },
  )
  return data
}

export async function queryStoreKefuProduct(payload: { type: string; id: string; tool_id?: string }) {
  const { data } = await http.post<StoreKefuQueryResult>('/store/kefu/query', payload, { timeout: 45 * 1000 })
  return data
}

// ==================== 客服写操作（预览 → 确认 → 回执） ====================

export async function createStoreKefuAction(payload: StoreKefuActionPayload) {
  // 创建预览要在服务端完成「查商品 + 拦截检查」，给足超时
  const { data } = await http.post<StoreKefuAction>('/store/kefu/actions', payload, { timeout: 90 * 1000 })
  return data
}

export async function confirmStoreKefuAction(actionId: string) {
  const { data } = await http.post<StoreKefuAction>(`/store/kefu/actions/${actionId}/confirm`, undefined, {
    timeout: 90 * 1000,
  })
  return data
}

export async function getStoreKefuActions(limit = 30, stage?: string) {
  const { data } = await http.get<{ items: StoreKefuAction[] }>('/store/kefu/actions', {
    params: { limit, stage: stage || undefined },
  })
  return data.items
}

export async function getStoreKefuAction(actionId: string) {
  const { data } = await http.get<StoreKefuAction>(`/store/kefu/actions/${actionId}`)
  return data
}

export async function fetchStoreKefuReply(actionId: string) {
  const { data } = await http.post<StoreKefuAction>(`/store/kefu/actions/${actionId}/reply`, undefined, {
    timeout: 45 * 1000,
  })
  return data
}

// ==================== 客服批量执行 ====================

export async function queryStoreKefuProductBatch(payload: { type: string; ids: string; tool_id?: string }) {
  // 串行查询，50 个编号可能要十几秒
  const { data } = await http.post<StoreKefuQueryBatchResult>('/store/kefu/query-batch', payload, {
    timeout: 150 * 1000,
  })
  return data
}

export async function createStoreKefuBatch(payload: StoreKefuBatchPayload) {
  const { data } = await http.post<StoreKefuBatchView>('/store/kefu/batches', payload, { timeout: 60 * 1000 })
  return data
}

export async function getStoreKefuBatch(batchId: string) {
  const { data } = await http.get<StoreKefuBatchView>(`/store/kefu/batches/${batchId}`)
  return data
}

export async function cancelStoreKefuBatch(batchId: string) {
  const { data } = await http.post<StoreKefuBatchView>(`/store/kefu/batches/${batchId}/cancel`)
  return data
}

export async function login(username: string, password: string) {
  const { data } = await http.post<User>('/auth/login', { username, password })
  return data
}

export async function register(username: string, password: string, displayName: string) {
  const { data } = await http.post<{ message: string }>('/auth/register', { username, password, display_name: displayName })
  return data
}

export async function logout() {
  await http.post('/auth/logout')
}

export async function getStatus() {
  const { data } = await http.get<{
    version: string
    inventory: InventoryStatus
    headcost_enabled?: boolean
    half_headcost_count: number
    tasks: TaskItem[]
    /** 用户端顶栏是否显示所属公司（系统设置开关） */
    show_company_badge?: boolean
  }>('/status')
  return data
}

export async function getRegions() {
  const { data } = await http.get<{ items: RegionSummary[] }>('/regions')
  return data.items
}

export async function getRegionSettings(code: string) {
  const { data } = await http.get<RegionProfile>(`/regions/${encodeURIComponent(code)}/settings`)
  return data
}

export async function createTask(form: FormData, regionCode: string) {
  form.append('region_code', regionCode)
  const { data } = await uploadHttp.post<TaskItem>('/tasks', form)
  return data
}

export async function getTask(id: string) {
  const { data } = await http.get<TaskItem>(`/tasks/${id}`)
  return data
}

export async function getTasks(limit = 50) {
  const { data } = await http.get<{ items: TaskItem[] }>('/tasks', { params: { limit } })
  return data.items
}

export async function getMyActivityTasks(limit = 50) {
  const { data } = await http.get<{ items: ActivityTaskItem[] }>('/activities', { params: { limit } })
  return data.items
}

export async function deleteTask(id: string) {
  await http.delete(`/tasks/${encodeURIComponent(id)}`)
}

export function downloadUrl(id: string) {
  return `/api/tasks/${id}/download`
}

export async function querySkus(skus: string[]) {
  const { data } = await http.post<{ total: number; found: number; items: SkuResult[] }>(
    '/skus/query',
    { skus },
  )
  return data
}

export async function getInventory() {
  const { data } = await http.get<InventoryStatus>('/inventory')
  return data
}

export interface InventoryItemFilters {
  query?: string
  filters?: TableFilterCondition[]
  filterMatch?: 'all' | 'any'
  setType?: string
  sourceSheet?: string
  priceMin?: number | null
  priceMax?: number | null
  rowMin?: number | null
  rowMax?: number | null
  supplier?: string
  shipFrom?: string
  productStatus?: string
  germanyCostMin?: number | null
  germanyCostMax?: number | null
  ukCostMin?: number | null
  ukCostMax?: number | null
}

export interface InventoryFilterOptions {
  suppliers: string[]
  shipFrom: string[]
  productStatuses: string[]
  sourceSheets: string[]
}

function inventoryFilterParams(filters: InventoryItemFilters) {
  return {
    query: filters.query ?? '',
    filters: filters.filters?.length ? JSON.stringify(filters.filters) : '',
    filter_match: filters.filterMatch ?? 'all',
    set_type: filters.setType ?? '',
    source_sheet: filters.sourceSheet ?? '',
    price_min: filters.priceMin ?? undefined,
    price_max: filters.priceMax ?? undefined,
    row_min: filters.rowMin ?? undefined,
    row_max: filters.rowMax ?? undefined,
    supplier: filters.supplier ?? '',
    ship_from: filters.shipFrom ?? '',
    product_status: filters.productStatus ?? '',
    germany_cost_min: filters.germanyCostMin ?? undefined,
    germany_cost_max: filters.germanyCostMax ?? undefined,
    uk_cost_min: filters.ukCostMin ?? undefined,
    uk_cost_max: filters.ukCostMax ?? undefined,
  }
}

export async function getInventoryItems(filters: InventoryItemFilters = {}, page = 1, pageSize = 10) {
  const { data } = await http.get<{ total: number; items: SkuResult[] }>('/inventory/items', {
    params: { ...inventoryFilterParams(filters), page, page_size: pageSize },
  })
  return data
}

export async function getInventoryFilterOptions(): Promise<InventoryFilterOptions> {
  const { data } = await http.get<{
    suppliers?: string[]
    ship_from?: string[]
    product_statuses?: string[]
    source_sheets?: string[]
  }>('/inventory/filter-options')
  return {
    suppliers: data.suppliers ?? [],
    shipFrom: data.ship_from ?? [],
    productStatuses: data.product_statuses ?? [],
    sourceSheets: data.source_sheets ?? [],
  }
}

export async function previewInventory(file: File) {
  const form = new FormData()
  form.append('file', file)
  const { data } = await uploadHttp.post<InventoryPreview & { message: string }>('/inventory/preview', form)
  return data
}

export async function getPendingInventory() {
  const { data } = await uploadHttp.get<{ pending: InventoryPreview | null; inventory_enabled?: boolean }>('/inventory/pending')
  return data
}

export async function applyPendingInventory(keepSkus: string[], skipSkus: string[]) {
  const { data } = await uploadHttp.post<InventoryStatus & { message: string; sku_count: number; kept: number; skipped: number }>('/inventory/pending/apply', { keep_skus: keepSkus, skip_skus: skipSkus })
  return data
}

export async function discardPendingInventory() {
  const { data } = await uploadHttp.post<{ message: string; discarded: boolean }>('/inventory/pending/discard')
  return data
}

export async function uploadInventory(file: File) {
  const form = new FormData()
  form.append('file', file)
  const { data } = await uploadHttp.post<InventoryStatus & { message: string }>('/inventory', form)
  return data
}

export async function rebuildInventory() {
  const { data } = await uploadHttp.post<InventoryStatus & { message: string }>('/inventory/rebuild')
  return data
}

export async function getAdminInventory() {
  const { data } = await http.get<InventoryStatus>('/admin/inventory')
  return data
}

export async function getAdminInventoryItems(filters: InventoryItemFilters = {}, page = 1, pageSize = 10) {
  const { data } = await http.get<{ total: number; items: SkuResult[] }>('/admin/inventory/items', {
    params: { ...inventoryFilterParams(filters), page, page_size: pageSize },
  })
  return data
}

export async function createInventoryItem(payload: { sku: string; price: number | null; set_type: string; manual_combo?: boolean }) {
  const { data } = await http.post<{ item: SkuResult }>('/admin/inventory/items', payload)
  return data.item
}

export async function updateInventoryItem(oldSku: string, payload: { sku: string; price: number | null; set_type: string; manual_combo?: boolean }) {
  const { data } = await http.put<{ item: SkuResult }>(`/admin/inventory/items/${encodeURIComponent(oldSku)}`, payload)
  return data.item
}

export async function deleteInventoryItem(sku: string) {
  const { data } = await http.delete<InventoryStatus & { message: string; sku: string }>(`/admin/inventory/items/${encodeURIComponent(sku)}`)
  return data
}

export async function getHalfHeadcost(query = '', page = 1, pageSize = 10) {
  const { data } = await http.get<{ total: number; items: HalfHeadcostItem[] }>('/half-headcost', { params: { query, page, page_size: pageSize } })
  return data
}

export async function importHalfHeadcost(file: File) {
  const form = new FormData()
  form.append('file', file)
  const { data } = await uploadHttp.post<{ message: string; incoming: number; added: number; total: number }>('/half-headcost/import', form)
  return data
}

export async function deleteHalfHeadcost(sku: string) {
  await http.delete(`/half-headcost/${encodeURIComponent(sku)}`)
}

export async function createHalfHeadcost(payload: { sku: string; set_type: string }) {
  const { data } = await http.post<{ message: string; item: HalfHeadcostItem }>('/admin/half-headcost', payload)
  return data
}

export async function updateHalfHeadcost(sku: string, payload: { set_type: string }) {
  const { data } = await http.put<{ message: string; item: HalfHeadcostItem }>(`/admin/half-headcost/${encodeURIComponent(sku)}`, payload)
  return data
}

export async function getWeightHeadcost(query = '', page = 1, pageSize = 10) {
  const { data } = await http.get<{ total: number; items: WeightHeadcostItem[] }>('/weight-headcost', { params: { query, page, page_size: pageSize } })
  return data
}

export async function importWeightHeadcost(file: File) {
  const form = new FormData()
  form.append('file', file)
  const { data } = await uploadHttp.post<{ message: string; incoming: number; added: number; updated: number; total: number }>('/weight-headcost/import', form)
  return data
}

export async function deleteWeightHeadcost(sku: string) {
  await http.delete(`/weight-headcost/${encodeURIComponent(sku)}`)
}

export async function createWeightHeadcost(payload: { sku: string; weight_g: number }) {
  const { data } = await http.post<{ message: string; item: WeightHeadcostItem }>('/admin/weight-headcost', payload)
  return data
}

export async function updateWeightHeadcost(sku: string, payload: { weight_g: number }) {
  const { data } = await http.put<{ message: string; item: WeightHeadcostItem }>(`/admin/weight-headcost/${encodeURIComponent(sku)}`, payload)
  return data
}

export interface ActivityPreviewQuery {
  page?: number
  pageSize?: number
  resultFilter?: ActivitySkuPreviewItem['result'] | null
  siteFilter?: string | null
}

export interface ActivityCostProfitRange {
  min: number
  max?: number | null
}

export async function previewActivitySkuRules(
  file: File,
  rules: ActivitySkuRules | undefined,
  regionCode: string,
  idProfitRules?: ActivityIdProfitRule[],
  query: ActivityPreviewQuery = {},
  costProfit?: ActivityCostProfitRange,
) {
  const form = new FormData()
  form.append('file', file)
  if (rules) form.append('skc_rules', JSON.stringify(rules))
  if (idProfitRules) form.append('id_profit_rules', JSON.stringify(idProfitRules))
  if (costProfit) {
    form.append('cost_profit_percent_min', String(costProfit.min))
    if (costProfit.max !== null && costProfit.max !== undefined) {
      form.append('cost_profit_percent_max', String(costProfit.max))
    }
  }
  form.append('region_code', regionCode)
  form.append('page', String(query.page ?? 1))
  if (query.pageSize) form.append('page_size', String(query.pageSize))
  if (query.resultFilter) form.append('result_filter', query.resultFilter)
  if (query.siteFilter) form.append('site_filter', query.siteFilter)
  const { data } = await uploadHttp.post<ActivitySkuPreview>('/activities/preview', form)
  return data
}

export interface ActivityDropSelection {
  /** 要删除所有行的「无法识别」SKC 原文 */
  skcs?: string[]
  /** true 表示删除全部无法识别 SKC 的行（预览列表被截断或用户选择全删时使用） */
  all?: boolean
  /** 用户主动取消删除时传 false，避免后端按默认删除执行 */
  keep?: boolean
}

export async function processBulkActivity(file: File, regionCode: string, upliftLimit?: number, rules?: ActivitySkuRules, idProfitRules?: ActivityIdProfitRule[], drop?: ActivityDropSelection, costProfit?: ActivityCostProfitRange) {
  const form = new FormData()
  form.append('file', file)
  form.append('region_code', regionCode)
  if (upliftLimit !== undefined) form.append('uplift_limit', String(upliftLimit))
  if (rules) form.append('skc_rules', JSON.stringify(rules))
  if (idProfitRules) form.append('id_profit_rules', JSON.stringify(idProfitRules))
  if (costProfit) {
    form.append('cost_profit_percent_min', String(costProfit.min))
    if (costProfit.max !== null && costProfit.max !== undefined) {
      form.append('cost_profit_percent_max', String(costProfit.max))
    }
  }
  // 默认删除全部无法识别行；用户主动选择保留时才显式传 false
  if (drop?.keep) form.append('drop_all_unrecognized', 'false')
  else if (drop?.all) form.append('drop_all_unrecognized', 'true')
  else if (drop?.skcs?.length) form.append('drop_unrecognized_skcs', JSON.stringify(drop.skcs))
  const { data } = await uploadHttp.post<ActivityTaskItem & Pick<BulkActivityResult, 'download_url'>>('/activities/bulk', form)
  return data
}

export async function getActivityTasks(limit = 50) {
  const { data } = await http.get<{ items: ActivityTaskItem[] }>('/activities', { params: { limit } })
  return data.items
}

export async function getActivityTask(id: string) {
  const { data } = await http.get<ActivityTaskItem>(`/activities/${encodeURIComponent(id)}`)
  return data
}

export async function deleteActivityTask(id: string) {
  await http.delete(`/activities/${encodeURIComponent(id)}`)
}

export async function getAdminTasks(limit = 100) {
  const { data } = await http.get<{ items: TaskItem[] }>('/admin/tasks', { params: { limit } })
  return data.items
}

export async function getAdminActivityTasks(limit = 100) {
  const { data } = await http.get<{ items: ActivityTaskItem[] }>('/admin/activity-tasks', { params: { limit } })
  return data.items
}

export async function deleteAdminTask(id: string) {
  await http.delete(`/admin/tasks/${encodeURIComponent(id)}`)
}

export async function deleteAdminActivityTask(id: string) {
  await http.delete(`/admin/activity-tasks/${encodeURIComponent(id)}`)
}

export function adminDownloadUrl(id: string) {
  return `/api/admin/tasks/${encodeURIComponent(id)}/download`
}

export function adminActivityDownloadUrl(jobId: string) {
  return `/api/admin/activity-tasks/${encodeURIComponent(jobId)}/download`
}

export function activityDownloadUrl(jobId: string) {
  return `/api/activities/${encodeURIComponent(jobId)}/download`
}

export async function getAdminUsers() {
  const { data } = await http.get<{ items: User[] }>('/admin/users')
  return data.items
}

/** 权限面板的模块 / 模板元数据（后端单一来源，新增模块不用改前端） */
export async function getPermissionCatalog() {
  const { data } = await http.get<PermissionCatalog>('/permissions')
  return data
}

export interface PermissionGroupSnapshot {
  modules: string[]
  store_modules: string[]
  admin_modules: string[]
}

export interface PermissionGroup {
  id: number
  name: string
  description: string
  permissions: PermissionGroupSnapshot
  created_by: number | null
  created_at: string | null
  updated_at: string | null
}

export async function getPermissionGroups() {
  const { data } = await http.get<{ items: PermissionGroup[] }>('/admin/permission-groups')
  return data.items
}

export async function createPermissionGroup(payload: { name: string; description: string; permissions: PermissionGroupSnapshot }) {
  const { data } = await http.post<PermissionGroup>('/admin/permission-groups', payload)
  return data
}

export async function updatePermissionGroup(id: number, payload: { name: string; description: string; permissions: PermissionGroupSnapshot }) {
  const { data } = await http.put<PermissionGroup>(`/admin/permission-groups/${id}`, payload)
  return data
}

export async function deletePermissionGroup(id: number) {
  const { data } = await http.delete<{ deleted: boolean; id: number }>(`/admin/permission-groups/${id}`)
  return data
}

export type AdminUserStatusAction = 'approve' | 'enable' | 'disable'

export async function updateUserStatus(id: number, status: AdminUserStatusAction, companyId?: number | null, permissionGroupId?: number | null) {
  // 审核通过时可同时指定归属公司与权限组；不传权限组则沿用原行为。
  const body = status === 'approve' && (companyId || permissionGroupId)
    ? { ...(companyId ? { company_id: companyId } : {}), ...(permissionGroupId ? { permission_group_id: permissionGroupId } : {}) }
    : undefined
  const { data } = await http.post<User>(`/admin/users/${id}/${status}`, body)
  return data
}

export interface AdminUserPermissionPayload {
  /** 空数组 = 显式关掉全部（服务端写哨兵，不会退回默认） */
  modules?: string[]
  store_modules?: string[]
  /** 后台管理权限：空数组 = 没有任何后台权限；`['*']` = 全部可下放模块 */
  admin_modules?: string[]
  /** 所属公司（数据域）；不传 = 不改 */
  company_id?: number
}

export interface Company {
  id: number
  code: string
  name: string
  status: 'active' | 'disabled'
  business_profile: 'set_based' | 'no_set' | 'custom_set' | null
  business_set_types: number[]
  /** 新账号默认归属的公司（同一时间只有一家） */
  is_default: boolean
  /** 升级锚点（code=default）：仅用于内部定位，界面不再单独标注 */
  is_anchor: boolean
  note: string
  /** 该公司下的用户数（后端统计，用于删除前提示） */
  user_count: number
  region_count?: number
  primary_region?: {
    id: number
    code: string
    name: string
    enabled: boolean
    enabled_modules: Array<'orders' | 'activities'>
  } | null
  /** 该公司名下的业务数据量；有任何一项就不能停用/删除 */
  data_summary?: {
    regions: number
    inventory_items: number
    tasks: number
    activity_jobs: number
    half_headcost: number
    weight_headcost: number
  }
  created_at?: string | null
}

export async function getCompanies() {
  const { data } = await http.get<{ items: Company[] }>('/admin/companies')
  return data.items
}

export async function createCompany(payload: { code: string; name: string; note?: string }) {
  const { data } = await http.post<Company>('/admin/companies', payload)
  return data
}

export async function updateCompany(
  id: number,
  payload: { code?: string; name?: string; status?: 'active' | 'disabled'; note?: string; is_default?: boolean },
) {
  const { data } = await http.patch<Company>(`/admin/companies/${id}`, payload)
  return data
}

export async function deleteCompany(id: number) {
  const { data } = await http.delete<{ message: string }>(`/admin/companies/${id}`)
  return data
}

export interface CompanyBusinessProfile {
  company_id: number
  profile: 'set_based' | 'no_set' | 'custom_set'
  profile_label: string
  set_types: number[]
  order_types: string[]
  set_keys: number[]
}

export async function getCompanyBusinessProfile(companyId?: number) {
  const { data } = await http.get<CompanyBusinessProfile>('/admin/company-business-profile', { params: companyId ? { company_id: companyId } : undefined })
  return data
}

export async function updateCompanyBusinessProfile(profile: CompanyBusinessProfile['profile'], set_types: number[] = [], companyId?: number) {
  const { data } = await http.put<CompanyBusinessProfile>('/admin/company-business-profile', { profile, set_types }, { params: companyId ? { company_id: companyId } : undefined })
  return data
}

export async function updateAdminUser(
  id: number,
  payload: { username?: string; display_name?: string; note?: string; password?: string; store_access?: boolean } & AdminUserPermissionPayload,
) {
  const { data } = await http.patch<User>(`/admin/users/${id}`, payload)
  return data
}

export async function bulkUpdateAdminUsers(
  payload: {
    user_ids: number[]
    permission_group_id?: number
    display_name?: string
    note?: string
    status?: 'approved' | 'rejected'
    store_access?: boolean
  } & AdminUserPermissionPayload,
) {
  const { data } = await http.patch<{ items: User[]; updated: number; store_sessions_revoked?: number }>('/admin/users/bulk', payload)
  return data
}

export async function bulkDeleteAdminUsers(userIds: number[]) {
  const { data } = await http.post<{ deleted_ids: number[]; deleted: number }>('/admin/users/bulk-delete', { user_ids: userIds })
  return data
}

export async function deleteAdminUser(id: number) {
  await http.delete(`/admin/users/${id}`)
}

export async function getAdminSettings(regionCode?: string) {
  const { data } = await http.get<AppSettings>('/admin/settings', { params: { region_code: regionCode } })
  return data
}

export async function getSettings(regionCode?: string) {
  const { data } = await http.get<AppSettings>('/settings', { params: { region_code: regionCode } })
  return data
}

export async function saveAdminSettings(settings: AppSettings, regionCode?: string) {
  const { data } = await http.put<AppSettings>('/admin/settings', settings, { params: { region_code: regionCode } })
  return data
}

export async function getAdminActivitySkuRules() {
  const { data } = await http.get<ActivitySkuRules>('/admin/activity-settings/skc-rules')
  return data
}

export async function saveAdminActivitySkuRules(rules: ActivitySkuRules) {
  const { data } = await http.put<ActivitySkuRules>('/admin/activity-settings/skc-rules', rules)
  return data
}

export async function getAdminRegions() {
  const { data } = await http.get<{ items: RegionSummary[] }>('/admin/regions')
  return data.items
}

export async function getAdminRegion(code: string) {
  const { data } = await http.get<RegionProfile>(`/admin/regions/${encodeURIComponent(code)}`)
  return data
}

export async function createAdminRegion(payload: Pick<RegionSummary, 'code' | 'name' | 'currency' | 'sort_order'> & { copy_from?: string; enabled_modules?: RegionSummary['enabled_modules'] }) {
  const { data } = await http.post<RegionProfile>('/admin/regions', payload)
  return data
}

export async function saveAdminRegion(code: string, profile: RegionProfile) {
  const { data } = await http.put<RegionProfile>(`/admin/regions/${encodeURIComponent(code)}`, profile)
  return data
}

export async function deleteAdminRegion(code: string) {
  await http.delete(`/admin/regions/${encodeURIComponent(code)}`)
}

export async function getAdminSystemSettings() {
  const { data } = await http.get<SystemSettingsInfo>('/admin/system-settings')
  return data
}

export async function saveAdminSystemSettings(settings: SystemSettings) {
  const { data } = await http.put<{ settings: SystemSettings; pools: SystemSettingsInfo['pools']; feishu_sync?: SystemSettingsInfo['feishu_sync'] }>('/admin/system-settings', settings)
  return data
}

export async function getAdminFeishuSettings() {
  const { data } = await http.get<FeishuSettingsInfo>('/admin/feishu-settings')
  return data
}

export async function saveAdminFeishuSettings(payload: FeishuSettingsPayload) {
  const { data } = await http.put<FeishuSettingsInfo>('/admin/feishu-settings', payload)
  return data
}

export async function getAdminFeishuColumns() {
  const { data } = await http.get<FeishuColumnOrderInfo>('/admin/feishu-columns')
  return data
}

export async function saveAdminFeishuColumns(columns: string[]) {
  const { data } = await http.put<FeishuColumnOrderInfo>('/admin/feishu-columns', { columns })
  return data
}

export async function saveAdminFeishuColumnWidths(widths: Record<string, number>) {
  const { data } = await http.put<FeishuColumnWidthsPayload>('/admin/feishu-column-widths', { widths })
  return data
}

export async function getFeishuTables() {
  const { data } = await http.get<{ tables: FeishuTableSource[] }>('/feishu-tables')
  return data.tables
}

export async function getFeishuTableRecords(sourceId: number, params: { query?: string; filters?: TableFilterCondition[]; filterMatch?: 'all' | 'any'; page?: number; page_size?: number } = {}) {
  const { data } = await http.get<FeishuTableRecordsResponse>(`/feishu-tables/${sourceId}/records`, {
    params: {
      query: params.query || '',
      filters: params.filters?.length ? JSON.stringify(params.filters) : '',
      filter_match: params.filterMatch ?? 'all',
      page: params.page || 1,
      page_size: params.page_size || 10,
    },
  })
  return data
}

export async function getFeishuTableColumnValues(sourceId: number, column: string) {
  const { data } = await http.get<{ column: string; values: string[] }>(
    `/feishu-tables/${sourceId}/column-values`,
    { params: { column } },
  )
  return data.values
}

export async function getAdminFeishuTables() {
  const { data } = await http.get<{ tables: FeishuTableSource[] }>('/admin/feishu-tables')
  return data.tables
}

export async function createAdminFeishuTable(payload: { name: string; wiki_url: string; enabled?: boolean; use_view?: boolean }) {
  const { data } = await http.post<{ table: FeishuTableSource }>('/admin/feishu-tables', payload)
  return data.table
}

export async function updateAdminFeishuTable(sourceId: number, payload: { name: string; wiki_url: string; enabled?: boolean | null; use_view?: boolean | null }) {
  const { data } = await http.put<{ table: FeishuTableSource }>(`/admin/feishu-tables/${sourceId}`, payload)
  return data.table
}

export async function deleteAdminFeishuTable(sourceId: number) {
  const { data } = await http.delete<{ ok: boolean }>(`/admin/feishu-tables/${sourceId}`)
  return data
}

export async function syncAdminFeishuTable(sourceId: number) {
  const { data } = await http.post<{ table: FeishuTableSource }>(
    `/admin/feishu-tables/${sourceId}/sync`,
    null,
    { timeout: 10 * 60 * 1000 },
  )
  return data.table
}

export async function startAdminFeishuTableSync(sourceId: number) {
  const { data } = await http.post<{ table: FeishuTableSource; started: boolean }>(
    `/admin/feishu-tables/${sourceId}/sync`,
    null,
    { params: { background: true }, timeout: 15 * 1000 },
  )
  return data
}

export async function getAdminFeishuTableColumnSettings(sourceId: number) {
  const { data } = await http.get<{ columns: string[]; widths: Record<string, number> }>(
    `/admin/feishu-tables/${sourceId}/column-settings`,
  )
  return data
}

export async function saveAdminFeishuTableColumns(sourceId: number, columns: string[]) {
  const { data } = await http.put<{ columns: string[] }>(
    `/admin/feishu-tables/${sourceId}/columns`,
    { columns },
  )
  return data.columns
}

export async function saveAdminFeishuTableColumnWidths(sourceId: number, widths: Record<string, number>) {
  const { data } = await http.put<{ widths: Record<string, number> }>(
    `/admin/feishu-tables/${sourceId}/column-widths`,
    { widths },
  )
  return data.widths
}

export async function getAdminAuditLogs(params: {
  page: number
  page_size: number
  action?: string
  keyword?: string
  start?: string
  end?: string
}) {
  const { data } = await http.get<AuditLogPage>('/admin/audit-logs', { params })
  return data
}

export async function deleteAdminAuditLogs(ids: number[]) {
  const { data } = await http.delete<{ deleted: number }>('/admin/audit-logs', { data: { ids } })
  return data
}

export async function getAdminMonitoring() {
  const { data } = await http.get<MonitoringSnapshot>('/admin/monitoring')
  return data
}

export async function runAdminCleanup() {
  const { data } = await http.post<CleanupResult>('/admin/maintenance/cleanup')
  return data
}

export async function runAdminPurge() {
  const { data } = await http.post<CleanupResult>('/admin/maintenance/purge')
  return data
}

// 一键热更新：边车状态查询含 git fetch + docker inspect，可能超过默认 15s，单独放宽超时
const UPDATE_STATUS_TIMEOUT = 60 * 1000

export async function getAdminUpdateStatus() {
  const { data } = await http.get<UpdateStatusResponse>('/admin/update/status', { timeout: UPDATE_STATUS_TIMEOUT })
  return data
}

export async function getAdminUpdateJob(since: number) {
  const { data } = await http.get<UpdateJobResponse>('/admin/update/job', { params: { since }, timeout: UPDATE_STATUS_TIMEOUT })
  return data
}

export async function runAdminUpdate() {
  const { data } = await http.post<UpdateStartResponse>('/admin/update')
  return data
}

export async function rollbackAdminUpdate() {
  const { data } = await http.post<UpdateStartResponse>('/admin/update/rollback')
  return data
}

// 当前版本号与更新日志（管理员接口）
export async function getVersion() {
  const { data } = await http.get<VersionInfo>('/version')
  return data
}

// ==================== 工具箱 ====================

export interface ToolCard {
  code: string
  name: string
  default_name?: string
  title_customized?: boolean
  desc: string
  category: string
  icon: string
  has_config: boolean
  has_runtime_settings?: boolean
  path: string
  /** 该工具需要的权限 key（如 tool_eu_pricing）；没有就不显示卡片 */
  module?: string
  keywords?: string
  /** 该公司保存过的参数版本；0 = 用默认值 */
  config_version: number
  config_customized: boolean
  updated_at: string | null
}

export interface ToolList {

  items: ToolCard[]
}

export interface EuPricingRow {
  key: string
  label: string
  countries: string[]
  colors: string[]
  not_served: boolean
  /** 第 0 档德国基准行：价差与加价恒为 0 */
  baseline?: boolean
  basic: number | null
  per_kg: number | null
  dest_cost: number | null
  spread_eur: number | null
  spread_rmb: number | null
  half_eur: number | null
  half_usd: number | null
  half_rmb: number | null
  self_eur: number | null
  self_usd: number | null
  local_half_eur: number | null
}

export interface EuPricingResult {
  weight: number
  billable_kg: number
  german_reference: number
  german_cost: { dhl: number; inbound: number; outbound: number; total: number; rmb: number; usd: number }
  rates: { discount: number; profit_rate: number; commission_rate: number; tax_rate: number; german_ref_rule: string }
  rows: EuPricingRow[]
  notes: string[]
  config_version?: number
  config_customized?: boolean
}

export async function getTools() {
  const { data } = await http.get<ToolList>('/tools')
  return data
}

export async function getToolDetail(code: string) {
  const { data } = await http.get<{ tool: ToolCard; config: Record<string, unknown>; meta: { version: number; customized: boolean; updated_at: string | null } }>(
    `/tools/${encodeURIComponent(code)}`,
  )
  return data
}

export async function calcEuPricing(weight: number) {
  const { data } = await http.get<EuPricingResult>('/tools/eu-pricing/calc', { params: { weight } })
  return data
}

export interface PdfToolDownload {
  blob: Blob
  filename: string
}

function filenameFromDisposition(disposition: string | undefined, fallback: string) {
  const encoded = disposition?.match(/filename\*=UTF-8''([^;]+)/i)?.[1]?.trim()
  if (encoded) {
    try {
      return decodeURIComponent(encoded)
    } catch {
      return fallback
    }
  }
  return disposition?.match(/filename="([^"]+)"/i)?.[1] || fallback
}

async function postPdfToolForm(path: string, form: FormData, fallbackFilename: string): Promise<PdfToolDownload> {
  try {
    const response = await uploadHttp.post<Blob>(path, form, { responseType: 'blob' })
    return {
      blob: response.data,
      filename: filenameFromDisposition(response.headers['content-disposition'], fallbackFilename),
    }
  } catch (error) {
    if (axios.isAxiosError(error) && error.response?.data instanceof Blob) {
      const text = await error.response.data.text()
      let detail: unknown = text
      try {
        detail = (JSON.parse(text) as { detail?: unknown }).detail ?? text
      } catch {
        detail = text
      }
      const message = typeof detail === 'string'
        ? detail
        : detail && typeof detail === 'object' && 'message' in detail
          ? String(detail.message)
          : ''
      if (message) throw new Error(message)
    }
    throw error
  }
}

async function postPdfToolJob(
  mode: PdfToolJob['mode'],
  form: FormData,
): Promise<PdfToolJob> {
  try {
    const { data } = await uploadHttp.post<PdfToolJob>(
      `/tools/pdf-tools/jobs/${mode}`,
      form,
    )
    return data
  } catch (error) {
    if (axios.isAxiosError(error) && error.response?.data && typeof error.response.data === 'object') {
      const detail = (error.response.data as { detail?: unknown }).detail
      if (typeof detail === 'string') throw new Error(detail)
    }
    throw error
  }
}

export function convertPdfToWord(file: File) {
  const form = new FormData()
  form.append('file', file)
  return postPdfToolJob('pdf-to-word', form)
}

export function convertWordToPdf(file: File) {
  const form = new FormData()
  form.append('file', file)
  return postPdfToolJob('word-to-pdf', form)
}

export function convertImagesToPdf(files: File[]) {
  const form = new FormData()
  files.forEach((file) => form.append('files', file))
  return postPdfToolJob('images-to-pdf', form)
}

export interface PdfToolJob {
  id: string
  mode: 'pdf-to-word' | 'word-to-pdf' | 'images-to-pdf'
  status: 'queued' | 'running' | 'completed' | 'failed'
  message: string
  created_at: string
  started_at: string | null
  finished_at: string | null
  filename: string | null
  error: string | null
  download_ready: boolean
}

export async function getPdfToolJob(jobId: string) {
  const { data } = await http.get<PdfToolJob>(`/tools/pdf-tools/jobs/${encodeURIComponent(jobId)}`)
  return data
}

export function getPdfToolJobResultUrl(jobId: string) {
  return `/api/tools/pdf-tools/jobs/${encodeURIComponent(jobId)}/result`
}

export type PdfToolSettings = Pick<
  SystemSettings,
  | 'pdf_upload_limit_mb'
  | 'pdf_output_limit_mb'
  | 'pdf_max_pages'
  | 'pdf_max_images'
  | 'pdf_max_image_pixels_millions'
  | 'pdf_max_total_image_pixels_millions'
  | 'pdf_max_docx_uncompressed_mb'
  | 'pdf_word_timeout_seconds'
  | 'pdf_image_dpi'
  | 'pdf_conversion_workers'
>

export async function getPdfToolSettings() {
  const { data } = await http.get<PdfToolSettings>('/tools/pdf-tools/settings')
  return data
}

export async function getAdminPdfToolSettings() {
  const { data } = await http.get<PdfToolSettings>('/admin/tools/pdf-tools/settings')
  return data
}

export async function saveAdminPdfToolSettings(settings: PdfToolSettings) {
  const { data } = await http.put<PdfToolSettings>('/admin/tools/pdf-tools/settings', settings)
  return data
}

export async function getAdminTools() {
  const { data } = await http.get<ToolList>('/admin/tools')
  return data
}

export async function updateAdminToolTitle(code: string, name: string) {
  const { data } = await http.put<{ message: string; tool: ToolCard }>(
    `/admin/tools/${encodeURIComponent(code)}/title`,
    { name },
  )
  return data
}

export async function resetAdminToolTitle(code: string) {
  const { data } = await http.delete<{ message: string; tool: ToolCard }>(
    `/admin/tools/${encodeURIComponent(code)}/title`,
  )
  return data
}

export async function getAdminTool(code: string) {
  const { data } = await http.get<{
    tool: ToolCard
    config: Record<string, unknown>
    meta: { version: number; customized: boolean; updated_at: string | null }
    defaults: Record<string, unknown>
  }>(`/admin/tools/${encodeURIComponent(code)}`)
  return data
}

export async function updateAdminTool(code: string, config: Record<string, unknown>) {
  const { data } = await http.put<{ message: string; config: Record<string, unknown>; version: number }>(
    `/admin/tools/${encodeURIComponent(code)}`,
    config,
  )
  return data
}

export async function resetAdminTool(code: string) {
  const { data } = await http.post<{ message: string; reset: boolean }>(`/admin/tools/${encodeURIComponent(code)}/reset`)
  return data
}

/** 用未保存的草稿参数试算（保存前看效果） */
export async function previewAdminTool(code: string, config: Record<string, unknown>, weight: number) {
  const { data } = await http.post<EuPricingResult>(`/admin/tools/${encodeURIComponent(code)}/preview`, { config, weight })
  return data
}

// ==================== 活动 ID 利润预设 ====================

export interface ActivityProfitPreset {
  id: number
  name: string
  rules: ActivityIdProfitRule[]
  created_at: string | null
  updated_at: string | null
}

export async function getActivityProfitPresets() {
  const { data } = await http.get<{ items: ActivityProfitPreset[] }>('/activities/profit-presets')
  return data.items
}

export async function createActivityProfitPreset(name: string, rules: ActivityIdProfitRule[]) {
  const { data } = await http.post<ActivityProfitPreset>('/activities/profit-presets', { name, rules })
  return data
}

export async function updateActivityProfitPreset(id: number, name: string, rules: ActivityIdProfitRule[]) {
  const { data } = await http.put<ActivityProfitPreset>(`/activities/profit-presets/${id}`, { name, rules })
  return data
}

export async function deleteActivityProfitPreset(id: number) {
  const { data } = await http.delete<{ message: string }>(`/activities/profit-presets/${id}`)
  return data
}
