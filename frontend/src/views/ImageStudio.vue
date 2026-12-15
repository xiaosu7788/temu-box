<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Delete, Download, Picture, Refresh, Search, Setting, UploadFilled, VideoPlay } from '@element-plus/icons-vue'
import { cancelImageJob, controlImageBatch, createImageBatch, createImageJob, createImagePreset, deleteImageJob, deleteImagePreset, getImageAvailability, getImageBatch, getImageJob, getImageJobs, getImagePresets, getImageUsage, retryImageJob, updateImagePreset, uploadImageReference } from '../api'
import type { ImageBatch, ImageJob, ImagePreset, ImagePresetPayload, ImageUsage } from '../api'
import { confirmAction, notifyError, notifySuccess, promptText } from '../feedback'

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
const activeResult = ref<ImageJob | null>(null)
const presets = ref<ImagePreset[]>([])
const selectedPresetId = ref('')
const presetLoading = ref(false)
const references = ref<Array<{ id: string; url: string; filename: string; mime: string }>>([])
const mask = ref<{ id: string; url: string; filename: string; mime: string } | null>(null)
const draggingReferenceId = ref<string | null>(null)
const mobileSection = ref<'creator' | 'results'>('creator')
const query = ref('')
const status = ref('')
const fileInput = ref<HTMLInputElement | null>(null)
const maskFileInput = ref<HTMLInputElement | null>(null)
const resultGrid = ref<HTMLDivElement | null>(null)
const loadMoreSentinel = ref<HTMLDivElement | null>(null)
let timer: number | undefined
let batchTimer: number | undefined

const configured = computed(() => availability.value?.configured === true)
const policy = computed(() => availability.value?.policy || { max_images_per_job: 4, reference_max_count: 8 })
const batchPrompts = computed(() => batchMode.value ? prompt.value.split(/\r?\n(?:[ \t]*\r?\n)+/).map((item) => item.trim()).filter(Boolean) : [])
const activeJobs = computed(() => jobs.value.filter((job) => ['queued', 'running'].includes(job.status)))
const resultCount = computed(() => jobs.value.reduce((total, job) => total + job.assets.length, 0))
const batchFinishedJobs = computed(() => batch.value?.completed_jobs || 0)
const batchProgress = computed(() => batch.value?.prompts.length ? Math.round(batchFinishedJobs.value / batch.value.prompts.length * 100) : 0)
const selectedPreset = computed(() => presets.value.find((item) => item.id === selectedPresetId.value) || null)

watch(batchPrompts, (prompts) => {
  batchCounts.value = prompts.map((_item, index) => batchCounts.value[index] || count.value)
})

async function loadAvailability() {
  try {
    availability.value = await getImageAvailability()
    if (availability.value.configured && !model.value) model.value = availability.value.model
  } catch (error) { notifyError(error) }
}

async function loadUsage() {
  try { usage.value = await getImageUsage() } catch (error) { notifyError(error) }
}

async function loadPresets() {
  try { presets.value = await getImagePresets() } catch (error) { notifyError(error) }
}

async function loadJobs() {
  loading.value = true
  try {
    const data = await getImageJobs({ query: query.value, status: status.value, limit: 20 })
    jobs.value = data.items
    totalJobs.value = data.total
    nextCursor.value = data.next_cursor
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
  } catch (error) { notifyError(error) } finally { loadingMore.value = false }
}

