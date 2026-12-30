<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { ArrowLeft, ArrowRight, Check, Close, Delete, DocumentCopy, Download, Edit, EditPen, FolderAdd, Loading, MagicStick, Picture, Refresh, Search, Setting, Timer, UploadFilled, VideoPlay } from '@element-plus/icons-vue'
import ImageGalleryDialog from '../components/ImageGalleryDialog.vue'
import ImageLightbox from '../components/ImageLightbox.vue'
import ImageMaskEditor from '../components/ImageMaskEditor.vue'
import ImageQuickMenu from '../components/ImageQuickMenu.vue'
import ImageWorkbenchModes from '../components/ImageWorkbenchModes.vue'
import { consumeImageStudioEditHandoff } from '../imageStudioHandoff'
import { createImageGalleryZip, downloadBlob } from '../imageGalleryArchive'
import { DEFAULT_IMAGE_SIZES, imageSizeLabel } from '../imageStudioOptions'
import { bulkDeleteImageJobs, cancelImageJob, controlImageBatch, createImageBatch, createImageJob, createImagePreset, deleteImageJob, deleteImageMaterials, deleteImagePreset, deleteImageUpload, getImageAvailability, getImageBatch, getImageJob, getImageJobs, getImageMaterials, getImagePresets, getImageUsage, markImageMaterialsUsed, retryImageJob, saveImageAssetsAsMaterials, updateImagePreset, uploadImageMaterial, uploadImageReference } from '../api'
import type { ImageBatch, ImageJob, ImageMaterial, ImagePreset, ImagePresetPayload, ImageUsage } from '../api'
import { confirmAction, notifyError, notifySuccess } from '../feedback'

const availability = ref<any>(null)
const usage = ref<ImageUsage | null>(null)
const jobs = ref<ImageJob[]>([])
const totalJobs = ref(0)
const nextCursor = ref<string | null>(null)
const loading = ref(false)
const loadingMore = ref(false)
const submitting = ref(false)
const prompt = ref('')
const negativePrompt = ref('')
const model = ref('')
const size = ref('1:1')
const quality = ref('auto')
const outputFormat = ref('png')
const count = ref(1)
const batchMode = ref(false)
const batchCounts = ref<number[]>([])
const batch = ref<ImageBatch | null>(null)
const batchControlPending = ref(false)
const batchDismissedKey = 'temu-box:image-studio:dismissed-batch'
const dismissedBatchId = ref(localStorage.getItem(batchDismissedKey) || '')
const bulkRetrying = ref(false)
const galleryDialogVisible = ref(false)
const activeResult = ref<ImageJob | null>(null)
const activeAssetIndex = ref(0)
const activeResultThumbnailStrip = ref<HTMLElement | null>(null)
const activeDetailOriginalAssetId = ref('')
const previewJob = ref<ImageJob | null>(null)
const previewAssetIndex = ref(0)
const selectedJobIds = ref(new Set<string>())
const selectionBox = ref<{ left: number; top: number; width: number; height: number } | null>(null)
const presets = ref<ImagePreset[]>([])
const selectedPresetId = ref('')
const presetDialogVisible = ref(false)
const newPresetName = ref('')
const presetLoading = ref(false)
const presetEditorVisible = ref(false)
const presetEditorId = ref('')
const presetEditorSaving = ref(false)
const presetEditor = reactive({
  name: '',
  prompt: '',
  negative_prompt: '',
  model: '',
  size: '1:1',
  quality: 'auto',
  output_format: 'png',
  count: 1,
})
const renameDialogVisible = ref(false)
const renamePresetId = ref('')
const renamePresetName = ref('')
const renamePresetLoading = ref(false)
type StudioReference = {
  id: string
  url: string
  filename: string
  mime: string
  uploading?: boolean
  localUrl?: string
}
const REFERENCE_WEBP_QUALITY = 0.9
const references = ref<StudioReference[]>([])
const mask = ref<{ id: string; url: string; filename: string; mime: string } | null>(null)
const draggingReferenceId = ref<string | null>(null)
const mobileSection = ref<'creator' | 'results'>('creator')
const query = ref('')
const status = ref('')
const fileInput = ref<HTMLInputElement | null>(null)
const maskFileInput = ref<HTMLInputElement | null>(null)
const maskEditorVisible = ref(false)
const maskSaving = ref(false)
const importingReferenceIds = ref(new Set<string>())
const savingMaterialAssetIds = ref(new Set<string>())
const downloadingJobIds = ref(new Set<string>())
const downloadingSelection = ref(false)
const materialDialogVisible = ref(false)
const materialLoading = ref(false)
const materialUploading = ref(false)
const materialSort = ref<'recent' | 'used'>('recent')
const materialItems = ref<ImageMaterial[]>([])
const materialTotal = ref(0)
const materialTotalBytes = ref(0)
const selectedMaterialIds = ref(new Set<string>())
const materialFileInput = ref<HTMLInputElement | null>(null)
const resultGrid = ref<HTMLDivElement | null>(null)
const loadMoreSentinel = ref<HTMLDivElement | null>(null)
const batchDraft = ref<{ prompt: string; counts: number[] } | null>(null)
const batchDraftStorageAvailable = ref(true)
let selectionOrigin: { clientX: number; clientY: number; gridX: number; gridY: number; initial: Set<string>; pointerId: number } | null = null
let selectionMoved = false
let suppressCardClickUntil = 0
let selectionPointer: { x: number; y: number } | null = null
let selectionScrollFrame: number | null = null
let timer: number | undefined
let batchTimer: number | undefined
let searchTimer: number | undefined
let referenceUploadDisposed = false
let referenceSequence = 0
const batchDraftKey = 'temu-box:image-studio:batch-draft'

const configured = computed(() => availability.value?.configured === true)
const usable = computed(() => configured.value && availability.value?.available !== false)
const policy = computed(() => availability.value?.policy || { max_images_per_job: 4, reference_max_count: 8 })
const selectedLogicalModel = computed(() => availability.value?.logical_models?.find((item: any) => item.id === model.value) || null)
const selectedModelCapabilities = computed(() => selectedLogicalModel.value?.capabilities || {})
const studioModelOptions = computed(() => {
  const logicalModels = availability.value?.logical_models || []
  if (logicalModels.length) return logicalModels.map((item: any) => ({ value: item.id, label: item.nickname && item.nickname !== item.id ? `${item.nickname} · ${item.id}` : item.id }))
  return (availability.value?.models || [availability.value?.model || '']).map((item: string) => ({ value: item, label: item || '未配置' }))
})
const studioSizes = computed(() => selectedModelCapabilities.value.sizes?.length ? selectedModelCapabilities.value.sizes : DEFAULT_IMAGE_SIZES)
const studioQualities = computed(() => selectedModelCapabilities.value.qualities?.length ? selectedModelCapabilities.value.qualities : ['auto', 'low', 'medium', 'high'])
const studioFormats = computed(() => selectedModelCapabilities.value.output_formats?.length ? selectedModelCapabilities.value.output_formats : ['png', 'jpeg', 'webp'])
const maxImagesPerJob = computed(() => Math.min(Number(policy.value.max_images_per_job || 4), Number(selectedModelCapabilities.value.max_images_per_job || 4)))
const presetEditorModelOptions = computed(() => {
  const options = [...studioModelOptions.value]
  if (presetEditor.model && !options.some((item) => item.value === presetEditor.model)) {
    options.push({ value: presetEditor.model, label: presetEditor.model })
  }
  return options
})
const presetEditorModel = computed(() => availability.value?.logical_models?.find((item: any) => item.id === presetEditor.model) || null)
const presetEditorSizes = computed(() => presetEditorModel.value?.capabilities?.sizes?.length ? presetEditorModel.value.capabilities.sizes : DEFAULT_IMAGE_SIZES)
const presetEditorQualities = computed(() => presetEditorModel.value?.capabilities?.qualities?.length ? presetEditorModel.value.capabilities.qualities : ['auto', 'low', 'medium', 'high'])
const presetEditorFormats = computed(() => presetEditorModel.value?.capabilities?.output_formats?.length ? presetEditorModel.value.capabilities.output_formats : ['png', 'jpeg', 'webp'])
const presetEditorMaxCount = computed(() => Math.min(Number(policy.value.max_images_per_job || 4), Number(presetEditorModel.value?.capabilities?.max_images_per_job || 4)))
const canUseReferences = computed(() => selectedModelCapabilities.value.supports_reference_image !== false)
const canUseMask = computed(() => selectedModelCapabilities.value.supports_mask !== false)
const pendingReferenceUploads = computed(() => references.value.some((item) => item.uploading))
const pointsRule = computed(() => availability.value?.points || { enabled: false, default_base_points: 0, quality_multipliers: {} })
const estimatedPoints = computed(() => {
  if (!pointsRule.value.enabled) return 0
  const base = Number(selectedLogicalModel.value?.base_points || pointsRule.value.default_base_points || 0)
  const multiplier = Number(pointsRule.value.quality_multipliers?.[quality.value] ?? 100)
  const imageCount = batchMode.value
    ? batchCounts.value.slice(0, batchPrompts.value.length).reduce((sum, item) => sum + Number(item || count.value), 0)
    : count.value
  return Math.ceil(base * multiplier * imageCount / 100)
})
const insufficientPoints = computed(() => pointsRule.value.enabled && estimatedPoints.value > Number(usage.value?.points_balance || 0))
const batchPrompts = computed(() => batchMode.value ? prompt.value.split(/\r?\n(?:[ \t]*\r?\n)+/).map((item) => item.trim()).filter(Boolean) : [])
const activeJobs = computed(() => jobs.value.filter((job) => ['queued', 'running'].includes(job.status)))
const displayJobs = computed(() => collapseJobCards(jobs.value, batch.value))
const activeCardCount = computed(() => displayJobs.value.filter((job) => ['queued', 'running'].includes(job.status)).length)
const resultCount = computed(() => jobs.value.reduce((total, job) => total + job.assets.length, 0))
const batchFinishedJobs = computed(() => batch.value?.completed_jobs || 0)
const batchProgress = computed(() => batch.value?.prompts.length ? Math.round(batchFinishedJobs.value / batch.value.prompts.length * 100) : 0)
const activeResultSlots = computed(() => {
  const job = activeResult.value
  if (!job) return []
  return Array.from({ length: job.requested_images }, (_item, index) => ({
    index,
    asset: job.assets.find((item) => item.sort_order === index) || null,
    output: job.outputs.find((item) => item.request_index === index) || null,
    preview: job.preview_images?.find((item) => item.request_index === index) || null,
  }))
})
const activeResultSlot = computed(() => activeResultSlots.value.find((slot) => slot.index === activeAssetIndex.value) || activeResultSlots.value.find((slot) => slot.asset) || activeResultSlots.value[0] || null)
const activeResultSlotPosition = computed(() => Math.max(0, activeResultSlots.value.findIndex((slot) => slot.index === activeAssetIndex.value)))
const activeAsset = computed(() => activeResultSlot.value?.asset || null)
const activeOutput = computed(() => activeResultSlot.value?.output || null)
const activePreview = computed(() => activeResultSlot.value?.preview || null)
const activeDetailOriginalReady = computed(() => Boolean(
  activeAsset.value?.thumbnail_url && activeDetailOriginalAssetId.value === activeAsset.value.id,
))
const activePrompt = computed(() => {
  const assetPrompt = activeAsset.value?.actual_params?.prompt
  if (typeof assetPrompt === 'string' && assetPrompt.trim()) return assetPrompt
  if (activeOutput.value?.prompt) return activeOutput.value.prompt
  return activeResult.value?.prompt || ''
})
const activeResultPoints = computed(() => {
  const job = activeResult.value
  const snapshot = job?.params.points_snapshot
  if (!snapshot || typeof snapshot !== 'object' || !('enabled' in snapshot) || !snapshot.enabled) return null
  const pointSnapshot = snapshot as Record<string, unknown>
  const reserved = Number(pointSnapshot.reserved || 0)
  if ('charged' in pointSnapshot) return Number(pointSnapshot.charged || 0)
  if (job.status === 'succeeded' && job.assets.length < job.requested_images) {
    const basePoints = Number(pointSnapshot.base_points || 0)
    const multiplier = Number(pointSnapshot.quality_multiplier || 100)
    return Math.ceil(basePoints * multiplier * job.assets.length / 100)
  }
  return reserved
})
const activeResultPointsLabel = computed(() => {
  if (activeResultPoints.value === null || !activeResult.value) return null
  const snapshot = activeResult.value.params.points_snapshot as Record<string, unknown>
  const reserved = Number(snapshot.reserved || 0)
  return activeResultPoints.value === reserved
    ? `${reserved} 分`
    : `${activeResultPoints.value} 分（预扣 ${reserved}，已退 ${reserved - activeResultPoints.value}）`
})
const previewAssets = computed(() => [...(previewJob.value?.assets || [])].sort((left, right) => left.sort_order - right.sort_order))
const previewAsset = computed(() => previewAssets.value[previewAssetIndex.value] || null)
const materializedAssetIds = computed(() => new Set(materialItems.value.flatMap((item) => item.source_asset_id ? [item.source_asset_id] : [])))
const materializingAssetIds = computed(() => new Set(savingMaterialAssetIds.value))
const activeResultHasFailedOutputs = computed(() => Boolean(
  activeResult.value?.status === 'succeeded'
  && activeResult.value.outputs.some((output) => output.status === 'failed' || output.status === 'cancelled'),
))
const showActiveResultStatus = computed(() => Boolean(
  activeResult.value && (activeResult.value.status !== 'succeeded' || activeResultHasFailedOutputs.value),
))
const activeAssetMaterialized = computed(() => Boolean(activeAsset.value && materializedAssetIds.value.has(activeAsset.value.id)))
const activeAssetMaterializing = computed(() => Boolean(activeAsset.value && materializingAssetIds.value.has(activeAsset.value.id)))
const activeJobMaterialized = computed(() => Boolean(
  activeResult.value?.assets.length
  && activeResult.value.assets.every((asset) => materializedAssetIds.value.has(asset.id)),
))
const activeJobMaterializing = computed(() => Boolean(
  activeResult.value?.assets.some((asset) => materializingAssetIds.value.has(asset.id)),
))
const visiblePresets = computed(() => presets.value.filter((item) => !item.system))
const selectedJobs = computed(() => displayJobs.value.filter((job) => selectedJobIds.value.has(job.id)))
const activeJobCount = computed(() => activeJobs.value.length)
const retryableFailureCount = computed(() => displayJobs.value.filter((job) => ['failed', 'cancelled', 'timed_out'].includes(job.status) || job.status === 'succeeded' && job.outputs.some((output) => output.status === 'failed')).length)
const retryableSelectedCount = computed(() => selectedJobs.value.filter((job) => ['failed', 'cancelled', 'timed_out'].includes(job.status) || job.status === 'succeeded' && job.outputs.some((output) => output.status === 'failed')).length)
const pureFailedCount = computed(() => displayJobs.value.filter((job) => !job.assets.length && ['failed', 'timed_out', 'cancelled'].includes(job.status)).length)
const batchPanelVisible = computed(() => Boolean(
  batch.value
  && ['active', 'paused', 'failed'].includes(batch.value.status)
  && batch.value.id !== dismissedBatchId.value,
))

watch(batchPrompts, (prompts) => {
  batchCounts.value = prompts.map((_item, index) => batchCounts.value[index] || count.value)
})

watch(model, () => {
  if (!studioSizes.value.includes(size.value)) size.value = studioSizes.value[0] || '1:1'
  if (!studioQualities.value.includes(quality.value)) quality.value = studioQualities.value[0] || 'auto'
  if (!studioFormats.value.includes(outputFormat.value)) outputFormat.value = studioFormats.value[0] || 'png'
  count.value = Math.min(count.value, maxImagesPerJob.value)
  batchCounts.value = batchCounts.value.map((item) => Math.min(item, maxImagesPerJob.value))
})

watch([batchMode, prompt, batchCounts], () => {
  if (!batchMode.value || !batchPrompts.value.length) return
  batchDraft.value = { prompt: prompt.value, counts: [...batchCounts.value] }
  try {
    localStorage.setItem(batchDraftKey, JSON.stringify(batchDraft.value))
  } catch {
    batchDraftStorageAvailable.value = false
  }
}, { deep: true })

watch([query, status], () => {
  if (searchTimer) window.clearTimeout(searchTimer)
  searchTimer = window.setTimeout(() => { void loadJobs() }, 300)
})

async function loadAvailability() {
  try {
    availability.value = await getImageAvailability()
    if (!availability.value.configured) return
    const defaults = availability.value.defaults || {}
    const modelOptions = studioModelOptions.value.map((item: { value: string }) => item.value)
    const preferredModel = String(defaults.default_model_id || availability.value.default_model_id || availability.value.model || '')
    model.value = modelOptions.includes(preferredModel)
      ? preferredModel
      : modelOptions.includes(model.value)
        ? model.value
        : modelOptions[0] || preferredModel
    size.value = studioSizes.value.includes(String(defaults.default_size)) ? String(defaults.default_size) : studioSizes.value[0] || '1:1'
    quality.value = studioQualities.value.includes(String(defaults.default_quality)) ? String(defaults.default_quality) : studioQualities.value[0] || 'auto'
    outputFormat.value = studioFormats.value.includes(String(defaults.default_output_format)) ? String(defaults.default_output_format) : studioFormats.value[0] || 'png'
    count.value = Math.max(1, Math.min(Number(defaults.default_count || 1), maxImagesPerJob.value))
    negativePrompt.value = String(defaults.default_negative_prompt || '')
  } catch (error) { notifyError(error) }
}

