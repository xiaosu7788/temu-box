<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { Delete, Document, Download, Picture, Refresh, UploadFilled } from '@element-plus/icons-vue'
import { convertImagesToPdf, convertPdfToWord, convertWordToPdf, getPdfToolJob, getPdfToolJobResult, getPdfToolSettings } from '../../api'
import type { PdfToolJob, PdfToolSettings } from '../../api'
import { notifyError, notifySuccess, notifyWarning } from '../../feedback'

type PdfMode = 'pdf-to-word' | 'word-to-pdf' | 'images-to-pdf'

const settings = ref<PdfToolSettings>({
  pdf_upload_limit_mb: 50,
  pdf_output_limit_mb: 100,
  pdf_max_pages: 100,
  pdf_max_images: 30,
  pdf_max_image_pixels_millions: 40,
  pdf_max_total_image_pixels_millions: 80,
  pdf_max_docx_uncompressed_mb: 300,
  pdf_word_timeout_seconds: 120,
  pdf_image_dpi: 150,
  pdf_conversion_workers: 2,
})

const modes: Array<{
  key: PdfMode
  label: string
  description: string
  accept: string
  extensions: string[]
  multiple: boolean
  hint: string
}> = [
  {
    key: 'pdf-to-word',
    label: 'PDF 转 Word',
    description: '将 PDF 中的文本与版式转换为 DOCX，效果受原文件排版影响。',
    accept: '.pdf,application/pdf',
    extensions: ['.pdf'],
    multiple: false,
    hint: '扫描件不做文字识别。',
  },
  {
    key: 'word-to-pdf',
    label: 'Word 转 PDF',
    description: '将 Word 文档转换为 PDF 文件。',
    accept: '.doc,.docx',
    extensions: ['.doc', '.docx'],
    multiple: false,
    hint: '支持 DOC、DOCX。',
  },
  {
    key: 'images-to-pdf',
    label: '图片制作 PDF',
    description: '按选择顺序将多张图片合并到一个 PDF。',
    accept: '.jpg,.jpeg,.png,.webp',
    extensions: ['.jpg', '.jpeg', '.png', '.webp'],
    multiple: true,
    hint: '支持 JPG、PNG、WebP。',
  },
]

const activeMode = ref<PdfMode>('pdf-to-word')
const selectedFiles = ref<File[]>([])
const fileInput = ref<HTMLInputElement | null>(null)
const dragging = ref(false)
const converting = ref(false)
const activeJob = ref<PdfToolJob | null>(null)
const polling = ref(false)
const ACTIVE_JOB_STORAGE_KEY = 'temubox:pdf-tool-job'
const activeInfo = computed(() => modes.find((mode) => mode.key === activeMode.value)!)
let pendingDownloadUrl = ''
let disposed = false
const activeHint = computed(() => {
  const uploadLimit = settings.value.pdf_upload_limit_mb
  if (activeMode.value === 'pdf-to-word') {
    return `最多 ${settings.value.pdf_max_pages} 页，输入 ${uploadLimit} MB，输出 ${settings.value.pdf_output_limit_mb} MB。${activeInfo.value.hint}`
  }
  if (activeMode.value === 'word-to-pdf') {
    return `输入 ${uploadLimit} MB，输出 ${settings.value.pdf_output_limit_mb} MB，超时 ${settings.value.pdf_word_timeout_seconds} 秒。${activeInfo.value.hint}`
  }
  return `最多 ${settings.value.pdf_max_images} 张，单张 ${settings.value.pdf_max_image_pixels_millions} MP、合计 ${settings.value.pdf_max_total_image_pixels_millions} MP，输入 ${uploadLimit} MB，输出 ${settings.value.pdf_output_limit_mb} MB，${settings.value.pdf_image_dpi} DPI。${activeInfo.value.hint}`
})

function setMode(mode: PdfMode) {
  if (activeMode.value === mode) return
  activeMode.value = mode
  selectedFiles.value = []
}

