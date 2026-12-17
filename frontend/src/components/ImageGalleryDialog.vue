<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Collection, Download, FolderOpened, Upload } from '@element-plus/icons-vue'
import { deleteImageUpload, getImageGalleryExport, importImageGallery, uploadImageReference } from '../api'
import { notifyError, notifySuccess } from '../feedback'
import { createImageGalleryZip, downloadBlob, IMAGE_GALLERY_MAX_JOBS, readImageGalleryArchive } from '../imageGalleryArchive'

const props = defineProps<{
  modelValue: boolean
  selectedJobIds: string[]
  hasActiveJobs: boolean
}>()

const emit = defineEmits<{
  'update:modelValue': [visible: boolean]
  imported: []
}>()

const busy = ref(false)
const progress = ref(0)
const message = ref('')
const selectedFiles = ref<File[]>([])
const fileInput = ref<HTMLInputElement | null>(null)
const selectedCount = computed(() => new Set(props.selectedJobIds).size)

watch(() => props.modelValue, (visible) => {
  if (visible) {
    busy.value = false
    progress.value = 0
    message.value = ''
  }
})

function close() {
  if (!busy.value) emit('update:modelValue', false)
}

async function exportGallery(jobIds: string[]) {
  if (busy.value || props.hasActiveJobs) return
  busy.value = true
  progress.value = 5
  message.value = jobIds.length ? '正在读取选中任务…' : '正在准备图库分卷…'
  let cursor: { createdAt: string; id: string } | null = null
  let volume = 0
  let page = 0
  let exportedJobs = 0
  let exportedAssets = 0
  const stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19)
  try {
    do {
      page += 1
      if (page > 100) throw new Error('图库分卷超过 100 个，请缩小范围后重试。')
      const bundle = await getImageGalleryExport({ jobIds, cursor: jobIds.length ? null : cursor })
      const nextCursor = bundle.nextCursor ?? null
      if (!jobIds.length && nextCursor && cursor && nextCursor.createdAt === cursor.createdAt && nextCursor.id === cursor.id) {
        throw new Error('图库分卷游标没有前进，请刷新后重新导出。')
      }
      if (!bundle.files.length) {
        cursor = nextCursor
        continue
      }
      volume += 1
      const zipFiles = [{ name: 'manifest.json', blob: new Blob([JSON.stringify(bundle.manifest, null, 2)], { type: 'application/json;charset=utf-8' }) }]
      for (const [index, file] of bundle.files.entries()) {
        message.value = jobIds.length ? `正在读取选中图片 ${index + 1}/${bundle.files.length}…` : `分卷 ${volume}：读取图片 ${index + 1}/${bundle.files.length}…`
        const response = await fetch(file.url, { cache: 'no-store', credentials: 'same-origin' })
        if (!response.ok) throw new Error(`读取图片失败（HTTP ${response.status}）。`)
        zipFiles.push({ name: file.fileName, blob: await response.blob() })
        progress.value = Math.min(90, 10 + Math.round((index + 1) / bundle.files.length * 75))
      }
      message.value = jobIds.length ? '正在生成 ZIP…' : `正在生成第 ${volume} 个分卷…`
      downloadBlob(await createImageGalleryZip(zipFiles), jobIds.length ? `temu-box-gallery-selected-${stamp}.zip` : `temu-box-gallery-${stamp}-part-${String(volume).padStart(2, '0')}.zip`)
      exportedJobs += bundle.manifest.jobs.length
      exportedAssets += bundle.files.length
      cursor = jobIds.length ? null : nextCursor
    } while (cursor)
    if (!exportedAssets) throw new Error('当前没有可导出的图片。')
    progress.value = 100
    message.value = jobIds.length
      ? `已导出 ${exportedJobs} 个任务、${exportedAssets} 张图片。`
      : `图库导出完成：${volume} 个分卷、${exportedJobs} 个任务、${exportedAssets} 张图片。`
    notifySuccess(jobIds.length ? '选中任务备份已开始下载' : `图库已按 ${volume} 个分卷开始下载`)
  } catch (error) {
    message.value = error instanceof Error ? error.message : '图库导出失败。'
    notifyError(error)
  } finally {
    busy.value = false
  }
}