async function refreshActiveJobs() {
  const activeIds = activeJobs.value.map((job) => job.id)
  if (!activeIds.length) return
  const results = await Promise.allSettled(activeIds.map((id) => getImageJob(id)))
  const updates = new Map(results.flatMap((result) => result.status === 'fulfilled' ? [[result.value.id, result.value] as const] : []))
  if (updates.size) {
    jobs.value = jobs.value.map((job) => updates.get(job.id) || job)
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

async function uploadReference(file: File) {
  if (references.value.length >= Number(policy.value.reference_max_count || 8)) return notifyError(new Error('参考图数量已达到上限'))
  try {
    const data = await uploadImageReference(file)
    references.value.push({ id: data.id, url: data.url, filename: data.filename, mime: data.mime })
  } catch (error) { notifyError(error) }
}

async function uploadMask(file: File) {
  if (!file.type.startsWith('image/')) return notifyError(new Error('遮罩必须是图片文件'))
  try {
    const data = await uploadImageReference(file)
    mask.value = { id: data.id, url: data.url, filename: data.filename, mime: data.mime }
  } catch (error) { notifyError(error) }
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

function savedPresetPayload(preset: ImagePreset, name = preset.name): ImagePresetPayload {
  return {
    name,
    prompt: preset.prompt,
    negative_prompt: preset.negative_prompt,
    model: preset.model,
    size: preset.size,
    quality: preset.quality,
    output_format: preset.output_format,
    count: preset.count,
  }
}

async function savePreset() {
  if (!prompt.value.trim()) return notifyError(new Error('请输入提示词后再保存预设'))
  const name = await promptText('保存当前提示词与生成参数', '保存生图预设', { placeholder: '例如：白底产品主图' })
  if (!name) return
  presetLoading.value = true
  try {
    const item = await createImagePreset(presetPayload(name))
    presets.value = [item, ...presets.value.filter((preset) => preset.id !== item.id)]
    selectedPresetId.value = item.id
    notifySuccess('生图预设已保存')
  } catch (error) { notifyError(error) } finally { presetLoading.value = false }
}

async function updateSelectedPreset() {
  const preset = selectedPreset.value
  if (!preset || preset.system) return
  presetLoading.value = true
  try {
    const item = await updateImagePreset(preset.id, presetPayload(preset.name))
    presets.value = presets.value.map((saved) => saved.id === item.id ? item : saved)
    notifySuccess(`已更新预设「${item.name}」`)
  } catch (error) { notifyError(error) } finally { presetLoading.value = false }
}

async function renameSelectedPreset() {
  const preset = selectedPreset.value
  if (!preset || preset.system) return
  const name = await promptText('修改预设名称', '重命名生图预设', {
    initialValue: preset.name,
    placeholder: '输入预设名称',
    validate: (value) => value.length <= 80 || '预设名称不能超过 80 个字符',
  })
  if (!name || name === preset.name) return
  presetLoading.value = true
  try {
    const item = await updateImagePreset(preset.id, savedPresetPayload(preset, name))
    presets.value = presets.value.map((saved) => saved.id === item.id ? item : saved)
    notifySuccess(`已重命名为「${item.name}」`)
  } catch (error) { notifyError(error) } finally { presetLoading.value = false }
}

function applyPreset(id: string) {
  const preset = presets.value.find((item) => item.id === id)
  if (!preset) return
  prompt.value = preset.prompt
  negativePrompt.value = preset.negative_prompt
  model.value = preset.model || model.value
  size.value = preset.size
  quality.value = preset.quality
  outputFormat.value = preset.output_format
  count.value = preset.count
}

async function removePreset() {
  const preset = selectedPreset.value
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

function assetUrls(job: ImageJob) { return job.assets.map((asset) => asset.url) }
function assetIndex(job: ImageJob, asset: ImageJob['assets'][number]) { return job.assets.findIndex((item) => item.id === asset.id) }

async function submit() {
  const prompts = batchMode.value ? batchPrompts.value : [prompt.value.trim()]
  if (!prompts.length || prompts.some((item) => !item)) return notifyError(new Error('请输入提示词'))
  if (prompts.length > 10) return notifyError(new Error('批量提示词最多 10 条'))
  if (!configured.value) return notifyError(new Error('管理员尚未配置生图渠道'))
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
        references: references.value.map((reference) => reference.id),
        mask_upload_id: mask.value?.id || null,
      }, crypto.randomUUID())
      mergeBatchJobs(batch.value)
      notifySuccess(`批次已保存，后台将逐条提交 ${prompts.length} 条提示词`)
    } else {
      const job = await createImageJob({
        prompt: prompts[0],
        negative_prompt: negativePrompt.value,
        model: model.value,
        size: size.value,
        quality: quality.value,
        output_format: outputFormat.value,
        count: count.value,
        references: references.value.map((reference) => reference.id),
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

async function cancel(job: ImageJob) {
  try { Object.assign(job, await cancelImageJob(job.id)); await loadUsage(); notifySuccess('已提交取消请求') } catch (error) { notifyError(error) }
}

async function retry(job: ImageJob) {
  try { const next = await retryImageJob(job.id); jobs.value.unshift(next); await loadUsage(); notifySuccess('已重新提交') } catch (error) { notifyError(error) }
}

async function remove(job: ImageJob) {
  try { await deleteImageJob(job.id); jobs.value = jobs.value.filter((item) => item.id !== job.id); if (activeResult.value?.id === job.id) activeResult.value = null; await loadUsage() } catch (error) { notifyError(error) }
}

function download(asset: ImageJob['assets'][number]) {
  const link = document.createElement('a'); link.href = asset.url; link.download = `temu-image-${asset.id}.${asset.mime.split('/')[1] || 'png'}`; link.click()
}

function startPolling() {
  timer = window.setInterval(() => { if (document.visibilityState === 'visible' && activeJobs.value.length) void refreshActiveJobs() }, 2000)
  batchTimer = window.setInterval(() => { if (document.visibilityState === 'visible') void refreshBatch() }, 2000)
}

onMounted(async () => {
  window.addEventListener('paste', onPaste)
  await loadAvailability()
  await loadJobs()
  await loadPresets()
  try {
    batch.value = await getImageBatch()
    if (batch.value) mergeBatchJobs(batch.value)
  } catch (error) { notifyError(error) }
  startPolling()
})
onBeforeUnmount(() => { if (timer) window.clearInterval(timer); if (batchTimer) window.clearInterval(batchTimer); window.removeEventListener('paste', onPaste) })
</script>

<template>
  <div class="image-studio-page">
    <div class="image-studio-header">
      <div>
        <div class="image-studio-eyebrow"><el-icon><Picture /></el-icon> AI 创作空间</div>
        <h1>生图工作台</h1>
        <p>用提示词生成图片，参考图、参数和结果都集中在一个工作区。</p>
      </div>
      <div class="image-studio-header-actions">
        <el-tag v-if="configured" type="success" effect="light">渠道已连接</el-tag>
        <el-tag v-else type="warning" effect="light">等待配置渠道</el-tag>
        <el-tag v-if="usage" effect="plain">今日 {{ usage.daily_used }} / {{ usage.daily_limit }} 个任务</el-tag>
        <el-tag v-if="usage" effect="plain">运行 {{ usage.active_jobs }} / {{ usage.active_limit }}</el-tag>
        <el-tag v-if="usage" effect="plain">存储 {{ (usage.storage_bytes / 1024 / 1024).toFixed(0) }} / {{ (usage.storage_limit_bytes / 1024 / 1024).toFixed(0) }} MB</el-tag>
        <el-button :icon="Refresh" :loading="loading" @click="loadJobs">刷新结果</el-button>
      </div>
    </div>

    <div v-if="!configured" class="image-studio-notice">
      <el-icon><Setting /></el-icon><span>管理员尚未配置生图源。你可以先熟悉工作台，配置完成后即可提交真实任务。</span>
    </div>

    <nav class="mobile-workspace-tabs" aria-label="生图工作区">
      <button type="button" :class="{ active: mobileSection === 'creator' }" :aria-pressed="mobileSection === 'creator'" @click="mobileSection = 'creator'">创作</button>
      <button type="button" :class="{ active: mobileSection === 'results' }" :aria-pressed="mobileSection === 'results'" @click="mobileSection = 'results'">结果{{ totalJobs ? ` · ${totalJobs}` : '' }}</button>
    </nav>

    <div class="image-studio-workspace" :class="`mobile-show-${mobileSection}`">
      <aside class="image-studio-creator">
        <div class="studio-panel-title"><span>创作参数</span><span class="studio-counter">{{ prompt.length }} / 8000</span></div>
        <div class="studio-block">
          <div class="studio-label-row"><label>参考图</label><span>{{ references.length }} / {{ policy.reference_max_count || 8 }}</span></div>
          <div class="reference-grid" @dragover.prevent>
            <div v-for="reference in references" :key="reference.id" class="reference-card" draggable="true" @dragstart="onReferenceDragStart(reference.id, $event)" @dragend="draggingReferenceId = null" @dragover.prevent @drop.stop="onReferenceDrop(reference.id, $event)">
              <img :src="reference.url" :alt="reference.filename" />
              <button type="button" @click="references = references.filter((item) => item.id !== reference.id)">×</button>
            </div>
            <button v-if="references.length < (policy.reference_max_count || 8)" type="button" class="reference-add" @click="fileInput?.click()"><el-icon><UploadFilled /></el-icon><span>添加参考图</span></button>
          </div>
          <input ref="fileInput" type="file" accept="image/png,image/jpeg,image/webp" multiple hidden @change="onFiles(($event.target as HTMLInputElement).files)" />
          <div class="mask-upload-row">
            <span>编辑遮罩</span>
            <el-tag v-if="mask" size="small" type="success">已上传</el-tag>
            <el-button size="small" @click="maskFileInput?.click()">{{ mask ? '更换遮罩' : '上传遮罩' }}</el-button>
            <el-button v-if="mask" size="small" link type="danger" @click="mask = null">移除</el-button>
          </div>
          <input ref="maskFileInput" type="file" accept="image/png,image/jpeg,image/webp" hidden @change="onMaskFiles(($event.target as HTMLInputElement).files)" />
        </div>
        <div class="studio-block studio-prompt-block">
          <div class="studio-label-row"><label>提示词</label><span>支持空两行分隔批量提示词</span></div>
          <el-input v-model="prompt" type="textarea" :rows="8" resize="none" maxlength="8000" placeholder="描述你想要生成的画面，例如：极简白底的产品摄影，柔和侧光，高清细节…" />
          <el-input v-model="negativePrompt" class="negative-prompt" placeholder="负面提示词（可选）" />
        </div>
        <div class="studio-block studio-preset-block">
          <div class="studio-label-row"><label>我的预设</label><span>只保存提示词和生成参数</span></div>
          <div class="preset-select-row">
            <el-select v-model="selectedPresetId" clearable filterable placeholder="选择系统或我的预设" @change="applyPreset">
              <el-option v-for="preset in presets" :key="preset.id" :label="`${preset.system ? '系统 · ' : ''}${preset.name}`" :value="preset.id" />
            </el-select>
            <el-button :loading="presetLoading" @click="savePreset">保存当前</el-button>
          </div>
          <div v-if="selectedPreset && !selectedPreset.system" class="preset-actions">
            <el-button :loading="presetLoading" @click="updateSelectedPreset">更新</el-button>
            <el-button :loading="presetLoading" @click="renameSelectedPreset">重命名</el-button>
            <el-button :loading="presetLoading" link type="danger" @click="removePreset">删除</el-button>
          </div>
        </div>
        <div class="studio-block">
          <div class="studio-label-row"><label>生成设置</label><span>按当前渠道能力自动适配</span></div>
          <div class="studio-form-grid">
            <label>模型<el-select v-model="model" :disabled="!configured"><el-option :label="availability?.model || '未配置'" :value="availability?.model || ''" /></el-select></label>
            <label>尺寸<el-select v-model="size" :disabled="!configured"><el-option label="方形 1:1" value="1:1" /><el-option label="横向 3:2" value="3:2" /><el-option label="竖向 2:3" value="2:3" /><el-option label="宽屏 16:9" value="16:9" /><el-option label="自定义 1024 × 1024" value="1024x1024" /></el-select></label>
            <label>质量<el-select v-model="quality" :disabled="!configured"><el-option label="自动" value="auto" /><el-option label="快速" value="low" /><el-option label="标准" value="medium" /><el-option label="高清" value="high" /></el-select></label>
            <label>格式<el-select v-model="outputFormat" :disabled="!configured"><el-option label="PNG" value="png" /><el-option label="JPEG" value="jpeg" /><el-option label="WebP" value="webp" /></el-select></label>
          </div>
        </div>
        <div class="studio-block studio-submit-block">
          <div class="studio-switch-row"><span>批量提示词</span><el-switch v-model="batchMode" :disabled="!configured" /></div>
          <div v-if="!batchMode" class="studio-count-row"><span>单次生成张数</span><el-input-number v-model="count" :min="1" :max="policy.max_images_per_job || 4" :disabled="!configured" controls-position="right" /></div>
          <div v-else class="batch-count-list">
            <div class="batch-count-row batch-count-labels"><span>提示词 · 每条生成张数</span><span></span></div>
            <div v-for="(item, index) in batchPrompts" :key="index" class="batch-count-row">
              <span :title="item">{{ index + 1 }}. {{ item }}</span>
              <el-input-number v-model="batchCounts[index]" :min="1" :max="policy.max_images_per_job || 4" :disabled="!configured" controls-position="right" />
            </div>
          </div>
          <el-button class="studio-submit" type="primary" size="large" :loading="submitting" :disabled="!configured" :icon="VideoPlay" @click="submit">{{ batchMode ? `提交 ${batchPrompts.length || 0} 条提示词` : '开始生图' }}</el-button>
        </div>
      </aside>

      <section class="image-studio-results">
        <div class="results-toolbar">
          <div><div class="studio-panel-title">结果墙</div><p>{{ totalJobs }} 个任务 · 已加载 {{ jobs.length }} 个 · {{ resultCount }} 张图片</p></div>
          <div class="results-filters"><el-input v-model="query" :prefix-icon="Search" clearable placeholder="搜索任务或提示词" @keyup.enter="loadJobs" /><el-select v-model="status" clearable placeholder="状态" @change="loadJobs"><el-option label="排队中" value="queued" /><el-option label="生成中" value="running" /><el-option label="成功" value="succeeded" /><el-option label="失败" value="failed" /><el-option label="已取消" value="cancelled" /></el-select></div>
        </div>
        <div v-if="batch" class="batch-progress-panel">
          <div class="batch-progress-heading">
            <div><strong>批次进度</strong><span>{{ batchFinishedJobs }} / {{ batch.prompts.length }} 条任务已完成 · {{ batch.status === 'active' ? '执行中' : batch.status === 'paused' ? '已暂停' : batch.status === 'completed' ? '已完成' : batch.status === 'cancelled' ? '已取消' : '执行失败' }}</span></div>
            <div class="batch-progress-actions">
              <el-button v-if="batch.status === 'active'" size="small" :loading="batchControlPending" @click="controlBatch('pause')">暂停</el-button>
              <el-button v-if="batch.status === 'paused' || batch.status === 'failed'" size="small" type="primary" :loading="batchControlPending" @click="controlBatch('resume')">恢复</el-button>
              <el-button v-if="['active', 'paused', 'failed'].includes(batch.status)" size="small" type="danger" :loading="batchControlPending" @click="controlBatch('cancel')">取消批次</el-button>
            </div>
          </div>
          <el-progress :percentage="batchProgress" :status="batch.status === 'failed' ? 'exception' : batch.status === 'completed' ? 'success' : undefined" :show-text="false" />
          <p v-if="batch.last_error" class="batch-error">{{ batch.last_error }}</p>
        </div>
        <div ref="resultGrid" v-loading="loading" class="result-grid">
          <article v-for="job in jobs" :key="job.id" class="result-job-card" :class="`is-${job.status}`">
            <div class="result-job-head"><el-tag size="small" :type="job.status === 'succeeded' ? 'success' : job.status === 'failed' ? 'danger' : job.status === 'cancelled' ? 'info' : 'warning'">{{ job.status === 'succeeded' ? '已完成' : job.status === 'failed' ? '失败' : job.status === 'cancelled' ? '已取消' : job.status === 'running' ? '生成中' : '排队中' }}</el-tag><span>{{ new Date(job.created_at).toLocaleString() }}</span></div>
            <template v-if="job.assets.length">
              <div class="result-images"><el-image v-for="asset in job.assets" :key="asset.id" class="result-image-preview" :src="asset.url" :preview-src-list="assetUrls(job)" :initial-index="assetIndex(job, asset)" fit="contain" preview-teleported><template #error><div class="image-preview-error">加载失败</div></template></el-image></div>
              <p v-if="job.outputs.some((output) => output.status === 'failed' || output.status === 'cancelled')" class="result-output-warning">{{ job.outputs.filter((output) => output.status === 'failed' || output.status === 'cancelled').length }} 张图片未生成</p>
            </template>
            <div v-else class="result-placeholder"><el-icon><Picture /></el-icon><span v-if="job.status === 'running'">正在生成图片…</span><span v-else-if="job.status === 'queued'">等待执行</span><span v-else>{{ job.error_message || '暂无结果' }}</span><el-progress v-if="['queued', 'running'].includes(job.status)" :percentage="job.progress || 20" :show-text="false" /></div>
            <p class="result-prompt">{{ job.prompt }}</p>
            <div class="result-job-actions"><el-button v-if="job.assets.length" link type="primary" @click="activeResult = job">详情</el-button><el-button v-if="['queued', 'running'].includes(job.status)" link type="warning" @click="cancel(job)">取消</el-button><el-button v-if="job.status === 'failed' || job.status === 'cancelled'" link type="primary" @click="retry(job)">重试</el-button><el-button link type="danger" :icon="Delete" @click="remove(job)">删除</el-button></div>
          </article>
          <el-empty v-if="!loading && !jobs.length" description="还没有生图任务" />
          <div v-if="nextCursor || loadingMore" ref="loadMoreSentinel" class="load-more-sentinel">
            {{ loadingMore ? '正在加载更多任务…' : '继续下滑加载历史任务' }}
          </div>
        </div>
      </section>
    </div>

    <el-dialog :model-value="Boolean(activeResult)" title="生成结果详情" width="min(920px, 92vw)" @update:model-value="(visible: boolean) => !visible && (activeResult = null)">
      <div v-if="activeResult" class="result-dialog">
        <div class="result-dialog-images"><img v-for="asset in activeResult.assets" :key="asset.id" :src="asset.url" alt="生成结果" /></div>
        <div class="result-dialog-info"><h3>提示词</h3><p>{{ activeResult.prompt }}</p><dl><dt>模型</dt><dd>{{ activeResult.model }}</dd><dt>尺寸</dt><dd>{{ activeResult.params.size }}</dd><dt>状态</dt><dd>{{ activeResult.status }}</dd><dt>创建时间</dt><dd>{{ new Date(activeResult.created_at).toLocaleString() }}</dd></dl><div class="result-dialog-buttons"><el-button v-for="asset in activeResult.assets" :key="asset.id" :icon="Download" @click="download(asset)">下载图片</el-button></div></div>
      </div>
    </el-dialog>
  </div>
</template>

<style scoped>
.image-studio-page { min-height: 100%; display: flex; flex-direction: column; gap: 16px; }
.mobile-workspace-tabs { display: none; }
.image-studio-header { display: flex; justify-content: space-between; align-items: flex-start; gap: 20px; }
.image-studio-eyebrow { display: flex; align-items: center; gap: 6px; color: var(--primary); font-size: 12px; font-weight: 600; }
.image-studio-header h1 { margin: 6px 0 4px; font-size: 24px; }
.image-studio-header p { margin: 0; color: var(--text-muted); font-size: 13px; }
.image-studio-header-actions, .results-filters, .result-job-actions, .studio-switch-row, .studio-count-row, .studio-label-row { display: flex; align-items: center; gap: 10px; }
.image-studio-header-actions { flex-wrap: wrap; justify-content: flex-end; }
.image-studio-notice { display: flex; align-items: center; gap: 8px; padding: 12px 16px; color: #8a4b00; background: #fff8eb; border: 1px solid #f5c77e; border-radius: 8px; font-size: 13px; }
.image-studio-workspace { min-height: calc(100vh - 190px); display: grid; grid-template-columns: minmax(340px, 42%) minmax(0, 58%); gap: 16px; }
.image-studio-creator, .image-studio-results { min-height: 0; background: #fff; border: 1px solid var(--border); border-radius: 10px; box-shadow: 0 1px 3px rgba(16,24,40,.04); }
.image-studio-creator { padding: 20px; overflow: auto; }
.image-studio-results { display: flex; flex-direction: column; overflow: hidden; }
.studio-panel-title { color: var(--text-strong); font-size: 16px; font-weight: 700; }
.studio-counter, .studio-label-row span, .results-toolbar p { color: var(--text-muted); font-size: 12px; }
.studio-label-row { justify-content: space-between; margin-bottom: 8px; }
.studio-label-row label, .studio-form-grid label { color: var(--text-regular); font-size: 12px; font-weight: 600; }
.studio-block { padding: 16px 0; border-bottom: 1px solid var(--border); }
.studio-prompt-block :deep(.el-textarea__inner) { min-height: 164px !important; }
.negative-prompt { margin-top: 10px; }
.reference-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; }
.reference-card, .reference-add { position: relative; aspect-ratio: 1; overflow: hidden; border: 1px dashed var(--border); border-radius: 8px; }
.reference-card { cursor: grab; }
.reference-card:active { cursor: grabbing; }
.reference-card img { width: 100%; height: 100%; object-fit: cover; }
.reference-card button { position: absolute; top: 4px; right: 4px; width: 22px; height: 22px; color: #fff; background: rgba(0,0,0,.6); border: 0; border-radius: 50%; cursor: pointer; }
.reference-add { display: grid; place-items: center; gap: 4px; color: var(--text-muted); background: var(--surface-subtle); cursor: pointer; font-size: 11px; }
.mask-upload-row { display: flex; align-items: center; gap: 8px; margin-top: 10px; color: var(--text-regular); font-size: 12px; }
.studio-form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.studio-form-grid label { display: grid; gap: 6px; }
.studio-form-grid :deep(.el-select) { width: 100%; }
.studio-submit-block { display: grid; gap: 14px; border-bottom: 0; }
.preset-select-row, .preset-actions { display: flex; align-items: center; gap: 8px; }
.preset-select-row .el-select { min-width: 0; flex: 1; }
.preset-actions > .el-button { flex: 1; }
.studio-switch-row, .studio-count-row { justify-content: space-between; color: var(--text-regular); font-size: 13px; }
.batch-count-list { display: grid; gap: 8px; max-height: 220px; overflow: auto; }
.batch-count-row { display: grid; grid-template-columns: minmax(0, 1fr) 110px; align-items: center; gap: 10px; }
.batch-count-row span { overflow: hidden; color: var(--text-regular); font-size: 12px; text-overflow: ellipsis; white-space: nowrap; }
.batch-count-labels span { color: var(--text-muted); font-size: 11px; }
.batch-count-row :deep(.el-input-number) { width: 110px; }
.studio-submit { width: 100%; }
.results-toolbar { display: flex; justify-content: space-between; align-items: center; gap: 16px; padding: 18px 20px; border-bottom: 1px solid var(--border); }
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
.result-grid { min-height: 0; flex: 1; overflow: auto; display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); align-content: start; gap: 12px; padding: 16px; }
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
.result-dialog { display: grid; grid-template-columns: minmax(0, 1.4fr) minmax(240px, .8fr); gap: 22px; }
.result-dialog-images { display: grid; grid-template-columns: repeat(2, 1fr); gap: 8px; }
.result-dialog-images img { width: 100%; border-radius: 8px; }
.result-dialog-info h3 { margin: 0 0 8px; font-size: 14px; }
.result-dialog-info p { color: var(--text-regular); line-height: 1.6; }
.result-dialog-info dl { display: grid; grid-template-columns: 80px 1fr; gap: 8px; margin-top: 18px; font-size: 12px; }
.result-dialog-info dt { color: var(--text-muted); }.result-dialog-info dd { margin: 0; color: var(--text-strong); }
.result-dialog-buttons { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 18px; }
@media (max-width: 1100px) { .image-studio-workspace { grid-template-columns: minmax(300px, 38%) minmax(0, 62%); }.result-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 780px) { .image-studio-header { flex-direction: column; }.mobile-workspace-tabs { display: grid; grid-template-columns: 1fr 1fr; gap: 4px; padding: 4px; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 9px; }.mobile-workspace-tabs button { min-height: 36px; color: var(--text-muted); background: transparent; border: 0; border-radius: 6px; font: inherit; font-size: 13px; cursor: pointer; }.mobile-workspace-tabs button.active { color: var(--primary); background: #fff; box-shadow: 0 1px 3px rgba(16,24,40,.12); font-weight: 600; }.image-studio-workspace { min-height: auto; display: flex; flex-direction: column; }.image-studio-workspace.mobile-show-creator .image-studio-results, .image-studio-workspace.mobile-show-results .image-studio-creator { display: none; }.image-studio-creator { max-height: calc(100dvh - 250px); }.studio-submit-block { position: sticky; bottom: -1px; z-index: 2; padding: 14px 0 4px; background: #fff; }.image-studio-results { height: calc(100dvh - 230px); min-height: 500px; }.results-toolbar { flex-direction: column; align-items: stretch; }.results-filters .el-input, .results-filters .el-select { width: 100%; }.result-grid { grid-template-columns: 1fr; }.result-dialog { grid-template-columns: 1fr; } }
</style>