function addFiles(incoming: FileList | File[]) {
  if (converting.value) return
  const files = Array.from(incoming)
  if (!files.length) return

  if (!activeInfo.value.multiple && files.length > 1) {
    notifyWarning('当前功能一次只能转换一个文件。')
    return
  }
  const unsupported = files.find((file) => {
    const extension = file.name.slice(file.name.lastIndexOf('.')).toLowerCase()
    return !activeInfo.value.extensions.includes(extension)
  })
  if (unsupported) {
    notifyWarning(`不支持 ${unsupported.name}，${activeInfo.value.hint}`)
    return
  }

  const nextFiles = activeInfo.value.multiple ? [...selectedFiles.value, ...files] : files
  if (activeInfo.value.multiple && nextFiles.length > settings.value.pdf_max_images) {
    notifyWarning(`一次最多选择 ${settings.value.pdf_max_images} 张图片。`)
    return
  }
  const uploadLimitBytes = settings.value.pdf_upload_limit_mb * 1024 * 1024
  if (nextFiles.some((file) => file.size > uploadLimitBytes)) {
    notifyWarning(`单个文件不能超过 ${settings.value.pdf_upload_limit_mb} MB。`)
    return
  }
  if (activeInfo.value.multiple && nextFiles.reduce((total, file) => total + file.size, 0) > uploadLimitBytes) {
    notifyWarning(`图片总大小不能超过 ${settings.value.pdf_upload_limit_mb} MB。`)
    return
  }
  selectedFiles.value = nextFiles
}

function onFileInput(event: Event) {
  const input = event.target as HTMLInputElement
  if (input.files) addFiles(input.files)
  input.value = ''
}

function onDrop(event: DragEvent) {
  dragging.value = false
  if (event.dataTransfer?.files) addFiles(event.dataTransfer.files)
}

function removeFile(index: number) {
  selectedFiles.value = selectedFiles.value.filter((_, fileIndex) => fileIndex !== index)
}

function formatFileSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

function downloadFile(blob: Blob, filename: string) {
  if (pendingDownloadUrl) URL.revokeObjectURL(pendingDownloadUrl)
  const downloadUrl = URL.createObjectURL(blob)
  pendingDownloadUrl = downloadUrl
  const anchor = document.createElement('a')
  anchor.href = downloadUrl
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  window.setTimeout(() => {
    URL.revokeObjectURL(downloadUrl)
    if (pendingDownloadUrl === downloadUrl) pendingDownloadUrl = ''
  }, 1000)
}

async function waitForPdfJob(initial: PdfToolJob) {
  let job = initial
  let pollFailures = 0
  while (job.status === 'queued' || job.status === 'running') {
    await new Promise((resolve) => window.setTimeout(resolve, pollFailures ? 1500 : 800))
    if (disposed) return null
    try {
      job = await getPdfToolJob(job.id)
      activeJob.value = job
      pollFailures = 0
    } catch (error) {
      pollFailures += 1
      if (pollFailures >= 5) throw error
    }
  }
  if (job.status !== 'completed' || !job.download_ready) {
    sessionStorage.removeItem(ACTIVE_JOB_STORAGE_KEY)
    throw new Error(job.error || job.message || '转换失败，请稍后重试')
  }
  return getPdfToolJobResult(job.id)
}

async function downloadJobResult(job: PdfToolJob) {
  try {
    const result = await getPdfToolJobResult(job.id)
    if (disposed) return
    downloadFile(result.blob, result.filename)
    sessionStorage.removeItem(ACTIVE_JOB_STORAGE_KEY)
    notifySuccess('转换完成，文件已开始下载。')
  } catch (error) {
    notifyError(error)
  }
}

async function resumeJob(job: PdfToolJob) {
  if (polling.value) return
  if (job.status === 'completed') {
    await downloadJobResult(job)
    return
  }
  if (job.status === 'failed') {
    sessionStorage.removeItem(ACTIVE_JOB_STORAGE_KEY)
    notifyError(job.error || job.message)
    return
  }

  polling.value = true
  activeJob.value = job
  try {
    const result = await waitForPdfJob(job)
    if (!result || disposed) return
    activeJob.value = { ...activeJob.value!, status: 'completed', download_ready: true }
    downloadFile(result.blob, result.filename)
    sessionStorage.removeItem(ACTIVE_JOB_STORAGE_KEY)
    notifySuccess('转换完成，文件已开始下载。')
  } catch (error) {
    if (!disposed) notifyError(error)
  } finally {
    polling.value = false
  }
}

async function convert() {
  if (converting.value || !selectedFiles.value.length) return
  converting.value = true
  activeJob.value = null
  try {
    const job = activeMode.value === 'pdf-to-word'
      ? await convertPdfToWord(selectedFiles.value[0])
      : activeMode.value === 'word-to-pdf'
        ? await convertWordToPdf(selectedFiles.value[0])
        : await convertImagesToPdf(selectedFiles.value)
    activeJob.value = job
    sessionStorage.setItem(ACTIVE_JOB_STORAGE_KEY, job.id)
    await resumeJob(job)
  } catch (error) {
    notifyError(error)
  } finally {
    converting.value = false
  }
}