function applyEditHandoff() {
  const handoff = consumeImageStudioEditHandoff()
  if (!handoff) return false
  batchMode.value = false
  prompt.value = handoff.prompt
  negativePrompt.value = handoff.negative_prompt
  if (handoff.model && studioModelOptions.value.some((item: { value: string }) => item.value === handoff.model)) {
    model.value = handoff.model
  }
  if (studioSizes.value.includes(handoff.size)) size.value = handoff.size
  if (studioQualities.value.includes(handoff.quality)) quality.value = handoff.quality
  if (studioFormats.value.includes(handoff.output_format)) outputFormat.value = handoff.output_format
  count.value = Math.max(1, Math.min(handoff.count, maxImagesPerJob.value))
  references.value = [
    ...references.value.filter((item) => item.id !== handoff.reference.id),
    handoff.reference,
  ].slice(0, Number(policy.value.reference_max_count || 8))
  mobileSection.value = 'creator'
  notifySuccess('已载入输出图片和原提示词，可继续修改后再生成')
  return true
}

async function loadUsage() {
  try { usage.value = await getImageUsage() } catch (error) { notifyError(error) }
}

async function loadPresets() {
  try { presets.value = await getImagePresets() } catch (error) { notifyError(error) }
}

async function loadMaterials() {
  materialLoading.value = true
  try {
    const data = await getImageMaterials(materialSort.value)
    materialItems.value = data.items
    materialTotal.value = data.total
    materialTotalBytes.value = data.total_bytes
  } catch (error) { notifyError(error) } finally { materialLoading.value = false }
}

async function openMaterialLibrary() {
  selectedMaterialIds.value = new Set()
  materialDialogVisible.value = true
  await loadMaterials()
}

async function uploadMaterialFiles(files: FileList | null) {
  if (!files?.length) return
  materialUploading.value = true
  try {
    for (const file of Array.from(files)) {
      if (!['image/png', 'image/jpeg', 'image/webp'].includes(file.type)) {
        notifyError(new Error(`${file.name} 不是支持的 PNG、JPEG 或 WebP 图片`))
        continue
      }
      await uploadImageMaterial(file)
    }
    await loadMaterials()
  } catch (error) { notifyError(error) } finally {
    materialUploading.value = false
    if (materialFileInput.value) materialFileInput.value.value = ''
  }
}

function toggleMaterialSelection(materialId: string) {
  const next = new Set(selectedMaterialIds.value)
  if (next.has(materialId)) next.delete(materialId)
  else if (next.size < 8) next.add(materialId)
  else notifyError(new Error('每次最多选择 8 张素材'))
  selectedMaterialIds.value = next
}

async function useSelectedMaterials() {
  const selected = materialItems.value.filter((item) => selectedMaterialIds.value.has(item.id))
  const remaining = Math.max(0, Number(policy.value.reference_max_count || 8) - references.value.length)
  if (!selected.length) return notifyError(new Error('请先选择素材'))
  if (selected.length > remaining) return notifyError(new Error(`当前还可以添加 ${remaining} 张参考图`))
  try {
    await markImageMaterialsUsed(selected.map((item) => item.id))
    references.value.push(...selected.map((item) => ({ id: `material:${item.id}`, url: item.url, filename: item.filename, mime: item.mime })))
    materialDialogVisible.value = false
    selectedMaterialIds.value = new Set()
  } catch (error) { notifyError(error) }
}

async function removeSelectedMaterials() {
  const ids = [...selectedMaterialIds.value]
  if (!ids.length || !await confirmAction(`从素材库删除已选择的 ${ids.length} 张图片？`, '批量清理素材')) return
  try {
    await deleteImageMaterials(ids)
    selectedMaterialIds.value = new Set()
    await loadMaterials()
    notifySuccess(`已删除 ${ids.length} 张素材`)
  } catch (error) { notifyError(error) }
}

async function loadJobs() {
  loading.value = true
  selectedJobIds.value = new Set()
  try {
    const data = await getImageJobs({ query: query.value, status: status.value, limit: 20 })
    jobs.value = data.items
    totalJobs.value = data.total
    nextCursor.value = data.next_cursor
    refreshOpenResult()
    await loadUsage()
  } catch (error) { notifyError(error) } finally { loading.value = false }
}

async function loadMoreJobs() {
  if (!nextCursor.value || loadingMore.value) return
  loadingMore.value = true
  try {
    const data = await getImageJobs({ query: query.value, status: status.value, limit: 20, cursor: nextCursor.value })
    const merged = new Map(jobs.value.map((job) => [job.id, job]))
    for (const job of data.items) merged.set(job.id, job)
    jobs.value = [...merged.values()].sort((left, right) => right.created_at.localeCompare(left.created_at) || right.id.localeCompare(left.id))
    totalJobs.value = data.total
    nextCursor.value = data.next_cursor
    refreshOpenResult()
  } catch (error) { notifyError(error) } finally { loadingMore.value = false }
}

async function refreshActiveJobs() {
  const activeIds = activeJobs.value.map((job) => job.id)
  if (!activeIds.length) return
  const results = await Promise.allSettled(activeIds.map((id) => getImageJob(id)))
  const updates = new Map(results.flatMap((result) => result.status === 'fulfilled' ? [[result.value.id, result.value] as const] : []))
  if (updates.size) {
    jobs.value = jobs.value.map((job) => updates.get(job.id) || job)
    refreshOpenResult()
    await loadUsage()
  }
}

watch([nextCursor, loadingMore], (_value, _previous, onCleanup) => {
  const root = resultGrid.value
  const sentinel = loadMoreSentinel.value
  if (!root || !sentinel || !nextCursor.value || loadingMore.value) return
  const observer = new IntersectionObserver((entries) => {
    if (entries.some((entry) => entry.isIntersecting)) void loadMoreJobs()
  }, { root, rootMargin: '320px 0px' })
  observer.observe(sentinel)
  onCleanup(() => observer.disconnect())
}, { flush: 'post' })

async function referenceToWebp(file: File) {
  let image: ImageBitmap | HTMLImageElement
  if (typeof createImageBitmap === 'function') {
    image = await createImageBitmap(file)
  } else {
    const sourceUrl = URL.createObjectURL(file)
    try {
      const element = new Image()
      element.src = sourceUrl
      await element.decode()
      image = element
    } finally {
      URL.revokeObjectURL(sourceUrl)
    }
  }
  const width = image instanceof HTMLImageElement ? image.naturalWidth : image.width
  const height = image instanceof HTMLImageElement ? image.naturalHeight : image.height
  try {
    if (!width || !height) throw new Error('图片尺寸无效')
    const canvas = document.createElement('canvas')
    canvas.width = width
    canvas.height = height
    const context = canvas.getContext('2d')
    if (!context) throw new Error('浏览器无法处理该图片')
    context.drawImage(image, 0, 0, width, height)
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, 'image/webp', REFERENCE_WEBP_QUALITY))
    if (!blob || blob.type !== 'image/webp') throw new Error('当前浏览器不支持 WebP 图片处理')
    const stem = (file.name || 'reference').replace(/\.[^.]+$/, '').slice(0, 220) || 'reference'
    return new File([blob], `${stem}.webp`, { type: 'image/webp', lastModified: Date.now() })
  } finally {
    if ('close' in image) image.close()
  }
}

function removeReference(id: string) {
  const index = references.value.findIndex((item) => item.id === id)
  if (index < 0) return
  const [removed] = references.value.splice(index, 1)
  if (removed.localUrl) URL.revokeObjectURL(removed.localUrl)
}

function uploadReference(file: File) {
  if (references.value.length >= Number(policy.value.reference_max_count || 8)) {
    notifyError(new Error('参考图数量已达到上限'))
    return
  }
  if (!file.type.startsWith('image/') || file.size > 20 * 1024 * 1024) {
    notifyError(new Error('参考图仅支持 20 MB 以内的 PNG、JPEG 或 WebP 图片'))
    return
  }
  const localUrl = URL.createObjectURL(file)
  const temporaryId = `local-${++referenceSequence}-${Date.now()}`
  references.value.push({
    id: temporaryId,
    url: localUrl,
    filename: file.name || 'reference.webp',
    mime: 'image/webp',
    uploading: true,
    localUrl,
  })
  void (async () => {
    let uploadedId = ''
    try {
      const converted = await referenceToWebp(file)
      if (referenceUploadDisposed || !references.value.some((item) => item.id === temporaryId)) return
      const data = await uploadImageReference(converted)
      uploadedId = data.id
      const index = references.value.findIndex((item) => item.id === temporaryId)
      URL.revokeObjectURL(localUrl)
      if (referenceUploadDisposed || index < 0) {
        await deleteImageUpload(uploadedId).catch(() => undefined)
        return
      }
      references.value[index] = {
        id: data.id,
        url: data.url,
        filename: data.filename,
        mime: data.mime,
      }
    } catch (error) {
      const index = references.value.findIndex((item) => item.id === temporaryId)
      URL.revokeObjectURL(localUrl)
      if (index >= 0) references.value.splice(index, 1)
      if (uploadedId) void deleteImageUpload(uploadedId).catch(() => undefined)
      if (!referenceUploadDisposed) notifyError(error)
    }
  })()
}

async function addAssetAsReference(asset: ImageJob['assets'][number]) {
  if (references.value.length >= Number(policy.value.reference_max_count || 8)) {
    notifyError(new Error('参考图数量已达到上限'))
    return false
  }
  if (importingReferenceIds.value.has(asset.id)) return false
  importingReferenceIds.value = new Set(importingReferenceIds.value).add(asset.id)
  try {
    const response = await fetch(asset.url, { credentials: 'include' })
    if (!response.ok) throw new Error('读取生成结果失败，请刷新后重试。')
    const file = new File([await response.blob()], `result-${asset.id}.${asset.mime.split('/')[1] || 'png'}`, { type: asset.mime })
    const data = await uploadImageReference(file)
    references.value.push({ id: data.id, url: data.url, filename: data.filename, mime: data.mime })
    notifySuccess('已添加为参考图')
    return true
  } catch (error) {
    notifyError(error)
    return false
  } finally {
    const pending = new Set(importingReferenceIds.value)
    pending.delete(asset.id)
    importingReferenceIds.value = pending
  }
}

async function uploadMask(file: File) {
  if (!file.type.startsWith('image/')) return notifyError(new Error('遮罩必须是图片文件'))
  try {
    const data = await uploadImageReference(file)
    mask.value = { id: data.id, url: data.url, filename: data.filename, mime: data.mime }
  } catch (error) { notifyError(error) }
}

async function saveDrawnMask(file: File) {
  maskSaving.value = true
  try {
    const data = await uploadImageReference(file)
    mask.value = { id: data.id, url: data.url, filename: data.filename, mime: data.mime }
    maskEditorVisible.value = false
    notifySuccess('遮罩已应用')
  } catch (error) { notifyError(error) } finally { maskSaving.value = false }
}

function onFiles(files: FileList | null) {
  if (!files) return
  Array.from(files).forEach((file) => void uploadReference(file))
}

function onMaskFiles(files: FileList | null) {
  const file = files?.item(0)
  if (file) void uploadMask(file)
}

function onReferenceDragStart(referenceId: string, event: DragEvent) {
  draggingReferenceId.value = referenceId
  event.dataTransfer?.setData('text/plain', referenceId)
  if (event.dataTransfer) event.dataTransfer.effectAllowed = 'move'
}

function onReferenceDrop(targetId: string, event: DragEvent) {
  event.preventDefault()
  const sourceId = draggingReferenceId.value || event.dataTransfer?.getData('text/plain')
  draggingReferenceId.value = null
  if (!sourceId || sourceId === targetId) return
  const sourceIndex = references.value.findIndex((item) => item.id === sourceId)
  const targetIndex = references.value.findIndex((item) => item.id === targetId)
  if (sourceIndex < 0 || targetIndex < 0) return
  const next = [...references.value]
  const [moved] = next.splice(sourceIndex, 1)
  next.splice(targetIndex, 0, moved)
  references.value = next
}

function onPaste(event: ClipboardEvent) {
  const imageItem = Array.from(event.clipboardData?.items || []).find((item) => item.type.startsWith('image/'))
  const file = imageItem?.getAsFile()
  if (!file) return
  event.preventDefault()
  void uploadReference(file)
}

function presetPayload(name: string): ImagePresetPayload {
  return {
    name,
    prompt: prompt.value.trim(),
    negative_prompt: negativePrompt.value,
    model: model.value,
    size: size.value,
    quality: quality.value,
    output_format: outputFormat.value,
    count: count.value,
  }
}

async function savePreset() {
  if (!prompt.value.trim()) return notifyError(new Error('请输入提示词后再保存预设'))
  const name = newPresetName.value.trim()
  if (!name) return
  presetLoading.value = true
  try {
    const item = await createImagePreset(presetPayload(name))
    presets.value = [item, ...presets.value.filter((preset) => preset.id !== item.id)]
    selectedPresetId.value = item.id
    newPresetName.value = ''
    notifySuccess('生图预设已保存')
  } catch (error) { notifyError(error) } finally { presetLoading.value = false }
}

function normalizePresetEditorSelection() {
  if (!presetEditorSizes.value.includes(presetEditor.size)) presetEditor.size = presetEditorSizes.value[0] || '1:1'
  if (!presetEditorQualities.value.includes(presetEditor.quality)) presetEditor.quality = presetEditorQualities.value[0] || 'auto'
  if (!presetEditorFormats.value.includes(presetEditor.output_format)) presetEditor.output_format = presetEditorFormats.value[0] || 'png'
  presetEditor.count = Math.max(1, Math.min(Number(presetEditor.count || 1), presetEditorMaxCount.value))
}

function openPresetEditor(preset: ImagePreset) {
  if (preset.system) return
  presetEditorId.value = preset.id
  Object.assign(presetEditor, {
    name: preset.name,
    prompt: preset.prompt,
    negative_prompt: preset.negative_prompt,
    model: preset.model,
    size: preset.size,
    quality: preset.quality,
    output_format: preset.output_format,
    count: preset.count,
  })
  normalizePresetEditorSelection()
  presetEditorVisible.value = true
}

async function savePresetEditor() {
  const name = presetEditor.name.trim()
  const promptText = presetEditor.prompt.trim()
  if (!name) return notifyError(new Error('请输入预设名称'))
  if (!promptText) return notifyError(new Error('请输入预设提示词'))
  if (!presetEditorId.value || presetEditorSaving.value) return
  presetEditorSaving.value = true
  try {
    const saved = await updateImagePreset(presetEditorId.value, {
      name,
      prompt: promptText,
      negative_prompt: presetEditor.negative_prompt,
      model: presetEditor.model,
      size: presetEditor.size,
      quality: presetEditor.quality,
      output_format: presetEditor.output_format,
      count: presetEditor.count,
    })
    presets.value = presets.value.map((item) => item.id === saved.id ? saved : item)
    presetEditorVisible.value = false
    notifySuccess('生图预设已更新')
  } catch (error) { notifyError(error) } finally { presetEditorSaving.value = false }
}

function openRenamePreset(preset: ImagePreset) {
  if (preset.system) return
  renamePresetId.value = preset.id
  renamePresetName.value = preset.name
  renameDialogVisible.value = true
}

async function savePresetRename() {
  const preset = presets.value.find((item) => item.id === renamePresetId.value)
  const name = renamePresetName.value.trim()
  if (!preset || preset.system) return
  if (!name) return notifyError(new Error('请输入新的预设名称'))
  if (renamePresetLoading.value) return
  renamePresetLoading.value = true
  try {
    const saved = await updateImagePreset(preset.id, {
      name,
      prompt: preset.prompt,
      negative_prompt: preset.negative_prompt,
      model: preset.model,
      size: preset.size,
      quality: preset.quality,
      output_format: preset.output_format,
      count: preset.count,
    })
    presets.value = presets.value.map((item) => item.id === saved.id ? saved : item)
    renameDialogVisible.value = false
    notifySuccess('预设已重命名')
  } catch (error) { notifyError(error) } finally { renamePresetLoading.value = false }
}

function applyPreset(id: string) {
  const preset = presets.value.find((item) => item.id === id)
  if (!preset) return
  selectedPresetId.value = preset.id
  prompt.value = preset.prompt
  negativePrompt.value = preset.negative_prompt
  model.value = preset.model || model.value
  size.value = preset.size
  quality.value = preset.quality
  outputFormat.value = preset.output_format
  count.value = preset.count
}

async function removePreset(id: string) {
  const preset = presets.value.find((item) => item.id === id)
  if (!preset || preset.system) return
  if (!await confirmAction(`删除生图预设「${preset.name}」？`, '确认删除')) return
  presetLoading.value = true
  try {
    await deleteImagePreset(preset.id)
    presets.value = presets.value.filter((item) => item.id !== preset.id)
    selectedPresetId.value = ''
    notifySuccess('生图预设已删除')
  } catch (error) { notifyError(error) } finally { presetLoading.value = false }
}

function restoreBatchDraft() {
  try {
    const stored = localStorage.getItem(batchDraftKey)
    if (!stored) return
    const value = JSON.parse(stored)
    if (typeof value.prompt === 'string' && Array.isArray(value.counts)) {
      batchDraft.value = { prompt: value.prompt, counts: value.counts.map((item: unknown) => Math.max(1, Number(item) || 1)) }
    }
  } catch (error) {
    batchDraftStorageAvailable.value = false
    notifyError(error instanceof Error ? error : new Error('批量草稿读取失败'))
  }
}

function applyBatchDraft() {
  if (!batchDraft.value) return
  batchMode.value = true
  prompt.value = batchDraft.value.prompt
  batchCounts.value = [...batchDraft.value.counts]
}

function clearBatchDraft() {
  batchDraft.value = null
  try {
    localStorage.removeItem(batchDraftKey)
  } catch {
    batchDraftStorageAvailable.value = false
  }
}

function onJobCardClick(job: ImageJob, event: MouseEvent) {
  if (Date.now() < suppressCardClickUntil) return
  if (event.metaKey || event.ctrlKey) {
    const next = new Set(selectedJobIds.value)
    if (next.has(job.id)) next.delete(job.id)
    else next.add(job.id)
    selectedJobIds.value = next
    return
  }
  selectedJobIds.value = new Set()
  showJobDetails(job)
}