async function importGallery() {
  if (busy.value || props.hasActiveJobs || !selectedFiles.value.length) return
  busy.value = true
  progress.value = 3
  let importedJobs = 0
  let skippedJobs = 0
  let importedAssets = 0
  const failures: string[] = []
  try {
    for (const [index, file] of selectedFiles.value.entries()) {
      const offset = index / selectedFiles.value.length * 100
      const span = 100 / selectedFiles.value.length
      const uploads: Array<{ file: string; uploadId: string }> = []
      try {
        message.value = `分卷 ${index + 1}/${selectedFiles.value.length}：正在校验 ${file.name}…`
        const archive = await readImageGalleryArchive(file)
        let uploaded = 0
        for (const [fileName, image] of archive.images) {
          message.value = `分卷 ${index + 1}/${selectedFiles.value.length}：上传图片 ${uploaded + 1}/${archive.images.size}…`
          const stored = await uploadImageReference(image)
          uploads.push({ file: fileName, uploadId: stored.id })
          uploaded += 1
          progress.value = Math.round(offset + span * (0.05 + uploaded / archive.images.size * 0.82))
        }
        message.value = `分卷 ${index + 1}/${selectedFiles.value.length}：正在写入图库任务…`
        const result = await importImageGallery(archive.manifest, uploads)
        importedJobs += result.importedJobs
        skippedJobs += result.skippedJobs
        importedAssets += result.importedAssets
        progress.value = Math.round(offset + span)
      } catch (error) {
        failures.push(`${file.name}：${error instanceof Error ? error.message : '导入失败'}`)
      } finally {
        const cleanup = await Promise.allSettled(uploads.map((upload) => deleteImageUpload(upload.uploadId)))
        if (cleanup.some((result) => result.status === 'rejected')) failures.push(`${file.name}：部分临时上传没有清理成功。`)
      }
    }
    progress.value = 100
    message.value = `导入完成：${importedJobs} 个任务、${importedAssets} 张图片${skippedJobs ? `，跳过 ${skippedJobs} 个已导入任务` : ''}${failures.length ? `；${failures.length} 个分卷失败：${failures.slice(0, 2).join('；')}` : ''}。`
    if (importedJobs) emit('imported')
    if (!failures.length) notifySuccess('图库分卷导入完成')
    else if (importedJobs) notifyError(new Error('部分图库分卷导入失败，请查看进度说明'))
    else notifyError(new Error('图库分卷导入失败，请查看进度说明'))
  } catch (error) {
    message.value = error instanceof Error ? error.message : '图库导入失败。'
    notifyError(error)
  } finally {
    busy.value = false
  }
}

</script>

<template>
  <el-dialog :model-value="modelValue" title="图库设置" width="min(520px, 94vw)" class="image-gallery-dialog" @update:model-value="(visible: boolean) => !visible && close()">
    <div class="gallery-settings-content">
      <p class="gallery-settings-description">管理图库备份与恢复。备份包含任务参数和图片，不包含 API 密钥。</p>
      <el-alert v-if="hasActiveJobs" title="有任务正在运行，当前暂不能导入或导出图库。" type="warning" :closable="false" />

      <section class="gallery-settings-section">
        <h3><el-icon><Collection /></el-icon>导出与备份</h3>
        <p>整库导出会自动分卷，单卷最多 50 个任务或 200 张图片。</p>
        <div class="gallery-settings-actions">
          <el-button type="primary" :icon="Download" :disabled="busy || hasActiveJobs" @click="exportGallery([])">导出整个图库</el-button>
          <el-button v-if="selectedCount" :icon="FolderOpened" :disabled="busy || hasActiveJobs || selectedCount > IMAGE_GALLERY_MAX_JOBS" @click="exportGallery([...new Set(selectedJobIds)])">导出选中任务（{{ selectedCount }}）</el-button>
        </div>
        <p v-if="selectedCount > IMAGE_GALLERY_MAX_JOBS" class="gallery-settings-warning">选中任务超过 {{ IMAGE_GALLERY_MAX_JOBS }} 个，请减少选择后导出。</p>
      </section>

      <section class="gallery-settings-section">
        <h3><el-icon><Upload /></el-icon>导入与恢复</h3>
        <p>可一次选择多个 Temu-Box 导出的 ZIP 分卷。任务重复导入时会自动跳过。</p>
        <input ref="fileInput" type="file" accept=".zip,application/zip" multiple hidden @change="selectedFiles = Array.from(($event.target as HTMLInputElement).files || [])" />
        <p v-if="selectedFiles.length" class="gallery-settings-files">已选择 {{ selectedFiles.length }} 个分卷：{{ selectedFiles.map((file) => file.name).join('、') }}</p>
        <div class="gallery-settings-actions">
          <el-button :icon="FolderOpened" :disabled="busy || hasActiveJobs" @click="fileInput?.click()">选择 ZIP 分卷</el-button>
          <el-button type="primary" :icon="Upload" :disabled="busy || hasActiveJobs || !selectedFiles.length" @click="importGallery">开始导入</el-button>
        </div>
      </section>

      <div v-if="busy || progress > 0" class="gallery-settings-progress">
        <div><span>{{ message }}</span><span>{{ progress }}%</span></div>
        <el-progress :percentage="progress" :show-text="false" />
      </div>
      <p v-else-if="message" class="gallery-settings-files">{{ message }}</p>
    </div>
    <template #footer><el-button :disabled="busy" @click="close">关闭</el-button></template>
  </el-dialog>
</template>

<style scoped>
.gallery-settings-content { display: grid; gap: 16px; }
.gallery-settings-description { margin: -8px 0 0; color: var(--text-muted); font-size: 12px; line-height: 1.6; }
.gallery-settings-section { display: grid; gap: 10px; padding: 14px; border: 1px solid var(--border); border-radius: 10px; }
.gallery-settings-section h3 { display: flex; align-items: center; gap: 8px; margin: 0; color: var(--text-strong); font-size: 13px; }
.gallery-settings-section h3 .el-icon { font-size: 16px; }
.gallery-settings-section p { margin: 0; color: var(--text-muted); font-size: 11px; line-height: 1.6; }
.gallery-settings-actions { display: flex; flex-wrap: wrap; gap: 8px; }
.gallery-settings-warning { color: #b7791f !important; }
.gallery-settings-files { overflow-wrap: anywhere; }
.gallery-settings-progress { display: grid; gap: 8px; padding: 12px; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 8px; }
.gallery-settings-progress > div { display: flex; justify-content: space-between; gap: 8px; color: var(--text-regular); font-size: 11px; }
</style>