async function restoreJob() {
  const jobId = sessionStorage.getItem(ACTIVE_JOB_STORAGE_KEY)
  if (!jobId) return
  try {
    const job = await getPdfToolJob(jobId)
    activeJob.value = job
    if (job.status === 'queued' || job.status === 'running') void resumeJob(job)
  } catch {
    sessionStorage.removeItem(ACTIVE_JOB_STORAGE_KEY)
  }
}

async function loadSettings() {
  try {
    settings.value = await getPdfToolSettings()
  } catch (error) {
    notifyError(error)
  }
}

onMounted(() => {
  void loadSettings()
  void restoreJob()
})

onUnmounted(() => {
  disposed = true
  if (pendingDownloadUrl) URL.revokeObjectURL(pendingDownloadUrl)
})
</script>

<template>
  <div class="pdf-tool">
    <div class="pdf-tool__tabs" role="tablist" aria-label="PDF 工具类型">
      <button
        v-for="mode in modes"
        :key="mode.key"
        type="button"
        role="tab"
        :disabled="converting"
        :aria-selected="activeMode === mode.key"
        :class="{ active: activeMode === mode.key }"
        @click="setMode(mode.key)"
      >
        <el-icon><Picture v-if="mode.key === 'images-to-pdf'" /><Document v-else /></el-icon>
        {{ mode.label }}
      </button>
    </div>

    <div class="pdf-tool__workspace">
      <div class="pdf-tool__intro">
        <div>
          <h3>{{ activeInfo.label }}</h3>
          <p>{{ activeInfo.description }}</p>
        </div>
        <span>{{ activeHint }}</span>
      </div>

      <input
        ref="fileInput"
        class="pdf-tool__input"
        type="file"
        :disabled="converting"
        :accept="activeInfo.accept"
        :multiple="activeInfo.multiple"
        @change="onFileInput"
      />

      <div
        class="pdf-tool__dropzone"
        :class="{ dragging, 'has-files': selectedFiles.length }"
        role="button"
        :aria-disabled="converting"
        :tabindex="converting ? -1 : 0"
        @click="!converting && fileInput?.click()"
        @keydown.enter.prevent="!converting && fileInput?.click()"
        @keydown.space.prevent="!converting && fileInput?.click()"
        @dragenter.prevent="dragging = true"
        @dragover.prevent="dragging = true"
        @dragleave.prevent="dragging = false"
        @drop.prevent="onDrop"
      >
        <span class="pdf-tool__upload-icon">
          <el-icon><UploadFilled /></el-icon>
        </span>
        <strong>{{ selectedFiles.length ? '继续添加文件' : '选择文件或拖到这里' }}</strong>
        <small>{{ activeInfo.multiple ? '可多选，文件会按添加顺序生成 PDF' : '每次处理一个文件' }}</small>
      </div>

      <div v-if="selectedFiles.length" class="pdf-tool__files">
        <div v-for="(file, index) in selectedFiles" :key="`${file.name}-${file.lastModified}-${index}`" class="pdf-tool__file">
          <el-icon class="pdf-tool__file-icon">
            <Picture v-if="activeMode === 'images-to-pdf'" />
            <Document v-else />
          </el-icon>
          <div class="pdf-tool__file-info">
            <strong>{{ file.name }}</strong>
            <span>{{ formatFileSize(file.size) }}</span>
          </div>
          <el-button
            text
            circle
            :disabled="converting"
            :icon="Delete"
            :aria-label="`移除 ${file.name}`"
            @click="removeFile(index)"
          />
        </div>
      </div>

      <div v-if="activeJob" class="pdf-tool__job" role="status">
        <div class="pdf-tool__job-copy">
          <strong>{{ activeJob.message }}</strong>
          <small v-if="activeJob.status === 'queued'">任务已提交，正在等待转换。</small>
          <small v-else-if="activeJob.status === 'running'">转换在服务器后台继续运行。</small>
          <small v-else-if="activeJob.status === 'completed'">转换已完成，可以下载结果。</small>
          <small v-else>{{ activeJob.error || '转换失败。' }}</small>
        </div>
        <el-button
          v-if="activeJob.status === 'completed'"
          size="small"
          :icon="Download"
          @click="downloadJobResult(activeJob)"
        >
          下载结果
        </el-button>
        <el-button
          v-else-if="activeJob.status === 'queued' || activeJob.status === 'running'"
          size="small"
          :icon="Refresh"
          :loading="polling"
          :disabled="polling"
          @click="resumeJob(activeJob)"
        >
          继续查询
        </el-button>
      </div>

      <div class="pdf-tool__footer">
        <span>{{ selectedFiles.length ? `已选 ${selectedFiles.length} 个文件` : '文件仅用于本次转换' }}</span>
        <el-button
          type="primary"
          :icon="Download"
          :disabled="!selectedFiles.length"
          :loading="converting"
          @click="convert"
        >
          转换并下载
        </el-button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.pdf-tool { display: flex; flex-direction: column; gap: 16px; }