function showJobDetails(job: ImageJob, assetIndex = 0) {
  activeResult.value = job
  activeAssetIndex.value = job.assets.length && assetIndex === 0
    ? Math.min(...job.assets.map((asset) => asset.sort_order))
    : assetIndex
  centerActiveResultThumbnail()
}

function centerActiveResultThumbnail() {
  void nextTick(() => {
    const strip = activeResultThumbnailStrip.value
    const active = strip?.querySelector<HTMLElement>('button.active')
    if (!strip || !active) return
    const target = active.offsetLeft - (strip.clientWidth - active.offsetWidth) / 2
    strip.scrollTo({ left: Math.max(0, target), behavior: 'smooth' })
  })
}

function moveActiveResult(direction: -1 | 1) {
  const slots = activeResultSlots.value
  if (slots.length < 2) return
  const nextPosition = (activeResultSlotPosition.value + direction + slots.length) % slots.length
  activeAssetIndex.value = slots[nextPosition].index
}

function onResultThumbnailWheel(event: WheelEvent) {
  const strip = activeResultThumbnailStrip.value
  if (!strip) return
  const delta = Math.abs(event.deltaY) >= Math.abs(event.deltaX) ? event.deltaY : event.deltaX
  if (!delta) return
  event.preventDefault()
  strip.scrollLeft += delta
}

watch(activeAssetIndex, () => {
  if (activeResult.value) centerActiveResultThumbnail()
})

function fallbackThumbnailToOriginal(event: Event, originalUrl: string) {
  const image = event.target
  if (!(image instanceof HTMLImageElement) || image.dataset.thumbnailFallback === '1') return
  image.dataset.thumbnailFallback = '1'
  image.src = originalUrl
}

function onActiveDetailOriginalLoad(assetId: string) {
  if (activeAsset.value?.id === assetId) activeDetailOriginalAssetId.value = assetId
}

function onActiveDetailOriginalError(assetId: string) {
  if (activeAsset.value?.id === assetId && activeDetailOriginalAssetId.value === assetId) {
    activeDetailOriginalAssetId.value = ''
  }
}

function openJobImage(job: ImageJob, asset: ImageJob['assets'][number] | null = job.assets[0]) {
  previewJob.value = job
  const sortedIndex = asset ? [...job.assets].sort((left, right) => left.sort_order - right.sort_order).findIndex((item) => item.id === asset.id) : 0
  previewAssetIndex.value = Math.max(0, sortedIndex)
}

function movePreviewAsset(direction: -1 | 1) {
  if (previewAssets.value.length < 2) return
  previewAssetIndex.value = (previewAssetIndex.value + direction + previewAssets.value.length) % previewAssets.value.length
}

function downloadPreviewAsset() {
  if (previewAsset.value) download(previewAsset.value)
}

function reuseActiveConfiguration() {
  const job = activeResult.value
  if (!job) return
  const params = job.params || {}
  const batchPromptList = Array.isArray(params.batch_prompts) ? params.batch_prompts.filter((item): item is string => typeof item === 'string') : []
  if (batchPromptList.length > 1) {
    batchMode.value = true
    prompt.value = batchPromptList.join('\n\n')
    batchCounts.value = batchPromptList.map((_item, index) => Math.max(1, Number((Array.isArray(params.batch_prompt_counts) ? params.batch_prompt_counts[index] : 0) || 1)))
  } else {
    batchMode.value = false
    prompt.value = batchPromptList[0] || job.prompt
  }
  negativePrompt.value = job.negative_prompt || ''
  model.value = String(params.requested_logical_model_id || params.model || job.model || model.value)
  size.value = String(params.size || '1:1')
  quality.value = String(params.quality || 'auto')
  outputFormat.value = String(params.output_format || 'png')
  count.value = Math.max(1, Math.min(Number(params.count || job.requested_images || 1), Number(policy.value.max_images_per_job || 4)))
  activeResult.value = null
  mobileSection.value = 'creator'
}

async function editActiveOutput() {
  const asset = activeAsset.value
  if (!asset) return
  reuseActiveConfiguration()
  await addAssetAsReference(asset)
}

async function saveAssetToMaterials(asset: ImageJob['assets'][number] | null = activeAsset.value) {
  if (!asset) return
  if (savingMaterialAssetIds.value.has(asset.id)) return
  savingMaterialAssetIds.value = new Set(savingMaterialAssetIds.value).add(asset.id)
  try {
    const result = await saveImageAssetsAsMaterials([asset.id])
    await loadMaterials()
    notifySuccess(result.saved ? '已保存到素材库' : '该图片已在素材库中')
  } catch (error) { notifyError(error) } finally {
    const pending = new Set(savingMaterialAssetIds.value)
    pending.delete(asset.id)
    savingMaterialAssetIds.value = pending
  }
}

async function saveJobAssetsToMaterials(job: ImageJob) {
  const assetIds = job.assets.map((asset) => asset.id)
  if (!assetIds.length) return
  if (assetIds.some((assetId) => savingMaterialAssetIds.value.has(assetId))) return
  savingMaterialAssetIds.value = new Set([...savingMaterialAssetIds.value, ...assetIds])
  try {
    const result = await saveImageAssetsAsMaterials(assetIds)
    await loadMaterials()
    notifySuccess(`已将 ${result.saved} 张结果保存到素材库`)
  } catch (error) { notifyError(error) } finally {
    const pending = new Set(savingMaterialAssetIds.value)
    assetIds.forEach((assetId) => pending.delete(assetId))
    savingMaterialAssetIds.value = pending
  }
}

async function copyActivePrompt() {
  if (!activeResult.value) return
  try {
    await navigator.clipboard.writeText(activePrompt.value)
    notifySuccess('提示词已复制')
  } catch {
    notifyError(new Error('复制失败，请检查浏览器剪贴板权限'))
  }
}

async function saveSelectedJobsToMaterials() {
  const assetIds = [...new Set(selectedJobs.value.flatMap((job) => job.assets.map((asset) => asset.id)))]
  if (!assetIds.length) return
  if (assetIds.some((assetId) => savingMaterialAssetIds.value.has(assetId))) return
  savingMaterialAssetIds.value = new Set([...savingMaterialAssetIds.value, ...assetIds])
  try {
    const result = await saveImageAssetsAsMaterials(assetIds)
    selectedJobIds.value = new Set()
    await loadMaterials()
    notifySuccess(`已将 ${result.saved} 张结果保存到素材库`)
  } catch (error) { notifyError(error) } finally {
    const pending = new Set(savingMaterialAssetIds.value)
    assetIds.forEach((assetId) => pending.delete(assetId))
    savingMaterialAssetIds.value = pending
  }
}

function isJobMaterialized(job: ImageJob) {
  return job.assets.length > 0 && job.assets.every((asset) => materializedAssetIds.value.has(asset.id))
}

function isJobMaterializing(job: ImageJob) {
  return job.assets.some((asset) => materializingAssetIds.value.has(asset.id))
}

function beginResultSelection(event: PointerEvent) {
  if (event.pointerType === 'touch' || event.button !== 0 || !resultGrid.value) return
  const target = event.target instanceof Element ? event.target : null
  const interactive = target?.closest('button, a, input, textarea, select, .el-image, .result-job-actions')
  if (!target || (interactive && !interactive.classList.contains('result-image-open'))) return
  const bounds = resultGrid.value.getBoundingClientRect()
  selectionOrigin = {
    clientX: event.clientX,
    clientY: event.clientY,
    gridX: event.clientX - bounds.left + resultGrid.value.scrollLeft,
    gridY: event.clientY - bounds.top + resultGrid.value.scrollTop,
    initial: event.ctrlKey || event.metaKey ? new Set(selectedJobIds.value) : new Set(),
    pointerId: event.pointerId,
  }
  selectionMoved = false
  selectionPointer = null
  document.addEventListener('pointermove', moveResultSelection, true)
  document.addEventListener('pointerup', endResultSelection, true)
  document.addEventListener('pointercancel', cancelResultSelection, true)
}

function updateResultSelectionAt(clientX: number, clientY: number) {
  if (!selectionOrigin || !resultGrid.value) return
  const grid = resultGrid.value
  const bounds = grid.getBoundingClientRect()
  const scrollLeft = grid.scrollLeft
  const scrollTop = grid.scrollTop
  const currentX = clientX - bounds.left + scrollLeft
  const currentY = clientY - bounds.top + scrollTop
  const contentLeft = Math.min(selectionOrigin.gridX, currentX)
  const contentTop = Math.min(selectionOrigin.gridY, currentY)
  const contentRight = Math.max(selectionOrigin.gridX, currentX)
  const contentBottom = Math.max(selectionOrigin.gridY, currentY)

  // 框选矩形绘制在滚动容器外的覆盖层中，只显示当前可见部分，不参与 scrollHeight 计算。
  const boxLeft = Math.max(0, Math.min(bounds.width, contentLeft - scrollLeft))
  const boxTop = Math.max(0, Math.min(bounds.height, contentTop - scrollTop))
  const boxRight = Math.max(0, Math.min(bounds.width, contentRight - scrollLeft))
  const boxBottom = Math.max(0, Math.min(bounds.height, contentBottom - scrollTop))
  selectionBox.value = boxRight > boxLeft && boxBottom > boxTop
    ? { left: boxLeft, top: boxTop, width: boxRight - boxLeft, height: boxBottom - boxTop }
    : null

  const selected = new Set(selectionOrigin.initial)
  for (const card of grid.querySelectorAll<HTMLElement>('[data-job-id]')) {
    const cardBounds = card.getBoundingClientRect()
    const cardLeft = cardBounds.left - bounds.left + scrollLeft
    const cardRight = cardBounds.right - bounds.left + scrollLeft
    const cardTop = cardBounds.top - bounds.top + scrollTop
    const cardBottom = cardBounds.bottom - bounds.top + scrollTop
    if (cardLeft < contentRight && cardRight > contentLeft && cardTop < contentBottom && cardBottom > contentTop) {
      const id = card.dataset.jobId
      if (id) selected.add(id)
    }
  }
  selectedJobIds.value = selected
}

function selectionEdgeSpeed(clientY: number, gridBounds: DOMRect) {
  const edge = 44
  const maxSpeed = 18
  if (clientY < gridBounds.top + edge) {
    return -Math.min(maxSpeed, Math.ceil((gridBounds.top + edge - clientY) / edge * maxSpeed))
  }
  if (clientY > gridBounds.bottom - edge) {
    return Math.min(maxSpeed, Math.ceil((clientY - gridBounds.bottom + edge) / edge * maxSpeed))
  }
  return 0
}

function startSelectionAutoScroll() {
  if (selectionScrollFrame !== null) {
    window.cancelAnimationFrame(selectionScrollFrame)
    selectionScrollFrame = null
  }
  if (!selectionOrigin || !selectionPointer || !resultGrid.value) return
  if (!selectionEdgeSpeed(selectionPointer.y, resultGrid.value.getBoundingClientRect())) return
  const step = () => {
    selectionScrollFrame = null
    if (!selectionOrigin || !selectionPointer || !resultGrid.value) return
    const speed = selectionEdgeSpeed(selectionPointer.y, resultGrid.value.getBoundingClientRect())
    if (!speed) return
    const previousScrollTop = resultGrid.value.scrollTop
    resultGrid.value.scrollTop += speed
    if (resultGrid.value.scrollTop === previousScrollTop) return
    updateResultSelectionAt(selectionPointer.x, selectionPointer.y)
    selectionScrollFrame = window.requestAnimationFrame(step)
  }
  selectionScrollFrame = window.requestAnimationFrame(step)
}

function moveResultSelection(event: PointerEvent) {
  if (!selectionOrigin || event.pointerId !== selectionOrigin.pointerId || !resultGrid.value) return
  const deltaX = event.clientX - selectionOrigin.clientX
  const deltaY = event.clientY - selectionOrigin.clientY
  if (!selectionMoved && Math.hypot(deltaX, deltaY) < 6) return
  selectionMoved = true
  document.body.classList.add('image-studio-drag-selecting')
  selectionPointer = { x: event.clientX, y: event.clientY }
  updateResultSelectionAt(event.clientX, event.clientY)
  startSelectionAutoScroll()
  window.getSelection()?.removeAllRanges()
  event.preventDefault()
}

function finishResultSelection() {
  if (!selectionOrigin) return
  if (selectionMoved) suppressCardClickUntil = Date.now() + 300
  selectionOrigin = null
  selectionMoved = false
  selectionPointer = null
  if (selectionScrollFrame !== null) {
    window.cancelAnimationFrame(selectionScrollFrame)
    selectionScrollFrame = null
  }
  selectionBox.value = null
  document.body.classList.remove('image-studio-drag-selecting')
  document.removeEventListener('pointermove', moveResultSelection, true)
  document.removeEventListener('pointerup', endResultSelection, true)
  document.removeEventListener('pointercancel', cancelResultSelection, true)
}

function endResultSelection(event: PointerEvent) {
  if (selectionOrigin?.pointerId === event.pointerId) finishResultSelection()
}

function cancelResultSelection(event: PointerEvent) {
  if (selectionOrigin?.pointerId === event.pointerId) finishResultSelection()
}

function onResultGridClick() {
  if (Date.now() < suppressCardClickUntil) return
  selectedJobIds.value = new Set()
}

function onResultImageClick(job: ImageJob, asset: ImageJob['assets'][number], event: MouseEvent) {
  if (Date.now() < suppressCardClickUntil) {
    event.preventDefault()
    event.stopPropagation()
    return
  }
  openJobImage(job, asset)
}

async function retrySelectedJobs() {
  const retryable = selectedJobs.value.filter((job) => ['failed', 'cancelled', 'timed_out'].includes(job.status) || job.status === 'succeeded' && job.outputs.some((output) => output.status === 'failed' || output.status === 'cancelled'))
  if (!retryable.length) return
  const created: ImageJob[] = []
  let failures = 0
  for (const job of retryable) {
    if (job.batch_jobs?.length) {
      try {
        const result = await retryCardJobs(job)
        created.push(...result.created)
        failures += result.failures
      } catch {
        failures += 1
      }
    } else {
      try {
        created.push(await retryImageJob(job.id, job.status === 'succeeded' ? 'failed' : 'all'))
      } catch {
        failures += 1
      }
    }
  }
  jobs.value = [...created, ...jobs.value].filter((job, index, all) => all.findIndex((item) => item.id === job.id) === index)
  selectedJobIds.value = new Set()
  await loadUsage()
  if (created.length) notifySuccess(`已重新提交 ${created.length} 个任务`)
  if (failures) notifyError(new Error(`${failures} 个任务重试失败`))
}

async function retryAllFailedJobs() {
  const targets = displayJobs.value.filter((job) => ['failed', 'cancelled', 'timed_out'].includes(job.status) || job.status === 'succeeded' && job.outputs.some((output) => output.status === 'failed' || output.status === 'cancelled'))
  if (!targets.length || bulkRetrying.value) return
  bulkRetrying.value = true
  const created: ImageJob[] = []
  let failures = 0
  for (const job of targets) {
    if (job.batch_jobs?.length) {
      try {
        const result = await retryCardJobs(job)
        created.push(...result.created)
        failures += result.failures
      } catch {
        failures += 1
      }
    } else {
      try {
        created.push(await retryImageJob(job.id, job.status === 'succeeded' ? 'failed' : 'all'))
      } catch {
        failures += 1
      }
    }
  }
  jobs.value = [...created, ...jobs.value].filter((job, index, all) => all.findIndex((item) => item.id === job.id) === index)
  await loadUsage()
  bulkRetrying.value = false
  if (failures) notifyError(new Error(`已提交 ${created.length} 个任务，${failures} 个提交失败`))
  else notifySuccess(`已重新提交 ${created.length} 个失败任务`)
}

async function clearPureFailedJobs() {
  const targets = displayJobs.value.filter((job) => !job.assets.length && ['failed', 'timed_out', 'cancelled'].includes(job.status))
  if (!targets.length || !await confirmAction(`清除 ${targets.length} 个纯失败任务？`, '清除纯失败任务')) return
  const rawIds = [...new Set((await Promise.all(targets.map((job) => fullChildrenOf(job)))).flatMap((children) => children.map((child) => child.id)))]
  try {
    const result = await bulkDeleteImageJobs(rawIds)
    await Promise.all([loadJobs(), loadUsage()])
    if (result.failed) notifyError(new Error(`已清除 ${targets.length} 个纯失败任务，${result.failed} 个子任务未能删除`))
    else notifySuccess(`已清除 ${targets.length} 个纯失败任务`)
  } catch (error) {
    notifyError(error)
  }
}

async function deleteSelectedJobs() {
  const selected = [...selectedJobs.value]
  if (!selected.length || !await confirmAction(`删除选中的 ${selected.length} 个任务及其图片？`, '批量删除')) return
  const rawIds = [...new Set((await Promise.all(selected.map((job) => fullChildrenOf(job)))).flatMap((children) => children.map((child) => child.id)))]
  const result = await bulkDeleteImageJobs(rawIds).catch((error) => {
    notifyError(error)
    return null
  })
  if (!result) return
  selectedJobIds.value = new Set()
  await Promise.all([loadJobs(), loadUsage()])
  if (result.deleted) notifySuccess(`已删除 ${selected.length} 个任务`)
  if (result.failed) notifyError(new Error(`${result.failed} 个任务删除失败`))
}

async function downloadSelectedJobs() {
  const assets = selectedJobs.value.flatMap((job) => job.assets)
  if (!assets.length || downloadingSelection.value) return
  if (assets.length === 1) {
    download(assets[0])
    return
  }
  downloadingSelection.value = true
  try {
    await downloadAssetsAsZip(assets, `temu-images-selected-${new Date().toISOString().slice(0, 10)}.zip`)
    notifySuccess(`已打包下载 ${assets.length} 张图片`)
  } catch (error) { notifyError(error) } finally { downloadingSelection.value = false }
}