.pdf-tool__tabs {
  display: flex; gap: 6px; padding: 5px; width: fit-content; max-width: 100%;
  background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 10px;
}
.pdf-tool__tabs button {
  display: inline-flex; align-items: center; gap: 7px; padding: 8px 12px;
  color: var(--text-regular); background: transparent; border: 0; border-radius: 7px;
  font: inherit; font-size: 13px; cursor: pointer; white-space: nowrap;
}
.pdf-tool__tabs button:hover { color: var(--primary); }
.pdf-tool__tabs button.active { color: var(--primary); background: #fff; box-shadow: 0 1px 4px rgba(31, 78, 168, .12); font-weight: 600; }
.pdf-tool__workspace { display: flex; flex-direction: column; gap: 16px; }
.pdf-tool__intro { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; }
.pdf-tool__intro h3 { margin: 0; color: var(--text-strong); font-size: 16px; }
.pdf-tool__intro p { margin: 5px 0 0; color: var(--text-regular); font-size: 13px; }
.pdf-tool__intro > span { color: var(--text-muted); font-size: 12px; text-align: right; }
.pdf-tool__input { display: none; }
.pdf-tool__dropzone {
  display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 8px;
  min-height: 176px; padding: 20px; color: var(--text-regular); background: #fff;
  border: 1px dashed var(--border); border-radius: 12px; cursor: pointer; text-align: center;
  transition: background .15s ease, border-color .15s ease;
}
.pdf-tool__dropzone:hover, .pdf-tool__dropzone.dragging { border-color: var(--primary); background: #f7faff; }
.pdf-tool__dropzone strong { color: var(--text-strong); font-size: 14px; }
.pdf-tool__dropzone small { color: var(--text-muted); font-size: 12px; }
.pdf-tool__upload-icon {
  display: inline-flex; align-items: center; justify-content: center; width: 42px; height: 42px;
  color: var(--primary); background: #eef4ff; border-radius: 12px; font-size: 20px;
}
.pdf-tool__files { display: flex; flex-direction: column; gap: 8px; }
.pdf-tool__file {
  display: flex; align-items: center; gap: 10px; padding: 10px 12px;
  border: 1px solid var(--border); border-radius: 9px; background: #fff;
}
.pdf-tool__file-icon { color: var(--primary); font-size: 18px; }
.pdf-tool__file-info { display: flex; flex: 1; min-width: 0; flex-direction: column; gap: 3px; }
.pdf-tool__file-info strong { overflow: hidden; color: var(--text-strong); font-size: 13px; text-overflow: ellipsis; white-space: nowrap; }
.pdf-tool__file-info span { color: var(--text-muted); font-size: 12px; }
.pdf-tool__job {
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
  padding: 12px; background: #f7faff; border: 1px solid #d7e4fb; border-radius: 9px;
}
.pdf-tool__job-copy { display: flex; min-width: 0; flex-direction: column; gap: 4px; }
.pdf-tool__job-copy strong { color: var(--text-strong); font-size: 13px; }
.pdf-tool__job-copy small { color: var(--text-muted); font-size: 12px; }
.pdf-tool__footer { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.pdf-tool__footer > span { color: var(--text-muted); font-size: 12px; }

@media (max-width: 640px) {
  .pdf-tool__tabs { width: 100%; }
  .pdf-tool__tabs button { flex: 1; justify-content: center; padding: 8px 6px; font-size: 12px; }
  .pdf-tool__intro { flex-direction: column; gap: 6px; }
  .pdf-tool__intro > span { text-align: left; }
}
</style>