async function submit() {
  const prompts = batchMode.value ? batchPrompts.value : [prompt.value.trim()]
  if (!prompts.length || prompts.some((item) => !item)) return notifyError(new Error('请输入提示词'))
  if (prompts.length > 10) return notifyError(new Error('批量提示词最多 10 条'))
  if (!usable.value) return notifyError(new Error(availability.value?.reason || '当前生图渠道暂不可用'))
  if (pendingReferenceUploads.value) return notifyError(new Error('参考图仍在处理中，请稍候'))
  if (batchMode.value && batch.value && ['active', 'paused', 'failed'].includes(batch.value.status)) return notifyError(new Error('当前还有未完成的批次，请先恢复、取消或等待完成'))
  submitting.value = true
  try {
    if (batchMode.value) {
      batch.value = await createImageBatch({
        prompts,
        prompt_counts: prompts.map((_item, index) => batchCounts.value[index] || count.value),
        negative_prompt: negativePrompt.value,
        model: model.value,
        size: size.value,
        quality: quality.value,
        output_format: outputFormat.value,
        count: count.value,
        references: references.value.filter((reference) => !reference.uploading).map((reference) => reference.id),
        mask_upload_id: mask.value?.id || null,
      }, crypto.randomUUID())
      mergeBatchJobs(batch.value)
      clearBatchDraft()
      notifySuccess(`已创建 1 个批量任务，将生成 ${prompts.reduce((sum, _item, index) => sum + Number(batchCounts.value[index] || count.value), 0)} 张图片`)
    } else {
      const job = await createImageJob({
        prompt: prompts[0],
        negative_prompt: negativePrompt.value,
        model: model.value,
        size: size.value,
        quality: quality.value,
        output_format: outputFormat.value,
        count: count.value,
        references: references.value.filter((reference) => !reference.uploading).map((reference) => reference.id),
        mask_upload_id: mask.value?.id || null,
      }, crypto.randomUUID())
      jobs.value.unshift(job)
      totalJobs.value += 1
      notifySuccess('生图任务已提交')
    }
    mobileSection.value = 'results'
    await loadUsage()
  } catch (error) { notifyError(error) } finally { submitting.value = false }
}

function mergeBatchJobs(value: ImageBatch) {
  const batchJobIds = new Set(value.jobs.map((job) => job.id))
  const map = new Map(jobs.value.filter((job) => !batchJobIds.has(job.id)).map((job) => [job.id, job]))
  const normalizedQuery = query.value.trim().toLocaleLowerCase()
  for (const job of value.jobs) {
    const matchesStatus = !status.value || job.status === status.value
    const matchesQuery = !normalizedQuery || [job.prompt, job.id, job.model].some((field) => field.toLocaleLowerCase().includes(normalizedQuery))
    if (matchesStatus && matchesQuery) map.set(job.id, job)
  }
  jobs.value = [...map.values()].sort((left, right) => right.created_at.localeCompare(left.created_at))
  totalJobs.value = Math.max(totalJobs.value, jobs.value.length)
  refreshOpenResult()
}

function aggregateBatchCard(batchId: string, children: ImageJob[], activeBatch: ImageBatch | null): ImageJob {
  const ordered = [...children].sort((left, right) => Number(left.params.batch_index || 0) - Number(right.params.batch_index || 0))
  const batchData = activeBatch?.id === batchId ? activeBatch : null
  const prompts = batchData?.prompts?.length ? batchData.prompts : ordered.map((job) => job.prompt)
  const promptCounts = batchData?.prompt_counts?.length === prompts.length
    ? batchData.prompt_counts
    : prompts.map((_item, index) => Math.max(1, Number(ordered[index]?.requested_images || 1)))
  const childByIndex = new Map(ordered.map((job) => [Number(job.params.batch_index || 0), job]))
  const outputs: ImageJob['outputs'] = []
  const assets: ImageJob['assets'] = []
  const previews: NonNullable<ImageJob['preview_images']> = []
  let globalIndex = 0

  for (let promptIndex = 0; promptIndex < prompts.length; promptIndex += 1) {
    const prompt = prompts[promptIndex]
    const imageCount = Math.max(1, Number(promptCounts[promptIndex] || 1))
    const child = childByIndex.get(promptIndex + 1)
    for (let slotIndex = 0; slotIndex < imageCount; slotIndex += 1) {
      const output = child?.outputs.find((item) => item.request_index === slotIndex)
      const asset = child?.assets.find((item) => item.sort_order === slotIndex)
      const preview = child?.preview_images?.find((item) => item.request_index === slotIndex)
      const cancelled = batchData?.status === 'cancelled' || child?.status === 'cancelled'
      const fallbackStatus = asset
        ? 'succeeded'
        : cancelled
          ? 'cancelled'
          : !child
            ? 'pending'
            : child.status === 'succeeded'
              ? 'failed'
              : 'pending'
      outputs.push({
        request_index: globalIndex,
        status: output?.status || fallbackStatus,
        asset_id: asset?.id || output?.asset_id || null,
        error_message: output?.error_message || (!asset ? child?.error_message || null : null),
        prompt,
      })
      if (asset) {
        assets.push({
          ...asset,
          sort_order: globalIndex,
          actual_params: { ...(asset.actual_params || {}), prompt },
        })
      }
      if (preview && !asset) {
        previews.push({ ...preview, request_index: globalIndex })
      }
      globalIndex += 1
    }
  }

  const terminalStatuses = new Set(['succeeded', 'failed', 'cancelled', 'timed_out'])
  const allChildrenCreated = ordered.length >= prompts.length
  const allOutputsTerminal = outputs.length > 0 && outputs.every((output) => terminalStatuses.has(output.status))
  const hasAssets = assets.length > 0
  const hasSuccessfulOutputs = outputs.some((output) => output.status === 'succeeded')
  let status = 'queued'
  if (batchData?.status === 'cancelled' || !hasAssets && allOutputsTerminal && outputs.every((output) => output.status === 'cancelled')) {
    status = 'cancelled'
  } else if (batchData?.status === 'paused') {
    status = ordered.some((job) => job.status === 'needs_review') ? 'needs_review' : 'paused'
  } else if (batchData?.status === 'failed') {
    status = hasAssets || hasSuccessfulOutputs ? 'succeeded' : 'failed'
  } else if (allChildrenCreated && allOutputsTerminal) {
    status = hasAssets || hasSuccessfulOutputs ? 'succeeded' : ordered.every((job) => job.status === 'cancelled') ? 'cancelled' : 'failed'
  } else if (ordered.some((job) => job.status === 'needs_review')) {
    status = 'needs_review'
  } else if (ordered.some((job) => job.status === 'running')) {
    status = 'running'
  } else if (batchData?.status === 'completed') {
    status = hasAssets || hasSuccessfulOutputs ? 'succeeded' : 'failed'
  }

  const completedOutputs = outputs.filter((output) => output.status !== 'pending').length
  const baseParams = ordered[0]?.params || batchData?.params || {}
  const finishedJobs = ordered.filter((job) => job.finished_at)
  const startedJobs = ordered.filter((job) => job.started_at)
  const firstJob = ordered[0]
  return {
    id: batchId,
    status,
    stage: status,
    prompt: prompts.length > 1 ? `${prompts[0]} 等 ${prompts.length} 条` : prompts[0] || '批量提示词',
    negative_prompt: firstJob?.negative_prompt || String(baseParams.negative_prompt || ''),
    params: {
      ...baseParams,
      batch_id: batchId,
      batch_prompts: prompts,
      batch_prompt_counts: promptCounts,
      batch_status: batchData?.status || status,
      batch_completed: batchData?.completed_jobs ?? ordered.filter((job) => terminalStatuses.has(job.status)).length,
      batch_total: prompts.length,
    },
    provider: firstJob?.provider || '',
    channel_id: firstJob?.channel_id || null,
    logical_model_id: firstJob?.logical_model_id || null,
    model: firstJob?.model || String(baseParams.model || ''),
    requested_images: globalIndex,
    progress: globalIndex ? Math.round(completedOutputs / globalIndex * 100) : 0,
    error_code: batchData?.last_error ? 'IMAGE_BATCH_FAILED' : firstJob?.error_code || null,
    error_message: batchData?.last_error || ordered.find((job) => job.error_message)?.error_message || null,
    retry_of_id: null,
    created_at: batchData?.created_at || firstJob?.created_at || new Date().toISOString(),
    updated_at: batchData?.updated_at || finishedJobs.reduce((latest, job) => job.updated_at > latest ? job.updated_at : latest, firstJob?.updated_at || ''),
    started_at: startedJobs.length ? startedJobs.map((job) => job.started_at!).sort()[0] : null,
    finished_at: allChildrenCreated && allOutputsTerminal
      ? finishedJobs.map((job) => job.finished_at!).sort().slice(-1)[0] || null
      : null,
    outputs,
    assets,
    preview_images: previews,
    batch_jobs: ordered,
  }
}

function collapseJobCards(rawJobs: ImageJob[], activeBatch: ImageBatch | null): ImageJob[] {
  const groups = new Map<string, ImageJob[]>()
  const cards: ImageJob[] = []
  for (const job of rawJobs) {
    const batchId = typeof job.params.batch_id === 'string' ? job.params.batch_id : ''
    if (!batchId) {
      cards.push(job)
      continue
    }
    groups.set(batchId, [...(groups.get(batchId) || []), job])
  }
  for (const [batchId, children] of groups) cards.push(aggregateBatchCard(batchId, children, activeBatch))
  return cards.sort((left, right) => right.created_at.localeCompare(left.created_at) || right.id.localeCompare(left.id))
}

function refreshOpenResult() {
  if (!activeResult.value) return
  const next = collapseJobCards(jobs.value, batch.value).find((job) => job.id === activeResult.value?.id)
  activeResult.value = next || null
}

function findAssetById(assetId: string) {
  for (const job of jobs.value) {
    const asset = job.assets.find((item) => item.id === assetId)
    if (asset) return asset
  }
  return null
}

async function fullChildrenOf(job: ImageJob) {
  if (!job.batch_jobs?.length) return [job]
  const batchId = String(job.params.batch_id || '')
  if (batchId) {
    try {
      const fullBatch = await getImageBatch(batchId)
      if (fullBatch?.jobs.length) return fullBatch.jobs
    } catch {
      // 读取完整批次失败时退回当前已加载的子任务
    }
  }
  return job.batch_jobs
}

function batchSize(job: ImageJob) {
  const prompts = job.params.batch_prompts
  return Math.max(1, Number(job.params.batch_size || (Array.isArray(prompts) ? prompts.length : 0) || 1))
}

async function retryCardJobs(job: ImageJob, failedOnly = false) {
  const children = await fullChildrenOf(job)
  const targets = children.filter((child) => {
    if (child.status === 'succeeded') return child.outputs.some((output) => output.status === 'failed' || output.status === 'cancelled')
    return ['failed', 'cancelled', 'timed_out'].includes(child.status)
  })
  if (!targets.length) {
    if (!failedOnly && job.status !== 'succeeded') throw new Error('当前任务状态不能重试')
    throw new Error('这个任务没有失败的图片需要补生成')
  }
  const created: ImageJob[] = []
  let failures = 0
  for (const child of targets) {
    const mode = child.status === 'succeeded' ? 'failed' : 'all'
    try {
      created.push(await retryImageJob(child.id, mode))
    } catch {
      failures += 1
    }
  }
  if (!created.length && failures) {
    throw new Error(`已重新提交 ${created.length} 个任务，${failures} 个提交失败`)
  }
  return { created, failures }
}

async function refreshBatch() {
  if (!batch.value || !['active', 'paused', 'failed'].includes(batch.value.status)) return
  try {
    const value = await getImageBatch(batch.value.id)
    if (value) { batch.value = value; mergeBatchJobs(value) }
  } catch (error) { notifyError(error) }
}

async function controlBatch(action: 'pause' | 'resume' | 'cancel') {
  if (!batch.value || batchControlPending.value) return
  batchControlPending.value = true
  try {
    batch.value = await controlImageBatch(batch.value.id, action)
    mergeBatchJobs(batch.value)
    notifySuccess(action === 'pause' ? '已暂停后续任务提交' : action === 'resume' ? '批次已恢复' : '已取消剩余提示词')
  } catch (error) { notifyError(error) } finally { batchControlPending.value = false }
}

function dismissBatch() {
  if (!batch.value) return
  dismissedBatchId.value = batch.value.id
  try {
    localStorage.setItem(batchDismissedKey, batch.value.id)
  } catch {
    // 本地存储不可用时只在当前页面隐藏
  }
}

async function cancel(job: ImageJob) {
  if (job.batch_jobs?.length) {
    const batchId = String(job.params.batch_id || '')
    if (!batchId) return
    try {
      const value = await controlImageBatch(batchId, 'cancel')
      batch.value = value
      mergeBatchJobs(value)
      await loadUsage()
      notifySuccess('已取消该批量任务')
    } catch (error) { notifyError(error) }
    return
  }
  try { Object.assign(job, await cancelImageJob(job.id)); await loadUsage(); notifySuccess('已提交取消请求') } catch (error) { notifyError(error) }
}

async function retry(job: ImageJob, failedOnly = false) {
  if (job.batch_jobs?.length) {
    try {
      const result = await retryCardJobs(job, failedOnly)
      if (result.created.length) {
        jobs.value = [...result.created, ...jobs.value].filter((item, index, all) => all.findIndex((candidate) => candidate.id === item.id) === index)
      }
      await loadUsage()
      if (result.created.length) notifySuccess(`已重新提交 ${result.created.length} 个提示词任务`)
      if (result.failures) notifyError(new Error(`${result.failures} 个提示词任务重试失败`))
    } catch (error) { notifyError(error) }
    return
  }
  try { const next = await retryImageJob(job.id, failedOnly ? 'failed' : 'all'); jobs.value.unshift(next); await loadUsage(); notifySuccess(failedOnly ? '已提交失败图片补生成' : '已重新提交') } catch (error) { notifyError(error) }
}

async function remove(job: ImageJob) {
  if (job.batch_jobs?.length) {
    if (!await confirmAction(`删除该批量任务及其 ${job.assets.length} 张图片？`, '确认删除批量任务')) return
    try {
      const rawIds = (await fullChildrenOf(job)).map((child) => child.id)
      const result = await bulkDeleteImageJobs(rawIds)
      if (activeResult.value?.id === job.id) activeResult.value = null
      await Promise.all([loadJobs(), loadUsage()])
      if (result.failed) notifyError(new Error(`批量任务已删除，但有 ${result.failed} 个子任务未能删除`))
      else notifySuccess('批量任务已删除')
    } catch (error) { notifyError(error) }
    return
  }
  if (!await confirmAction('删除该任务及其图片？', '确认删除')) return
  try { await deleteImageJob(job.id); jobs.value = jobs.value.filter((item) => item.id !== job.id); if (activeResult.value?.id === job.id) activeResult.value = null; await loadUsage() } catch (error) { notifyError(error) }
}

function download(asset: ImageJob['assets'][number]) {
  const link = document.createElement('a')
  link.href = asset.url
  link.download = `temu-image-${asset.id}.${asset.mime.split('/')[1] || 'png'}`
  document.body.appendChild(link)
  link.click()
  link.remove()
}

function imageFileExtension(mime: string) {
  return ({ 'image/png': 'png', 'image/jpeg': 'jpg', 'image/webp': 'webp' } as Record<string, string>)[mime] || 'png'
}

async function downloadAssetsAsZip(assets: ImageJob['assets'][number][], archiveName: string) {
  const files: Array<{ name: string; blob: Blob }> = []
  for (let index = 0; index < assets.length; index += 1) {
    const asset = assets[index]
    const response = await fetch(asset.url, { credentials: 'same-origin', cache: 'no-store' })
    if (!response.ok) throw new Error(`读取第 ${index + 1} 张图片失败（HTTP ${response.status}）`)
    const blob = await response.blob()
    if (!blob.size) throw new Error(`第 ${index + 1} 张图片内容为空`)
    files.push({
      name: `${String(index + 1).padStart(2, '0')}-${asset.id.slice(0, 8)}.${imageFileExtension(asset.mime)}`,
      blob,
    })
  }
  const archive = await createImageGalleryZip(files)
  downloadBlob(archive, archiveName)
}

async function downloadJobAssets(job: ImageJob) {
  if (!job.assets.length || downloadingJobIds.value.has(job.id)) return
  if (job.assets.length === 1) {
    download(job.assets[0])
    return
  }
  downloadingJobIds.value = new Set(downloadingJobIds.value).add(job.id)
  try {
    const ordered = [...job.assets].sort((left, right) => left.sort_order - right.sort_order)
    await downloadAssetsAsZip(ordered, `temu-images-${job.id.slice(0, 8)}.zip`)
    notifySuccess(`已打包下载 ${ordered.length} 张图片`)
  } catch (error) {
    notifyError(error)
  } finally {
    const pending = new Set(downloadingJobIds.value)
    pending.delete(job.id)
    downloadingJobIds.value = pending
  }
}

function durationLabel(job: ImageJob) {
  const start = new Date(job.started_at || job.created_at).getTime()
  const end = job.finished_at ? new Date(job.finished_at).getTime() : Date.now()
  const seconds = Math.max(0, Math.round((end - start) / 1000))
  if (seconds < 60) return `${seconds}s`
  const minutes = Math.floor(seconds / 60)
  const remainder = seconds % 60
  return `${minutes}m ${remainder}s`
}

function jobStatusLabel(job: ImageJob) {
  if (job.status === 'succeeded' && job.outputs.some((output) => output.status === 'failed' || output.status === 'cancelled')) return '部分成功'
  return ({ queued: '排队中', running: '生成中', paused: '已暂停', succeeded: '已完成', failed: '失败', timed_out: '超时', needs_review: '待确认', cancelled: '已取消' } as Record<string, string>)[job.status] || job.status
}

function qualityLabel(quality: string) {
  return ({ auto: '自动', low: '快速', medium: '标准', high: '高清' } as Record<string, string>)[quality] || quality
}

const sizeLabel = imageSizeLabel

function jobStatusType(job: ImageJob): 'success' | 'warning' | 'danger' | 'info' {
  if (job.status === 'failed' || job.status === 'timed_out') return 'danger'
  if (job.status === 'needs_review' || job.status === 'paused' || job.status === 'succeeded' && job.outputs.some((output) => output.status === 'failed' || output.status === 'cancelled')) return 'warning'
  if (job.status === 'queued' || job.status === 'running') return 'info'
  return 'success'
}

function startPolling() {
  timer = window.setInterval(() => { if (document.visibilityState === 'visible' && activeJobs.value.length) void refreshActiveJobs() }, 2000)
  batchTimer = window.setInterval(() => { if (document.visibilityState === 'visible') void refreshBatch() }, 2000)
}

onMounted(async () => {
  window.addEventListener('paste', onPaste)
  restoreBatchDraft()
  await loadAvailability()
  applyEditHandoff()
  await loadJobs()
  await loadPresets()
  await loadMaterials()
  try {
    batch.value = await getImageBatch()
    if (batch.value) mergeBatchJobs(batch.value)
  } catch (error) { notifyError(error) }
  startPolling()
})
onBeforeUnmount(() => {
  referenceUploadDisposed = true
  for (const reference of references.value) {
    if (reference.localUrl) URL.revokeObjectURL(reference.localUrl)
  }
  if (timer) window.clearInterval(timer)
  if (batchTimer) window.clearInterval(batchTimer)
  if (searchTimer) window.clearTimeout(searchTimer)
  finishResultSelection()
  window.removeEventListener('paste', onPaste)
})
</script>

<template>
  <div class="image-studio-page">
    <ImageWorkbenchModes active="free" />
    <div v-if="!configured" class="image-studio-notice">
      <el-icon><Setting /></el-icon><span>管理员尚未配置生图源。你可以先熟悉工作台，配置完成后即可提交真实任务。</span>
    </div>
    <div v-else-if="!usable" class="image-studio-notice is-warning">
      <el-icon><Setting /></el-icon><span>{{ availability?.reason || '生图渠道正在冷却，请稍后重试或联系管理员检查渠道。' }}</span>
    </div>

    <nav class="mobile-workspace-tabs" aria-label="生图工作区">
      <button type="button" :class="{ active: mobileSection === 'creator' }" :aria-pressed="mobileSection === 'creator'" @click="mobileSection = 'creator'">创作</button>
      <button type="button" :class="{ active: mobileSection === 'results' }" :aria-pressed="mobileSection === 'results'" @click="mobileSection = 'results'">结果{{ displayJobs.length ? ` · ${displayJobs.length}` : '' }}</button>
    </nav>

    <div class="image-studio-workspace" :class="`mobile-show-${mobileSection}`">
      <aside class="image-studio-creator">
        <div class="creator-panel-header">
          <div>
            <div class="studio-panel-title">创作灵感</div>
            <p>参考图和提示词只用于本次生成</p>
          </div>
          <div class="creator-panel-actions">
            <el-button size="small" :icon="Setting" @click="presetDialogVisible = true">预设</el-button>
            <span class="studio-counter">{{ Array.from(prompt).length }} / 8000</span>
          </div>
        </div>
        <div class="studio-block">
          <div class="studio-label-row"><label>参考图</label><span>{{ references.length }} / {{ policy.reference_max_count || 8 }}</span></div>
          <div class="reference-grid" @dragover.prevent>
            <div v-for="reference in references" :key="reference.id" class="reference-card" draggable="true" @dragstart="onReferenceDragStart(reference.id, $event)" @dragend="draggingReferenceId = null" @dragover.prevent @drop.stop="onReferenceDrop(reference.id, $event)">
              <el-image :src="reference.url" :alt="reference.filename" :preview-src-list="references.map((item) => item.url)" :initial-index="references.findIndex((item) => item.id === reference.id)" fit="cover" preview-teleported />
              <span v-if="reference.uploading" class="reference-uploading" aria-label="正在上传"><el-icon class="is-loading"><Loading /></el-icon></span>
              <button type="button" :aria-label="`移除参考图 ${reference.filename}`" @click="removeReference(reference.id)"><el-icon><Close /></el-icon></button>
            </div>
            <button v-if="references.length < (policy.reference_max_count || 8)" type="button" class="reference-add" aria-label="上传参考图" :disabled="!usable || !canUseReferences" @click="fileInput?.click()"><el-icon><UploadFilled /></el-icon></button>
            <el-button v-if="references.length < (policy.reference_max_count || 8)" class="material-library-trigger" :icon="Picture" :disabled="!usable || !canUseReferences" @click="openMaterialLibrary">素材库</el-button>
          </div>
          <input ref="fileInput" type="file" accept="image/png,image/jpeg,image/webp" multiple hidden @change="onFiles(($event.target as HTMLInputElement).files)" />
        </div>
        <div class="studio-block studio-prompt-block">
          <div class="studio-label-row"><label>提示词</label><span v-if="batchMode">用两个空行分隔，同一批次合并为一张任务卡片</span></div>
          <el-input v-model="prompt" type="textarea" :rows="5" resize="vertical" maxlength="8000" placeholder="描述主体、构图、光线、材质、风格和画面限制…" />
          <div class="prompt-tools">
            <el-button size="small" :type="batchMode ? 'primary' : 'default'" plain :disabled="!usable" @click="batchMode = !batchMode">{{ batchMode ? '批量模式' : '批量提示词' }}</el-button>
            <el-button size="small" text :disabled="!prompt" @click="prompt = ''">清空提示词</el-button>
            <el-button size="small" :disabled="references.length === 0 || !canUseMask" @click="maskEditorVisible = true">{{ mask ? '编辑遮罩' : '绘制遮罩' }}</el-button>
            <el-button size="small" :disabled="references.length === 0 || !canUseMask" @click="maskFileInput?.click()">上传遮罩</el-button>
            <el-tag v-if="mask" size="small" type="success">遮罩已上传</el-tag>
            <el-button v-if="mask" size="small" link type="danger" @click="mask = null">移除遮罩</el-button>
            <input ref="maskFileInput" type="file" accept="image/png,image/jpeg,image/webp" hidden @change="onMaskFiles(($event.target as HTMLInputElement).files)" />
          </div>
          <details class="prompt-advanced"><summary>负面提示词</summary><el-input v-model="negativePrompt" type="textarea" :rows="2" resize="vertical" placeholder="可选，用于排除不希望出现的元素" /></details>
        </div>
        <div class="studio-block">
          <div class="studio-label-row"><label>生成设置</label><span>按当前渠道能力自动适配</span></div>
          <div class="studio-form-grid">
            <label>模型<el-select v-model="model" :disabled="!usable"><el-option v-for="modelOption in studioModelOptions" :key="modelOption.value" :label="modelOption.label" :value="modelOption.value" /></el-select></label>
            <label>画面比例<el-select v-model="size" :disabled="!usable"><el-option v-for="item in studioSizes" :key="item" :label="sizeLabel(item)" :value="item" /></el-select></label>
            <label>质量<el-select v-model="quality" :disabled="!usable"><el-option v-for="item in studioQualities" :key="item" :label="qualityLabel(item)" :value="item" /></el-select></label>
          </div>
        </div>
        <div class="studio-block studio-submit-block">
          <div class="studio-output-settings">
            <label>格式<el-select v-model="outputFormat" :disabled="!usable"><el-option v-for="item in studioFormats" :key="item" :label="item.toUpperCase()" :value="item" /></el-select></label>
            <label v-if="!batchMode">单次数量<el-input-number v-model="count" :min="1" :max="maxImagesPerJob" :disabled="!usable" controls-position="right" /></label>
          </div>
          <div v-if="batchMode" class="batch-count-list">
            <div class="batch-count-row batch-count-labels"><span>提示词 · 每条生成张数</span><span></span></div>
            <div v-for="(item, index) in batchPrompts" :key="index" class="batch-count-row">
              <span :title="item">{{ index + 1 }}. {{ item }}</span>
              <el-input-number v-model="batchCounts[index]" :min="1" :max="maxImagesPerJob" :disabled="!usable" controls-position="right" />
            </div>
          </div>
          <div v-if="batchPanelVisible && batch" class="batch-inline-panel">
            <div class="batch-inline-heading">
              <div><strong>批次进度</strong><span>{{ batchFinishedJobs }} / {{ batch.prompts.length }} · {{ batch.status === 'active' ? '执行中' : batch.status === 'paused' ? '已暂停' : batch.status === 'completed' ? '已完成' : batch.status === 'cancelled' ? '已取消' : '执行失败' }}</span></div>
              <div class="batch-inline-actions">
                <el-button v-if="batch.status === 'active'" text size="small" :loading="batchControlPending" @click="controlBatch('pause')">暂停</el-button>
                <el-button v-if="batch.status === 'paused' || batch.status === 'failed'" text size="small" type="primary" :loading="batchControlPending" @click="controlBatch('resume')">恢复</el-button>
                <el-button v-if="['active', 'paused', 'failed'].includes(batch.status)" text size="small" type="danger" :loading="batchControlPending" @click="controlBatch('cancel')">取消剩余</el-button>
                <el-button text circle size="small" :icon="Close" aria-label="关闭批次进度" title="关闭批次进度" @click="dismissBatch" />
              </div>
            </div>
            <el-progress :percentage="batchProgress" :status="batch.status === 'failed' ? 'exception' : batch.status === 'completed' ? 'success' : undefined" :show-text="false" />
            <p v-if="batch.last_error" class="batch-error">{{ batch.last_error }}</p>
          </div>
          <div v-if="pointsRule.enabled" class="image-point-summary"><span>预计扣除 {{ estimatedPoints }} 分</span><span>当前余额 {{ usage?.points_balance || 0 }} 分</span><strong v-if="insufficientPoints">积分不足，请联系管理员充值</strong></div>
          <el-button class="studio-submit" type="primary" size="large" :loading="submitting" :disabled="!usable || insufficientPoints || pendingReferenceUploads" :icon="VideoPlay" @click="submit">{{ batchMode ? `合并为 1 个任务生成 · ${batchPrompts.length || 0} 条` : '开始生图' }}</el-button>
          <div v-if="batchDraft && batchDraft.prompt !== prompt" class="batch-draft-restore"><span>{{ batchDraftStorageAvailable ? '发现未提交的批量草稿' : '暂存功能当前不可用' }}</span><el-button size="small" text type="primary" @click="applyBatchDraft">恢复草稿</el-button></div>
        </div>
      </aside>

      <section class="image-studio-results">
        <div class="results-toolbar">
          <div class="results-toolbar-heading"><div><div class="studio-panel-title">生成结果</div><p>已加载 {{ displayJobs.length }} 个任务、{{ resultCount }} 张结果 · 运行中 {{ activeCardCount }}</p></div><div class="results-toolbar-tools"><el-button v-if="retryableFailureCount" :icon="Refresh" :disabled="bulkRetrying" @click="retryAllFailedJobs">重试失败任务 {{ retryableFailureCount }}</el-button><el-button v-if="pureFailedCount" :icon="Delete" @click="clearPureFailedJobs">清除纯失败 {{ pureFailedCount }}</el-button><span class="results-toolbar-icon-group"><el-button :icon="Setting" aria-label="图库设置" title="图库设置" @click="galleryDialogVisible = true" /><el-button :icon="Refresh" :loading="loading" aria-label="刷新结果" title="刷新结果" @click="loadJobs" /></span></div></div>
          <div class="results-toolbar-actions">
            <el-input v-model="query" :prefix-icon="Search" clearable placeholder="搜索提示词、模型或任务 ID" @keyup.enter="loadJobs" />
            <el-select v-model="status" clearable placeholder="全部状态"><el-option label="排队中" value="queued" /><el-option label="生成中" value="running" /><el-option label="已完成" value="succeeded" /><el-option label="失败" value="failed" /><el-option label="超时" value="timed_out" /><el-option label="待确认" value="needs_review" /><el-option label="已取消" value="cancelled" /></el-select>
          </div>
        </div>
        <div class="result-grid-shell">
          <div ref="resultGrid" v-loading="loading" class="result-grid" :class="{ 'has-selection': selectedJobIds.size }" @pointerdown="beginResultSelection" @click.self="onResultGridClick">
            <article v-for="job in displayJobs" :key="job.id" :data-job-id="job.id" class="result-job-card" :class="{ 'is-selected': selectedJobIds.has(job.id) }" @click="onJobCardClick(job, $event)">
            <div class="result-image-stage">
              <button v-if="job.assets.length" type="button" class="result-image-open" aria-label="预览生成图片" @click.stop="onResultImageClick(job, job.assets[0], $event)">
                <img class="result-image-preview" :src="job.assets[0].thumbnail_url || job.assets[0].url" alt="生成结果" loading="lazy" decoding="async" draggable="false" data-image-quick-menu="true" :data-image-job-id="job.id" :data-image-asset-id="job.assets[0].id" :data-image-original-src="job.assets[0].url" :data-image-mime="job.assets[0].mime" :data-image-output-count="job.assets.length" @dragstart.prevent @error="fallbackThumbnailToOriginal($event, job.assets[0].url)" />
              </button>
              <div v-else-if="job.status === 'running' && job.preview_images?.length" class="result-image-open is-live-preview">
                <img class="result-image-preview" :src="job.preview_images[0].url" alt="生成预览" decoding="async" draggable="false" @dragstart.prevent />
              </div>
              <div v-else class="result-placeholder">
                <el-icon v-if="['queued', 'running'].includes(job.status)" class="is-spinning"><Refresh /></el-icon>
                <el-icon v-else><Picture /></el-icon>
                <strong>{{ job.assets_cleaned ? '图片已清理' : job.status === 'running' ? '生成中' : job.status === 'queued' ? '排队中' : job.status === 'needs_review' ? '待确认' : job.status === 'timed_out' ? '任务超时' : job.status === 'failed' ? '生成失败' : '暂无结果' }}</strong>
                <span v-if="job.assets_cleaned">生成结果已超过保留期或被管理员清理</span>
                <span v-else-if="job.status === 'running'">{{ job.stage === 'running' ? '正在处理图片' : '正在提交任务' }}</span>
                <span v-else-if="job.error_message">{{ job.error_message }}</span>
                <el-progress v-if="['queued', 'running'].includes(job.status)" :percentage="job.progress || 8" :show-text="false" />
              </div>
              <div class="result-image-overlay">
                <el-tag v-if="job.status !== 'succeeded' || job.outputs.some((output) => output.status === 'failed' || output.status === 'cancelled')" size="small" :type="jobStatusType(job)">{{ jobStatusLabel(job) }}</el-tag>
                <span class="result-duration"><el-icon><Timer /></el-icon>{{ durationLabel(job) }}</span>
              </div>
              <span v-if="job.params.batch_id" class="result-image-count">{{ job.assets_cleaned ? '图片已清理' : `${job.assets.length} / ${job.requested_images} 张` }}</span>
              <span v-else-if="job.status === 'succeeded' && job.outputs.some((output) => output.status === 'failed' || output.status === 'cancelled')" class="result-image-count">成功 {{ job.assets.length }} · 失败 {{ job.outputs.filter((output) => output.status === 'failed' || output.status === 'cancelled').length }}</span>
              <span v-else-if="job.assets.length > 1" class="result-image-count">{{ job.assets.length }} 张</span>
              <span v-if="job.assets.length" class="result-image-hover"><el-icon><Picture /></el-icon>预览</span>
            </div>
            <div class="result-card-content">
              <p class="result-prompt" :title="job.prompt">{{ job.prompt }}</p>
              <div class="result-job-meta">
                <span class="result-model-wrap">
                  <small v-if="job.params.batch_id" class="result-job-badge is-batch">批量 {{ batchSize(job) }} 条</small>
                  <small v-if="job.params.retryMode === 'failed'" class="result-job-badge">补生成</small>
                  <small v-if="job.params.derivedFromId" class="result-job-badge is-neutral">编辑</small>
                  <small v-if="job.params.fallback_used" class="result-job-badge is-fallback">回退</small>
                  <span class="result-model-name">{{ String(job.params.logical_model_name || job.params.model || job.model) }}</span>
                </span>
                <span>{{ String(job.params.size || '1:1') }} · {{ qualityLabel(String(job.params.quality || 'auto')) }}</span>
              </div>
              <div class="result-job-actions">
                <el-button v-if="job.assets.length && !isJobMaterialized(job)" link :icon="FolderAdd" :loading="isJobMaterializing(job)" aria-label="全部加入素材库" title="全部加入素材库" @click.stop="saveJobAssetsToMaterials(job)" />
                <el-button v-if="job.assets.length" link :icon="Download" :loading="downloadingJobIds.has(job.id)" :aria-label="job.assets.length > 1 ? '打包下载全部图片' : '下载图片'" :title="job.assets.length > 1 ? '打包下载全部图片' : '下载图片'" @click.stop="downloadJobAssets(job)" />
                <el-button v-if="['queued', 'running'].includes(job.status)" link type="warning" :icon="Close" aria-label="取消任务" title="取消任务" @click.stop="cancel(job)" />
                <el-button v-if="job.status === 'succeeded' && job.outputs.some((output) => output.status === 'failed')" link type="warning" :icon="Refresh" aria-label="补生成失败图片" :title="`补生成 ${job.outputs.filter((output) => output.status === 'failed').length} 张失败图片`" @click.stop="retry(job, true)" />
                <el-button v-if="['failed', 'cancelled', 'timed_out'].includes(job.status)" link type="primary" :icon="Refresh" aria-label="重试任务" title="重试任务" @click.stop="retry(job)" />
                <el-button link type="danger" :icon="Delete" aria-label="删除任务" title="删除任务" @click.stop="remove(job)" />
              </div>
            </div>
            </article>
            <div v-if="!loading && !displayJobs.length" class="results-empty-canvas"><el-icon><Picture /></el-icon><strong>还没有生成结果</strong><span>写下提示词或添加参考图，第一张作品会出现在这里。</span></div>
            <div v-if="nextCursor || loadingMore" ref="loadMoreSentinel" class="load-more-sentinel">
              {{ loadingMore ? '正在加载更多任务…' : '继续下滑加载历史任务' }}
            </div>
          </div>
          <div v-if="selectionBox" class="result-selection-box" :style="{ left: `${selectionBox.left}px`, top: `${selectionBox.top}px`, width: `${selectionBox.width}px`, height: `${selectionBox.height}px` }" />
        </div>
        <div v-if="selectedJobIds.size" class="result-selection-toolbar" role="toolbar" aria-label="已选任务操作">
          <span>已选择 {{ selectedJobIds.size }} 个任务</span>
          <el-button text circle :icon="Close" aria-label="取消选择" title="取消选择" @click="selectedJobIds = new Set()" />
          <el-button text circle :icon="Check" aria-label="全选当前" title="全选当前" @click="selectedJobIds = new Set(jobs.map((job) => job.id))" />
          <el-button text circle :icon="Download" :loading="downloadingSelection" :disabled="!selectedJobs.some((job) => job.assets.length)" aria-label="打包下载选中" title="打包下载选中" @click="downloadSelectedJobs" />
          <el-button text circle :icon="Picture" :disabled="!selectedJobs.some((job) => job.assets.length)" aria-label="保存到素材库" title="保存到素材库" @click="saveSelectedJobsToMaterials" />
          <el-button v-if="retryableSelectedCount" text circle :icon="Refresh" aria-label="重试选中失败任务" title="重试选中失败任务" @click="retrySelectedJobs" />
          <el-button text circle type="danger" :icon="Delete" aria-label="删除选中" title="删除选中" @click="deleteSelectedJobs" />
        </div>
      </section>
    </div>

    <el-dialog v-model="presetDialogVisible" title="生图预设" width="min(980px, 94vw)" class="image-preset-dialog">
      <div class="preset-dialog-body">
        <p class="preset-dialog-subtitle">保存提示词、模型和参数组合。参考图与遮罩不会写入预设。</p>
        <div class="preset-save-current">
          <el-input v-model="newPresetName" maxlength="80" placeholder="预设名称，例如：白底产品主图" @keyup.enter="savePreset" />
          <el-button type="primary" :loading="presetLoading" :disabled="!prompt.trim() || !newPresetName.trim()" @click="savePreset">保存当前配置</el-button>
          <p v-if="!prompt.trim()">提示词为空，暂不能保存预设。</p>
        </div>
        <div v-loading="presetLoading" class="preset-card-grid">
          <article v-for="preset in visiblePresets" :key="preset.id" class="preset-card">
            <div class="preset-card-title">
              <strong :title="preset.name">{{ preset.name }}</strong>
              <el-button v-if="!preset.system" link type="danger" :icon="Delete" aria-label="删除预设" title="删除预设" @click="removePreset(preset.id)" />
            </div>
            <p :title="preset.prompt">{{ preset.prompt }}</p>
            <div class="preset-card-params">
              <span>{{ preset.model || '默认模型' }}</span><span>{{ preset.size }}</span><span>{{ preset.quality }}</span><span>{{ preset.count }} 张</span><span>{{ preset.output_format.toUpperCase() }}</span>
            </div>
            <div class="preset-card-actions">
              <el-button class="preset-apply-button" type="primary" plain @click="applyPreset(preset.id); presetDialogVisible = false">套用预设</el-button>
              <el-button v-if="!preset.system" :icon="EditPen" @click="openPresetEditor(preset)">编辑</el-button>
              <el-button v-if="!preset.system" :icon="Edit" @click="openRenamePreset(preset)">重命名</el-button>
            </div>
          </article>
          <el-empty v-if="!visiblePresets.length" description="还没有生图预设" />
        </div>
      </div>
    </el-dialog>

    <el-dialog v-model="presetEditorVisible" title="编辑生图预设" width="min(680px, 94vw)" class="image-preset-edit-dialog" :close-on-click-modal="false">
      <el-form label-position="top" class="preset-edit-form">
        <el-form-item label="预设名称"><el-input v-model="presetEditor.name" maxlength="80" placeholder="请输入预设名称" /></el-form-item>
        <el-form-item label="提示词"><el-input v-model="presetEditor.prompt" type="textarea" :rows="5" maxlength="8000" show-word-limit placeholder="请输入提示词" /></el-form-item>
        <el-form-item label="反向提示词"><el-input v-model="presetEditor.negative_prompt" type="textarea" :rows="2" maxlength="4000" placeholder="可选，用于排除不希望出现的元素" /></el-form-item>
        <div class="preset-edit-grid">
          <el-form-item label="模型"><el-select v-model="presetEditor.model" style="width: 100%" @change="normalizePresetEditorSelection"><el-option v-for="item in presetEditorModelOptions" :key="item.value" :label="item.label" :value="item.value" /></el-select></el-form-item>
          <el-form-item label="画面比例"><el-select v-model="presetEditor.size" style="width: 100%"><el-option v-for="item in presetEditorSizes" :key="item" :label="sizeLabel(item)" :value="item" /></el-select></el-form-item>
          <el-form-item label="画质"><el-select v-model="presetEditor.quality" style="width: 100%"><el-option v-for="item in presetEditorQualities" :key="item" :label="qualityLabel(item)" :value="item" /></el-select></el-form-item>
          <el-form-item label="格式"><el-select v-model="presetEditor.output_format" style="width: 100%"><el-option v-for="item in presetEditorFormats" :key="item" :label="item.toUpperCase()" :value="item" /></el-select></el-form-item>
          <el-form-item label="单次数量"><el-input-number v-model="presetEditor.count" :min="1" :max="presetEditorMaxCount" controls-position="right" style="width: 100%" /></el-form-item>
        </div>
      </el-form>
      <template #footer>
        <el-button @click="presetEditorVisible = false">取消</el-button>
        <el-button type="primary" :loading="presetEditorSaving" :disabled="!presetEditor.name.trim() || !presetEditor.prompt.trim()" @click="savePresetEditor">保存修改</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="renameDialogVisible" title="重命名预设" width="min(460px, 94vw)" class="image-preset-rename-dialog" :close-on-click-modal="false">
      <el-input v-model="renamePresetName" maxlength="80" show-word-limit placeholder="请输入新的预设名称" @keyup.enter="savePresetRename" />
      <template #footer>
        <el-button @click="renameDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="renamePresetLoading" :disabled="!renamePresetName.trim()" @click="savePresetRename">确认重命名</el-button>
      </template>
    </el-dialog>

    <el-dialog :model-value="Boolean(activeResult)" title="" width="min(900px, 94vw)" class="image-result-dialog" @update:model-value="(visible: boolean) => !visible && (activeResult = null)">
      <div v-if="activeResult" class="result-details">
        <div class="result-detail-preview">
          <div v-if="activeAsset" class="result-detail-image-tools">
            <span>{{ String(activeResult.params.size || '1:1') }}</span>
            <span>{{ activeAsset.width && activeAsset.height ? `${activeAsset.width}×${activeAsset.height}` : '生成图片' }}</span>
            <div>
              <el-button
                text
                :icon="activeAssetMaterialized ? Check : FolderAdd"
                :loading="activeAssetMaterializing"
                :disabled="activeAssetMaterialized || activeAssetMaterializing"
                :class="{ 'is-materialized': activeAssetMaterialized }"
                :aria-label="activeAssetMaterialized ? '当前图片已加入素材库' : '把当前图片加入素材库'"
                :title="activeAssetMaterialized ? '当前图片已加入素材库' : '把当前图片加入素材库'"
                @click="saveAssetToMaterials(activeAsset)"
              />
              <el-button
                v-if="activeResult.assets.length > 1 && !activeJobMaterialized"
                text
                :icon="FolderAdd"
                :loading="activeJobMaterializing"
                :disabled="activeJobMaterializing"
                aria-label="全部加入素材库"
                title="全部加入素材库"
                @click="saveJobAssetsToMaterials(activeResult)"
              />
              <el-button text :icon="Download" aria-label="下载当前图片" title="下载当前图片" @click="download(activeAsset)" />
            </div>
          </div>
          <div class="result-detail-stage">
            <button v-if="activeAsset" type="button" class="result-detail-image-open" aria-label="打开图片大图" @click="openJobImage(activeResult, activeAsset)">
              <img v-if="activeAsset.thumbnail_url" :key="`${activeAsset.id}-detail-thumbnail`" class="result-detail-output-image is-thumbnail" :src="activeAsset.thumbnail_url" alt="生成结果" decoding="async" data-image-quick-menu="true" :data-image-job-id="activeResult.id" :data-image-asset-id="activeAsset.id" :data-image-original-src="activeAsset.url" :data-image-mime="activeAsset.mime" :data-image-output-count="activeResult.assets.length" @error="fallbackThumbnailToOriginal($event, activeAsset.url)" />
              <img :key="`${activeAsset.id}-detail-original`" class="result-detail-output-image is-original" :class="{ 'is-ready': !activeAsset.thumbnail_url || activeDetailOriginalReady }" :src="activeAsset.url" alt="生成结果" decoding="async" data-image-quick-menu="true" :data-image-job-id="activeResult.id" :data-image-asset-id="activeAsset.id" :data-image-original-src="activeAsset.url" :data-image-mime="activeAsset.mime" :data-image-output-count="activeResult.assets.length" @load="onActiveDetailOriginalLoad(activeAsset.id)" @error="onActiveDetailOriginalError(activeAsset.id)" />
            </button>
            <div v-else-if="activePreview" class="result-detail-image-open is-live-preview">
              <img class="result-detail-output-image is-original is-ready" :src="activePreview.url" alt="生成预览" decoding="async" />
            </div>
            <div v-else class="result-detail-empty" :class="{ 'is-error': activeOutput?.status === 'failed' || activeOutput?.status === 'cancelled' || ['failed', 'timed_out', 'cancelled'].includes(activeResult.status) }">
              <el-icon><Close /></el-icon>
              <strong>{{ activeResult.assets_cleaned ? '图片已清理' : activeOutput?.status === 'failed' || activeOutput?.status === 'cancelled' ? `第 ${activeAssetIndex + 1} 张生成失败` : jobStatusLabel(activeResult) }}</strong>
              <span>{{ activeResult.assets_cleaned ? '生成结果已超过服务器保留期或被管理员清理，任务记录仍然保留。' : activeOutput?.error_message || activeResult.error_message || '这个任务暂时没有可查看的图片。' }}</span>
            </div>
            <template v-if="activeResultSlots.length > 1">
              <button type="button" class="result-detail-nav is-prev" aria-label="上一张图片" title="上一张图片" @click="moveActiveResult(-1)"><el-icon><ArrowLeft /></el-icon></button>
              <button type="button" class="result-detail-nav is-next" aria-label="下一张图片" title="下一张图片" @click="moveActiveResult(1)"><el-icon><ArrowRight /></el-icon></button>
              <span class="result-detail-position">{{ activeResultSlotPosition + 1 }} / {{ activeResultSlots.length }}</span>
            </template>
          </div>
          <div v-if="activeResultSlots.length > 1" ref="activeResultThumbnailStrip" class="result-detail-thumbnails" @wheel="onResultThumbnailWheel">
            <button v-for="slot in activeResultSlots" :key="`${activeResult.id}-${slot.index}`" type="button" :class="{ active: activeAssetIndex === slot.index }" :aria-label="slot.asset ? `查看第 ${slot.index + 1} 张图片` : `查看第 ${slot.index + 1} 张任务状态`" @click="activeAssetIndex = slot.index">
              <img v-if="slot.asset" :src="slot.asset.thumbnail_url || slot.asset.url" :alt="`结果 ${slot.index + 1}`" loading="lazy" decoding="async" data-image-quick-menu="true" :data-image-job-id="activeResult.id" :data-image-asset-id="slot.asset.id" :data-image-original-src="slot.asset.url" :data-image-mime="slot.asset.mime" :data-image-output-count="activeResult.assets.length" @error="fallbackThumbnailToOriginal($event, slot.asset.url)" />
              <img v-else-if="slot.preview" :src="slot.preview.url" :alt="`第 ${slot.index + 1} 张生成预览`" loading="lazy" decoding="async" />
              <el-icon v-else><Refresh v-if="['queued', 'running'].includes(activeResult.status) && slot.output?.status === 'pending'" /><Close v-else /></el-icon>
            </button>
          </div>
        </div>
        <div class="result-detail-info">
          <div class="result-detail-info-content">
            <div v-if="showActiveResultStatus" class="result-detail-status">
              <el-tag size="small" :type="jobStatusType(activeResult)">{{ jobStatusLabel(activeResult) }}</el-tag>
              <span v-if="activeResult.params.retryMode === 'failed'" class="result-detail-retry-badge">补生成失败图片</span>
            </div>
            <h3>输入内容<el-button text :icon="DocumentCopy" aria-label="复制提示词" title="复制提示词" @click="copyActivePrompt" /></h3>
            <p class="result-detail-prompt">{{ activePrompt }}</p>
            <h4>参数配置</h4>
            <div class="result-detail-source"><span>来源</span><strong>{{ activeResult.provider === 'fake' ? '本地演示' : 'OpenAI 兼容' }}<template v-if="activeResult.model"> · {{ activeResult.model }}</template></strong></div>
            <dl class="result-detail-meta">
              <div><dt>尺寸</dt><dd>{{ String(activeResult.params.size || '1:1') }}<template v-if="activeAsset?.width && activeAsset?.height"> · {{ activeAsset.width }}×{{ activeAsset.height }}</template></dd></div>
              <div><dt>质量</dt><dd>{{ qualityLabel(String(activeResult.params.quality || 'auto')) }}</dd></div>
              <div><dt>格式</dt><dd>{{ String(activeResult.params.output_format || activeAsset?.mime.replace('image/', '').toUpperCase() || 'PNG').toUpperCase() }}</dd></div>
              <div><dt>数量</dt><dd>{{ activeResult.requested_images }} 张</dd></div>
              <div v-if="activeResultPointsLabel"><dt>积分</dt><dd>{{ activeResultPointsLabel }}</dd></div>
              <div><dt>耗时</dt><dd>{{ durationLabel(activeResult) }}</dd></div>
            </dl>
            <p v-if="activeResult.negative_prompt" class="result-detail-negative"><span>反向提示词</span>{{ activeResult.negative_prompt }}</p>
            <p class="result-detail-created">创建于 {{ new Date(activeResult.created_at).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) }} · 耗时 {{ durationLabel(activeResult) }}</p>
          </div>
          <div class="result-detail-actions">
            <el-button type="primary" plain :icon="Refresh" @click="reuseActiveConfiguration">复用配置</el-button>
            <el-button v-if="activeAsset" type="success" plain :icon="MagicStick" @click="editActiveOutput">编辑输出</el-button>
            <el-button v-if="['queued', 'running'].includes(activeResult.status)" type="warning" plain :icon="Close" @click="cancel(activeResult)">取消</el-button>
            <el-button v-if="activeResult.status === 'succeeded' && activeResult.outputs.some((output) => output.status === 'failed')" type="warning" plain :icon="Refresh" @click="retry(activeResult, true)">补生成失败图片</el-button>
            <el-button v-else-if="['failed', 'cancelled', 'timed_out'].includes(activeResult.status)" type="warning" plain :icon="Refresh" @click="retry(activeResult)">重试</el-button>
            <el-button type="danger" plain :icon="Delete" @click="remove(activeResult)">删除任务</el-button>
          </div>
        </div>
      </div>
    </el-dialog>
    <ImageMaskEditor
      v-if="references[0]"
      v-model="maskEditorVisible"
      :image-url="references[0].url"
      :initial-mask-url="mask?.url"
      :saving="maskSaving"
      @save="saveDrawnMask"
    />
    <el-dialog v-model="materialDialogVisible" title="我的素材库" width="min(1280px, 94vw)" top="6vh" class="image-material-dialog" :close-on-click-modal="false">
      <p class="material-dialog-subtitle">保存常用参考图，最多选择 8 张加入当前任务。</p>
      <div class="material-dialog-toolbar">
        <div class="material-sort"><span>排序</span><el-radio-group v-model="materialSort" size="small" @change="loadMaterials"><el-radio-button value="recent">最近上传</el-radio-button><el-radio-button value="used">最近使用</el-radio-button></el-radio-group></div>
        <div class="material-toolbar-actions"><span>{{ materialTotal }}/500 张</span><el-button :icon="UploadFilled" :loading="materialUploading" @click="materialFileInput?.click()">上传素材</el-button><el-button :icon="Delete" :disabled="!selectedMaterialIds.size" @click="removeSelectedMaterials">批量清理</el-button><input ref="materialFileInput" type="file" accept="image/png,image/jpeg,image/webp" multiple hidden @change="uploadMaterialFiles(($event.target as HTMLInputElement).files)" /></div>
      </div>
      <div v-loading="materialLoading" class="material-library-grid">
        <button v-for="material in materialItems" :key="material.id" type="button" class="material-library-card" :class="{ selected: selectedMaterialIds.has(material.id) }" @click="toggleMaterialSelection(material.id)">
          <img :src="material.url" :alt="material.filename" /><span>{{ selectedMaterialIds.has(material.id) ? '已选择' : '素材' }}</span><i v-if="selectedMaterialIds.has(material.id)">✓</i>
        </button>
        <el-empty v-if="!materialLoading && !materialItems.length" description="素材库还是空的" />
      </div>
      <template #footer>
        <div class="material-dialog-footer"><span>已选择 <strong>{{ selectedMaterialIds.size }}</strong> 张 / 最多 8 张 · 已占用 {{ (materialTotalBytes / (1024 * 1024)).toFixed(1) }} MB</span><div><el-button :icon="Refresh" text @click="loadMaterials">刷新</el-button><el-button @click="materialDialogVisible = false">取消</el-button><el-button type="primary" :icon="Download" :disabled="!selectedMaterialIds.size" @click="useSelectedMaterials">确认选择</el-button></div></div>
      </template>
    </el-dialog>
    <ImageGalleryDialog
      v-model="galleryDialogVisible"
      :selected-job-ids="[...selectedJobIds]"
      :has-active-jobs="activeJobs.length > 0"
      @imported="loadJobs"
    />
    <ImageLightbox
      v-if="previewJob && previewAsset"
      :src="previewAsset.url"
      :alt="`${previewJob.prompt}（第 ${previewAssetIndex + 1} 张）`"
      :current="previewAssetIndex + 1"
      :total="previewAssets.length"
      :job-id="previewJob.id"
      :asset-id="previewAsset.id"
      :mime="previewAsset.mime"
      :output-count="previewAssets.length"
      :on-previous="previewAssets.length > 1 ? () => movePreviewAsset(-1) : undefined"
      :on-next="previewAssets.length > 1 ? () => movePreviewAsset(1) : undefined"
      :on-download="downloadPreviewAsset"
      @close="previewJob = null"
    />
    <ImageQuickMenu
      :materialized-asset-ids="materializedAssetIds"
      :materializing-asset-ids="materializingAssetIds"
      :on-download="(jobId: string, assetId: string) => {
        const asset = findAssetById(assetId)
        if (asset) download(asset)
      }"
      :on-download-all="(jobId: string) => {
        const job = displayJobs.find((item) => item.id === jobId)
        if (job) void downloadJobAssets(job)
      }"
      :on-add-reference="(jobId: string, assetId: string) => {
        const asset = findAssetById(assetId)
        if (asset) void addAssetAsReference(asset)
      }"
      :on-save-material="(jobId: string, assetId: string) => {
        const asset = findAssetById(assetId)
        if (asset) void saveAssetToMaterials(asset)
      }"
    />
  </div>
</template>

<style scoped>
.image-studio-page { min-height: 100%; display: flex; flex-direction: column; gap: 16px; }
.mobile-workspace-tabs { display: none; }
.image-studio-header { display: flex; justify-content: space-between; align-items: flex-start; gap: 20px; }
.image-studio-eyebrow { display: flex; align-items: center; gap: 6px; color: var(--primary); font-size: 12px; font-weight: 600; }
.image-studio-header h1 { margin: 6px 0 4px; font-size: 24px; }
.image-studio-header p { margin: 0; color: var(--text-muted); font-size: 13px; }
.creator-panel-header { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; padding-bottom: 14px; border-bottom: 1px solid var(--border); }
.creator-panel-header p { margin: 5px 0 0; color: var(--text-muted); font-size: 11px; }
.creator-panel-actions { display: flex; align-items: center; gap: 8px; }
.image-studio-header-actions, .results-filters, .result-job-actions, .studio-switch-row, .studio-count-row, .studio-label-row { display: flex; align-items: center; gap: 10px; }
.image-studio-header-actions { flex-wrap: wrap; justify-content: flex-end; }
.image-studio-notice { display: flex; align-items: center; gap: 8px; padding: 11px 14px; color: #8a4b00; background: var(--tb-color-warning-soft, #fbf1e6); border: 1px solid rgba(217, 119, 6, .24); border-radius: var(--tb-radius-md, 10px); font-size: 12.5px; }
.image-studio-notice.is-warning { color: #92400e; background: #fff4e5; border-color: rgba(217, 119, 6, .34); }
.image-studio-workspace { min-height: calc(100vh - 190px); display: grid; grid-template-columns: minmax(340px, 42%) minmax(0, 58%); gap: 16px; }
.image-studio-creator, .image-studio-results { min-height: 0; background: var(--tb-color-surface, #fff); border: 1px solid var(--tb-color-border, #e4e7ec); border-radius: var(--tb-radius-lg, 12px); box-shadow: var(--tb-shadow-sm, 0 1px 3px rgba(16, 24, 40, .06)); }
.image-studio-creator { padding: 20px; overflow: auto; }
.image-studio-results { position: relative; display: flex; flex-direction: column; overflow: hidden; }
.studio-panel-title { color: var(--text-strong); font-size: 16px; font-weight: 700; }
.studio-counter, .studio-label-row span, .results-toolbar p { color: var(--text-muted); font-size: 12px; }
.studio-label-row { justify-content: space-between; margin-bottom: 8px; }
.studio-label-row label, .studio-form-grid label { color: var(--text-regular); font-size: 12px; font-weight: 600; }
.studio-block { padding: 16px 0; border-bottom: 1px solid var(--border); }
.studio-prompt-block :deep(.el-textarea__inner) { min-height: 164px !important; }
.negative-prompt { margin-top: 10px; }
.prompt-tools { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
.reference-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; }
.reference-card, .reference-add { position: relative; aspect-ratio: 1; overflow: hidden; border: 1px dashed var(--border); border-radius: 8px; }
.reference-card { cursor: grab; }
.reference-card:active { cursor: grabbing; }
.reference-card img { width: 100%; height: 100%; object-fit: cover; }
.reference-card button { position: absolute; top: 4px; right: 4px; width: 22px; height: 22px; color: #fff; background: rgba(0,0,0,.6); border: 0; border-radius: 50%; cursor: pointer; }
.reference-uploading { position: absolute; bottom: 5px; left: 5px; display: grid; width: 22px; height: 22px; place-items: center; color: #fff; background: rgba(17,24,39,.72); border-radius: 50%; font-size: 12px; pointer-events: none; }
.reference-add { display: grid; place-items: center; gap: 4px; color: var(--text-muted); background: var(--surface-subtle); cursor: pointer; font-size: 11px; }
.mask-upload-row { display: flex; align-items: center; gap: 8px; margin-top: 10px; color: var(--text-regular); font-size: 12px; }
.studio-form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.studio-form-grid label { display: grid; gap: 6px; }
.studio-form-grid :deep(.el-select) { width: 100%; }
.studio-submit-block { display: grid; gap: 14px; border-bottom: 0; }
.preset-select-row, .preset-actions { display: flex; align-items: center; gap: 8px; }
.preset-select-row .el-select { min-width: 0; flex: 1; }
.preset-actions > .el-button { flex: 1; }
.preset-dialog-body { display: grid; gap: 16px; }
.preset-dialog-subtitle { margin: -8px 0 2px; color: var(--text-muted); font-size: 13px; }
.preset-save-current { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 8px; padding: 14px 0 18px; border-bottom: 1px solid var(--border); }
.preset-save-current p { grid-column: 1 / -1; margin: 0; color: var(--text-muted); font-size: 11px; }
.preset-card-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); align-content: start; gap: 12px; max-height: 56vh; overflow: auto; padding: 4px; }
.preset-card-grid :deep(.el-empty) { grid-column: 1 / -1; }
.preset-card { display: flex; min-width: 0; min-height: 190px; flex-direction: column; gap: 12px; padding: 16px; background: #fff; border: 1px solid var(--border); border-radius: 16px; box-shadow: 0 2px 8px rgba(16, 24, 40, .05); transition: border-color .18s ease, box-shadow .18s ease, transform .18s ease; }
.preset-card:hover { border-color: color-mix(in srgb, var(--primary) 28%, var(--border)); box-shadow: 0 10px 24px rgba(16, 24, 40, .09); transform: translateY(-1px); }
.preset-card-title, .preset-card-actions, .preset-card-params { display: flex; align-items: center; gap: 8px; }
.preset-card-title { align-items: flex-start; justify-content: space-between; gap: 6px; }
.preset-card-title strong { min-width: 0; overflow: hidden; color: var(--text-strong); font-size: 14px; font-weight: 600; line-height: 1.4; text-overflow: ellipsis; white-space: nowrap; }
.preset-card p { display: -webkit-box; min-height: 57px; margin: 0; overflow: hidden; color: var(--text-regular); font-size: 12px; line-height: 1.6; -webkit-box-orient: vertical; -webkit-line-clamp: 3; }
.preset-card-params { flex-wrap: wrap; color: var(--text-muted); font-size: 10px; }
.preset-card-params span { padding: 3px 7px; background: var(--surface-subtle); border-radius: 999px; white-space: nowrap; }
.preset-card-actions { justify-content: flex-start; gap: 6px; margin-top: auto; }
.preset-card-actions .el-button { margin: 0; padding-inline: 9px; border-radius: 9px; font-size: 12px; }
.preset-card-actions .preset-apply-button { min-width: 0; flex: 1; }
.preset-edit-form { display: grid; gap: 2px; }
.preset-edit-form :deep(.el-form-item) { margin-bottom: 16px; }
.preset-edit-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 14px; }
.studio-switch-row, .studio-count-row { justify-content: space-between; color: var(--text-regular); font-size: 13px; }
.batch-count-list { display: grid; gap: 8px; max-height: 220px; overflow: auto; }
.batch-count-row { display: grid; grid-template-columns: minmax(0, 1fr) 110px; align-items: center; gap: 10px; }
.batch-count-row span { overflow: hidden; color: var(--text-regular); font-size: 12px; text-overflow: ellipsis; white-space: nowrap; }
.batch-count-labels span { color: var(--text-muted); font-size: 11px; }
.batch-count-row :deep(.el-input-number) { width: 110px; }
.studio-submit { width: 100%; }
.results-toolbar { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px 16px; padding: 18px 20px; border-bottom: 1px solid var(--border); }
.results-toolbar-heading { display: flex; min-width: 0; flex: 1 0 100%; align-items: center; justify-content: space-between; gap: 10px; }
.results-toolbar-heading > div { min-width: 0; }
.results-toolbar-tools, .results-toolbar-icon-group { display: flex; align-items: center; gap: 8px; }
.results-toolbar-icon-group { gap: 2px; padding: 2px; border: 1px solid var(--border); border-radius: 8px; }
.results-toolbar-icon-group .el-button + .el-button { margin-left: 0; }
.results-toolbar p { margin: 4px 0 0; }
.batch-progress-panel { display: grid; gap: 10px; padding: 14px 20px; border-bottom: 1px solid var(--border); }
.batch-progress-heading, .batch-progress-actions { display: flex; align-items: center; gap: 10px; }
.batch-progress-heading { justify-content: space-between; }
.batch-progress-heading > div:first-child { display: flex; align-items: baseline; flex-wrap: wrap; gap: 10px; }
.batch-progress-heading strong { color: var(--text-strong); font-size: 13px; }
.batch-progress-heading span, .batch-error, .result-output-warning { color: var(--text-muted); font-size: 12px; }
.batch-error, .result-output-warning { margin: 0; color: var(--danger, #d92d20); }
.results-filters .el-input { width: 220px; }
.results-filters .el-select { width: 110px; }
.result-grid-shell { position: relative; display: flex; min-width: 0; min-height: 0; flex: 1; overflow: hidden; }
.result-grid { min-width: 0; min-height: 0; flex: 1; overflow: auto; overscroll-behavior: contain; scroll-padding-block: 12px; display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); grid-auto-rows: max-content; align-content: start; gap: 12px; padding: 16px; }
.load-more-sentinel { grid-column: 1 / -1; padding: 12px; color: var(--text-muted); font-size: 12px; text-align: center; }
.result-job-card { min-width: 0; overflow: hidden; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 9px; }
.result-job-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 10px 10px 8px; color: var(--text-muted); font-size: 11px; }
.result-images { display: grid; grid-template-columns: repeat(2, 1fr); gap: 4px; padding: 0 8px; }
.result-image-preview { display: block; width: 100%; height: auto; max-height: 320px; overflow: hidden; border-radius: 5px; background: var(--surface-subtle); cursor: zoom-in; }
.result-image-preview :deep(img) { display: block; width: 100%; height: auto; max-height: 320px; transition: transform .2s; }
.result-image-preview:hover :deep(img) { transform: scale(1.03); }
.image-preview-error { display: grid; height: 100%; place-items: center; color: var(--text-muted); font-size: 12px; }
.result-output-warning { margin: 0 10px 8px; }
.result-placeholder { min-height: 150px; display: grid; place-items: center; align-content: center; gap: 10px; padding: 14px; color: var(--text-muted); font-size: 12px; text-align: center; }
.result-placeholder .el-progress { width: 80%; }
.result-prompt { display: -webkit-box; min-height: 38px; margin: 10px; overflow: hidden; color: var(--text-regular); font-size: 12px; line-height: 1.55; -webkit-box-orient: vertical; -webkit-line-clamp: 2; }
.result-job-actions { justify-content: flex-end; padding: 4px 8px 8px; }
.image-studio-page { height: 100%; min-height: 0; gap: 8px; }
.image-mode-bar { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 7px 10px; background: var(--tb-color-surface, #fff); border: 1px solid var(--tb-color-border, #e4e7ec); border-radius: var(--tb-radius-lg, 12px); box-shadow: var(--tb-shadow-xs, 0 1px 2px rgba(16, 24, 40, .05)); color: var(--tb-color-text-muted, #667085); font-size: 12px; }
.image-mode-tabs { display: inline-flex; gap: 4px; padding: 3px; background: var(--tb-color-surface-subtle, #f8fafc); border: 1px solid var(--tb-color-border-subtle, #edf0f4); border-radius: var(--tb-radius-sm, 8px); }
.image-mode-tabs button { min-height: 28px; padding: 4px 12px; color: var(--tb-color-text-muted, #667085); background: transparent; border: 0; border-radius: 6px; cursor: pointer; font: inherit; font-weight: 500; transition: color var(--tb-motion-fast, 120ms) ease, background-color var(--tb-motion-fast, 120ms) ease, box-shadow var(--tb-motion-fast, 120ms) ease; }
.image-mode-tabs button:hover { color: var(--tb-color-text-strong, #101828); background: rgba(255, 255, 255, .7); }
.image-mode-tabs button:focus-visible { outline: 2px solid rgba(37, 99, 235, .32); outline-offset: 1px; }
.image-mode-tabs button.active { color: var(--tb-color-primary, #2563eb); background: #fff; box-shadow: var(--tb-shadow-xs, 0 1px 2px rgba(16, 24, 40, .05)); font-weight: 600; }
.image-studio-workspace { height: auto; min-height: 0; flex: 1; grid-template-columns: minmax(360px, 32%) minmax(0, 1fr); gap: 16px; }
.image-studio-creator { padding: 16px; }
.creator-panel-header { padding-bottom: 12px; }
.studio-block { padding: 12px 0; }
.studio-prompt-block :deep(.el-textarea__inner) { min-height: 116px !important; }
.studio-form-grid label:first-child { grid-column: 1 / -1; }
.studio-output-settings { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.studio-output-settings label { display: grid; gap: 6px; color: var(--text-regular); font-size: 12px; font-weight: 600; }
.studio-output-settings :deep(.el-select), .studio-output-settings :deep(.el-input-number) { width: 100%; }
.studio-submit-block { position: sticky; bottom: -16px; z-index: 2; padding: 14px 0 16px; background: #fff; }
.studio-submit { min-height: 48px; }
.image-point-summary { display: flex; align-items: center; justify-content: space-between; gap: 8px; color: var(--text-muted); font-size: 11px; }
.image-point-summary strong { color: var(--danger); font-weight: 600; }
.prompt-advanced { margin-top: 8px; color: var(--text-muted); font-size: 11px; }
.prompt-advanced summary { cursor: pointer; }
.prompt-advanced :deep(.el-textarea) { margin-top: 8px; }
.reference-card :deep(.el-image) { width: 100%; height: 100%; }
.reference-card :deep(.el-image__inner) { width: 100%; height: 100%; object-fit: cover; }
.reference-add { width: 100%; min-height: 44px; aspect-ratio: auto; border-style: dashed; }
.reference-add :deep(.el-icon) { font-size: 18px; }
.reference-add:disabled { opacity: .5; cursor: not-allowed; }
.material-library-trigger { min-height: 44px; border-style: dashed; font-weight: 500; }
.results-toolbar { padding: 14px 16px; }
.results-toolbar-actions { display: flex; width: 100%; min-width: 0; align-items: center; gap: 8px; }
.results-toolbar-actions .el-input { width: min(250px, 24vw); }
.results-toolbar-actions .el-select { width: 126px; }
.result-grid { position: relative; grid-template-columns: repeat(auto-fill, minmax(min(100%, 200px), 1fr)); gap: 10px; padding: 12px; }
.result-grid.has-selection { padding-bottom: 70px; }
.results-empty-canvas { grid-column: 1 / -1; display: grid; min-height: 360px; height: 100%; place-content: center; justify-items: center; gap: 14px; padding: 32px; color: var(--text-muted); border: 1px dashed var(--border); border-radius: 16px; text-align: center; }
.results-empty-canvas .el-icon { font-size: 36px; }
.results-empty-canvas strong { color: var(--text-strong); font-size: 16px; font-weight: 500; }
.results-empty-canvas span { font-size: 12px; }
.result-job-card { position: relative; min-width: 0; overflow: hidden; display: flex; flex-direction: column; background: var(--tb-color-surface, #fff); border: 1px solid var(--tb-color-border, #e4e7ec); border-radius: var(--tb-radius-lg, 12px); box-shadow: var(--tb-shadow-xs, 0 1px 2px rgba(16, 24, 40, .05)); cursor: pointer; user-select: none; transition: border-color var(--tb-motion-fast, 120ms) ease, box-shadow var(--tb-motion-base, 180ms) ease, transform var(--tb-motion-base, 180ms) var(--tb-ease-out, ease); }
.result-job-card:hover { border-color: rgba(37, 99, 235, .32); box-shadow: var(--tb-shadow-md, 0 8px 24px rgba(16, 24, 40, .08)); transform: translateY(-1px); }
.result-job-card.is-selected { border-color: var(--primary); box-shadow: 0 0 0 2px color-mix(in srgb, var(--primary) 22%, transparent), 0 10px 24px rgba(16,24,40,.10); }
.result-image-stage { position: relative; width: 100%; flex: 0 0 auto; overflow: hidden; aspect-ratio: 4 / 3; background: var(--surface-subtle); }
.result-image-open { display: block; width: 100%; height: 100%; overflow: hidden; padding: 0; background: transparent; border: 0; cursor: zoom-in; }
.result-image-open.is-live-preview { cursor: default; }
.result-image-preview { display: block; width: 100%; height: 100%; object-fit: cover; transition: transform .5s; }
.result-job-card:hover .result-image-preview { transform: scale(1.035); }
.result-image-overlay { position: absolute; inset: 8px 8px auto; display: flex; align-items: center; justify-content: space-between; gap: 8px; pointer-events: none; }
.result-duration { display: inline-flex; align-items: center; gap: 4px; padding: 2px 7px; color: #fff; background: rgba(0,0,0,.62); border-radius: 999px; font-size: 10px; }
.result-image-count { position: absolute; right: 8px; bottom: 8px; padding: 3px 7px; color: #fff; background: rgba(0,0,0,.68); border-radius: 999px; font-size: 10px; }
.result-image-hover { position: absolute; bottom: 8px; left: 8px; display: inline-flex; align-items: center; gap: 5px; padding: 4px 8px; color: #fff; background: rgba(0,0,0,.62); border-radius: 999px; font-size: 10px; opacity: 0; transition: opacity .18s; backdrop-filter: blur(8px); }
.result-job-card:hover .result-image-hover { opacity: 1; }
.result-card-content { display: flex; min-height: 98px; flex: 1 0 auto; flex-direction: column; gap: 6px; padding: 10px; }
.result-job-meta { display: flex; align-items: center; justify-content: space-between; gap: 8px; color: var(--text-muted); font-size: 10px; }
.result-job-meta span:first-child { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.result-model-wrap { display: flex; min-width: 0; align-items: center; gap: 4px; }
.result-model-name { min-width: 0; overflow: hidden; font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; text-overflow: ellipsis; white-space: nowrap; }
.result-job-badge { flex: 0 0 auto; padding: 1px 4px; color: #1d4ed8; background: #dbeafe; border-radius: 4px; font-size: 9px; font-weight: 600; line-height: 1.35; }
.result-job-badge.is-batch { color: #6d28d9; background: #ede9fe; }
.result-job-badge.is-neutral { color: var(--text-strong); background: var(--surface-subtle); }
.result-job-badge.is-fallback { color: #92400e; background: #fef3c7; }
.result-prompt { min-height: 0; margin: 0; color: var(--text-strong); font-size: 14px; font-weight: 500; line-height: 20px; -webkit-line-clamp: 1; }
.result-job-actions { justify-content: flex-end; margin-top: auto; padding-top: 6px; border-top: 1px solid var(--border); }
.result-details { display: grid; height: min(470px, 82dvh); min-height: 0; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); grid-template-rows: minmax(0, 1fr); margin: 0; overflow: hidden; }
.result-detail-preview { display: flex; min-width: 0; flex-direction: column; padding: 16px; background: color-mix(in srgb, var(--surface-subtle) 55%, #fff); border-right: 1px solid var(--border); }
.result-detail-image-tools { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
.result-detail-image-tools > span { padding: 2px 8px; color: #fff; background: rgb(113 113 122 / 80%); border-radius: 6px; font-size: 11px; font-weight: 500; }
.result-detail-image-tools > div { display: flex; gap: 4px; margin-left: auto; }
.result-detail-image-tools :deep(.el-button.is-materialized) { color: #047857; }
.result-detail-stage { position: relative; display: flex; min-width: 0; min-height: 0; flex: 1; }
.result-detail-image-open { position: relative; display: flex; width: 100%; min-height: 0; flex: 1; align-items: center; justify-content: center; overflow: hidden; padding: 0; background: #fff; border: 0; border-radius: 8px; cursor: zoom-in; }
.result-detail-image-open.is-live-preview { cursor: default; }
.result-detail-output-image { display: block; max-width: 100%; max-height: 100%; border-radius: 6px; object-fit: contain; transition: opacity .16s ease, transform .3s ease-out; }
.result-detail-output-image.is-thumbnail { position: absolute; inset: 0; width: auto; height: auto; margin: auto; }
.result-detail-output-image.is-original { position: relative; z-index: 1; opacity: 0; }
.result-detail-output-image.is-original.is-ready { opacity: 1; }
.result-detail-image-open:hover .result-detail-output-image { transform: scale(1.008); }
.result-detail-empty { display: grid; min-height: 0; flex: 1; place-content: center; justify-items: center; gap: 10px; padding: 24px; color: var(--text-muted); background: #fff; border: 1px dashed var(--border); border-radius: 8px; text-align: center; }
.result-detail-empty.is-error { color: #b91c1c; background: rgb(239 68 68 / 5%); border-color: rgb(239 68 68 / 30%); }
.result-detail-empty .el-icon { font-size: 32px; }
.result-detail-empty strong { color: var(--text-strong); font-size: 14px; font-weight: 500; }
.result-detail-empty.is-error strong, .result-detail-empty.is-error span { color: inherit; }
.result-detail-empty span { max-width: 420px; color: var(--text-muted); font-size: 12px; line-height: 1.6; overflow-wrap: anywhere; }
.result-detail-nav { position: absolute; top: 50%; z-index: 4; display: grid; width: 34px; height: 34px; place-items: center; padding: 0; color: #fff; background: rgb(82 82 91 / 58%); border: 0; border-radius: 50%; cursor: pointer; transform: translateY(-50%); transition: background .18s, transform .18s; backdrop-filter: blur(6px); }
.result-detail-nav:hover { background: rgb(63 63 70 / 78%); transform: translateY(-50%) scale(1.06); }
.result-detail-nav.is-prev { left: 10px; }
.result-detail-nav.is-next { right: 10px; }
.result-detail-position { position: absolute; bottom: 10px; left: 50%; z-index: 4; padding: 3px 9px; color: #fff; background: rgb(63 63 70 / 65%); border-radius: 999px; font-size: 11px; line-height: 1.4; transform: translateX(-50%); backdrop-filter: blur(6px); }
.result-detail-thumbnails { position: relative; display: flex; gap: 8px; margin-top: 10px; overflow-x: auto; overscroll-behavior-x: contain; scroll-behavior: smooth; scrollbar-width: none; }
.result-detail-thumbnails::-webkit-scrollbar { display: none; }
.result-detail-thumbnails button { display: grid; width: 58px; height: 58px; flex: 0 0 auto; place-items: center; overflow: hidden; padding: 0; color: var(--text-muted); background: #fff; border: 1px solid var(--border); border-radius: 6px; cursor: pointer; }
.result-detail-thumbnails button.active { border-color: var(--primary); box-shadow: 0 0 0 1px var(--primary); }
.result-detail-thumbnails img { width: 100%; height: 100%; object-fit: cover; }
.result-detail-info { display: flex; min-width: 0; min-height: 0; flex-direction: column; overflow: hidden; padding: 24px 24px 20px; }
.result-detail-info-content { min-height: 0; flex: 1; overflow-y: auto; padding-right: 4px; }
.result-detail-status { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-bottom: 8px; padding-right: 36px; }
.result-detail-retry-badge { padding: 2px 8px; color: #1d4ed8; background: rgb(59 130 246 / 10%); border: 1px solid rgb(59 130 246 / 30%); border-radius: 999px; font-size: 11px; font-weight: 500; }
.result-detail-info h3 { display: flex; align-items: center; gap: 6px; margin: 0; color: var(--text-strong); font-size: 16px; font-weight: 600; }
.result-detail-prompt { margin: 12px 0 24px; color: var(--text-regular); font-size: 14px; line-height: 24px; overflow-wrap: anywhere; white-space: pre-wrap; }
.result-detail-negative { display: grid; gap: 5px; margin: 16px 0 0; color: var(--text-regular); font-size: 12px; line-height: 1.6; overflow-wrap: anywhere; }
.result-detail-negative span { color: var(--text-muted); }
.result-detail-info h4 { margin: 0 0 12px; color: var(--text-muted); font-size: 12px; font-weight: 500; letter-spacing: .05em; }
.result-detail-source { display: grid; gap: 4px; margin-bottom: 18px; }
.result-detail-source span, .result-detail-meta dt { color: var(--text-muted); font-size: 11px; }
.result-detail-source strong { color: var(--text-strong); font-size: 13px; font-weight: 500; }
.result-detail-meta { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); column-gap: 24px; row-gap: 20px; margin: 0; }
.result-detail-meta div { display: grid; gap: 4px; }
.result-detail-meta dd { margin: 0; color: var(--text-strong); font-size: 13px; }
.result-detail-created { margin: 24px 0 0; color: var(--text-muted); font-size: 12px; }
.result-detail-actions { display: flex; flex: 0 0 auto; gap: 8px; margin-top: 0; padding-top: 16px; border-top: 1px solid var(--border); }
.result-detail-actions .el-button { min-width: 0; max-width: 120px; height: 44px; flex: 1 1 0; margin: 0; border-radius: 12px; }
.result-detail-actions :deep(.el-button.is-plain) { border-color: transparent; }
.result-detail-actions :deep(.el-button--primary.is-plain) { color: #2563eb; background: rgb(59 130 246 / 10%); }
.result-detail-actions :deep(.el-button--primary.is-plain:hover) { color: #1d4ed8; background: rgb(59 130 246 / 15%); }
.result-detail-actions :deep(.el-button--success.is-plain) { color: #047857; background: rgb(16 185 129 / 10%); }
.result-detail-actions :deep(.el-button--success.is-plain:hover) { color: #065f46; background: rgb(16 185 129 / 15%); }
.result-detail-actions :deep(.el-button--warning.is-plain) { color: #b45309; background: rgb(245 158 11 / 10%); }
.result-detail-actions :deep(.el-button--warning.is-plain:hover) { color: #92400e; background: rgb(245 158 11 / 15%); }
.result-detail-actions :deep(.el-button--danger.is-plain) { color: #dc2626; background: rgb(239 68 68 / 10%); }
.result-detail-actions :deep(.el-button--danger.is-plain:hover) { color: #b91c1c; background: rgb(239 68 68 / 15%); }
.material-dialog-subtitle { margin: -8px 0 16px; color: var(--text-muted); font-size: 13px; }
.material-dialog-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 14px 0; border-top: 1px solid var(--border); border-bottom: 1px solid var(--border); }
.material-sort, .material-toolbar-actions, .material-dialog-footer, .material-dialog-footer > div { display: flex; align-items: center; gap: 10px; }
.material-sort > span, .material-toolbar-actions > span { color: var(--text-muted); font-size: 12px; }
.material-toolbar-actions { flex-wrap: wrap; justify-content: flex-end; }
.material-library-grid { display: grid; max-height: 56vh; min-height: 240px; grid-template-columns: repeat(5, minmax(0, 1fr)); align-content: start; gap: 12px; overflow: auto; padding: 18px 2px; }
.material-library-card { position: relative; min-width: 0; overflow: hidden; aspect-ratio: 1; padding: 0; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 14px; cursor: pointer; }
.material-library-card img { display: block; width: 100%; height: 100%; object-fit: cover; transition: transform .2s; }
.material-library-card:hover img { transform: scale(1.04); }
.material-library-card > span { position: absolute; bottom: 0; left: 0; padding: 4px 8px; color: #fff; background: linear-gradient(transparent, rgba(0,0,0,.65)); font-size: 11px; }
.material-library-card i { position: absolute; top: 8px; right: 8px; display: grid; width: 24px; height: 24px; place-items: center; color: #fff; background: var(--primary); border-radius: 50%; font-size: 13px; font-style: normal; }
.material-library-card.selected { box-shadow: 0 0 0 3px var(--primary); }
.material-library-grid :deep(.el-empty) { grid-column: 1 / -1; justify-self: center; }
.material-dialog-footer { justify-content: space-between; color: var(--text-regular); font-size: 13px; }
.material-dialog-footer strong { color: var(--primary); }
:global(.el-dialog.image-result-dialog) { overflow: hidden; padding: 0; border-radius: 24px; }
:global(.image-result-dialog .el-dialog__header) { position: absolute; top: 0; right: 0; z-index: 3; margin: 0; padding: 12px; }
:global(.image-result-dialog .el-dialog__body) { padding: 0; }
:global(.image-material-dialog .el-dialog__body) { padding-top: 14px; }
.result-placeholder { height: 100%; min-height: 0; }
.result-placeholder strong { color: var(--text-strong); font-size: 13px; }
.result-placeholder > span { display: -webkit-box; max-width: 100%; overflow: hidden; line-height: 1.5; text-overflow: ellipsis; white-space: normal; -webkit-box-orient: vertical; -webkit-line-clamp: 3; }
.result-placeholder .is-spinning { animation: image-studio-spin 1.2s linear infinite; }
@keyframes image-studio-spin { to { transform: rotate(360deg); } }
.result-selection-box { position: absolute; z-index: 3; box-sizing: border-box; pointer-events: none; background: color-mix(in srgb, var(--primary) 14%, transparent); border: 1px solid color-mix(in srgb, var(--primary) 60%, transparent); }
.result-selection-toolbar { position: absolute; bottom: 14px; left: 50%; z-index: 6; display: flex; align-items: center; gap: 4px; width: max-content; max-width: calc(100% - 24px); margin: 0; padding: 4px 8px; color: var(--text-strong); background: rgba(255,255,255,.94); border: 1px solid var(--border); border-radius: 999px; box-shadow: 0 12px 32px rgba(16,24,40,.16); backdrop-filter: blur(12px); font-size: 11px; transform: translateX(-50%); }
:global(body.image-studio-drag-selecting), :global(body.image-studio-drag-selecting *) { user-select: none !important; }
:global(body.image-studio-drag-selecting) .result-grid { cursor: crosshair; }
.batch-inline-panel { display: grid; gap: 8px; padding: 10px; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 8px; }
.batch-inline-heading { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; }
.batch-inline-heading > div:first-child { display: flex; flex-wrap: wrap; align-items: baseline; gap: 8px; }
.batch-inline-heading strong { color: var(--text-strong); font-size: 12px; }
.batch-inline-heading span, .batch-error { color: var(--text-muted); font-size: 11px; }
.batch-inline-actions { display: flex; gap: 2px; }
.batch-draft-restore { display: flex; align-items: center; justify-content: space-between; gap: 8px; color: var(--text-muted); font-size: 11px; }
@media (max-width: 1120px) and (min-width: 901px) { .image-studio-workspace { grid-template-columns: 360px minmax(0, 1fr); }.results-toolbar { align-items: flex-start; flex-direction: column; }.results-toolbar-actions { width: 100%; }.results-toolbar-actions .el-input { min-width: 0; flex: 1; } }
@media (max-width: 900px) and (min-width: 781px) { .image-studio-workspace { grid-template-columns: 300px minmax(0, 1fr); }.results-toolbar { align-items: flex-start; flex-direction: column; gap: 8px; }.results-toolbar-actions { width: 100%; }.results-toolbar-actions .el-input { min-width: 0; flex: 1; width: auto; } }
@media (max-width: 780px) {
  .image-studio-page { height: 100%; min-height: 0; gap: 8px; }
  .image-mode-bar > span { display: none; }
  .image-studio-notice { padding: 9px 11px; font-size: 11px; }
  .mobile-workspace-tabs { display: grid; flex: 0 0 auto; grid-template-columns: 1fr 1fr; gap: 4px; padding: 4px; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 9px; }
  .mobile-workspace-tabs button { min-height: 34px; color: var(--text-muted); background: transparent; border: 0; border-radius: 6px; font: inherit; font-size: 12px; cursor: pointer; }
  .mobile-workspace-tabs button.active { color: var(--primary); background: #fff; box-shadow: 0 1px 3px rgba(16,24,40,.12); font-weight: 600; }
  .image-studio-workspace { flex: 1; min-height: 0; display: flex; }
  .image-studio-workspace.mobile-show-creator .image-studio-results, .image-studio-workspace.mobile-show-results .image-studio-creator { display: none; }
  .image-studio-creator, .image-studio-results { width: 100%; min-height: 0; max-height: none; flex: 1; }
  .studio-submit-block { position: sticky; bottom: -1px; z-index: 2; padding: 12px 0 4px; background: #fff; }
  .results-toolbar { align-items: stretch; flex-direction: column; gap: 8px; padding: 12px; }
  .results-toolbar-actions { width: 100%; }
  .results-toolbar-actions .el-input { min-width: 0; flex: 1; width: auto; }
  .results-toolbar-actions .el-select { width: 112px; }
  .result-grid { grid-template-columns: repeat(auto-fill, minmax(min(100%, 170px), 1fr)); gap: 8px; padding: 9px; }
  .result-card-content { min-height: 98px; padding: 8px; }
  .result-job-actions .el-button { padding-inline: 5px; }
  .result-selection-toolbar { bottom: 8px; }
  .preset-edit-grid { grid-template-columns: 1fr; }
  .result-details { height: 82dvh; grid-template-columns: 1fr; grid-template-rows: minmax(220px, 38dvh) minmax(0, 1fr); overflow: hidden; }
  .result-detail-preview { min-height: 0; padding: 12px; border-right: 0; border-bottom: 1px solid var(--border); }
  .result-detail-image-open { max-height: 52vh; min-height: 35vh; flex: 0 1 auto; }
  .result-detail-info { min-height: 0; overflow: hidden; padding: 20px 20px 16px; }
  .material-dialog-toolbar, .material-dialog-footer { align-items: stretch; flex-direction: column; }
  .material-toolbar-actions { justify-content: flex-start; }
  .material-library-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .preset-save-current { grid-template-columns: 1fr; }
  .preset-save-current p { grid-column: auto; }
  .preset-card-grid { grid-template-columns: 1fr; }
}
</style>
