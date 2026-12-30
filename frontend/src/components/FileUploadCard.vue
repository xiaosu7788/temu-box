<script setup lang="ts">
import { computed, ref } from 'vue'
import { Check, Close, Document, RefreshRight, UploadFilled } from '@element-plus/icons-vue'
import type { UploadFile, UploadFiles, UploadUserFile } from 'element-plus'

const props = withDefaults(
  defineProps<{
    modelValue: UploadUserFile[]
    title: string
    step?: string
    subtitle?: string
    accept?: string
    disabled?: boolean
    /** 外部已经有步骤引导时，隐藏卡片自带的标题行，避免重复 */
    compact?: boolean
  }>(),
  {
    step: '',
    subtitle: '',
    accept: '.xlsx,.xlsm',
    disabled: false,
    compact: false,
  },
)

const emit = defineEmits<{
  'update:modelValue': [files: UploadUserFile[]]
  change: [file: UploadFile, files: UploadFiles]
}>()

const uploadRef = ref()
const isDragging = ref(false)

const currentFile = computed(() => props.modelValue[0] || null)
const hasFile = computed(() => Boolean(currentFile.value))

function formatSize(bytes?: number): string {
  if (!bytes) return ''
  if (bytes > 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(2)} MB`
  return `${(bytes / 1024).toFixed(0)} KB`
}

function handleFileChange(file: UploadFile, files: UploadFiles) {
  const last = files.slice(-1)
  emit('update:modelValue', last)
  emit('change', file, files)
}

function removeFile(event: Event) {
  event.stopPropagation()
  emit('update:modelValue', [])
}

function triggerReselect(event: Event) {
  event.stopPropagation()
  // 触发原生 input 点击
  const inputEl = (uploadRef.value?.$el as HTMLElement)?.querySelector('input[type="file"]') as HTMLInputElement | null
  inputEl?.click()
}
</script>

<template>
  <div class="file-upload-card-wrapper" :class="{ 'has-file': hasFile, 'is-disabled': disabled }">
    <div v-if="!compact" class="card-header-bar">
      <div class="upload-title">
        <span v-if="step" class="step-badge">{{ step }}</span>
        <strong>{{ title }}</strong>
        <small v-if="subtitle">{{ subtitle }}</small>
      </div>
      <el-tag v-if="hasFile" size="small" type="success" effect="plain" class="status-tag">
        <el-icon><Check /></el-icon>已就绪
      </el-tag>
    </div>

    <!-- 已经选了文件后的就绪卡片 -->
    <div v-if="hasFile && currentFile" class="ready-file-card">
      <div class="excel-icon-box">
        <el-icon><Document /></el-icon>
        <span class="file-ext">XLS</span>
      </div>
      <div class="file-info-col">
        <div class="file-name" :title="currentFile.name">{{ currentFile.name }}</div>
        <div class="file-meta">
          <span v-if="currentFile.size" class="meta-size">{{ formatSize(currentFile.size) }}</span>
          <span class="meta-ready">已选定，准备就绪</span>
        </div>
      </div>
      <div class="file-actions-col">
        <el-button size="small" text type="primary" :icon="RefreshRight" :disabled="disabled" @click="triggerReselect">
          替换
        </el-button>
        <el-button size="small" text type="danger" :icon="Close" :disabled="disabled" @click="removeFile">
          移除
        </el-button>
      </div>
    </div>

    <!-- 还没选文件时的拖拽上传框 -->
    <el-upload
      ref="uploadRef"
      class="upload-dragger-wrap"
      :class="{ 'visually-hidden': hasFile }"
      :file-list="modelValue"
      drag
      :auto-upload="false"
      :limit="1"
      :accept="accept"
      :disabled="disabled"
      @change="handleFileChange"
    >
      <div class="dragger-content">
        <div class="upload-icon-circle">
          <el-icon class="el-icon--upload"><UploadFilled /></el-icon>
        </div>
        <div class="el-upload__text">
          <span class="primary-text">点击上传</span> 或将 Excel 文件拖拽到此处
        </div>
        <div class="dragger-hint">支持 .xlsx / .xlsm 格式</div>
      </div>
    </el-upload>
  </div>
</template>

<style scoped>
.file-upload-card-wrapper {
  width: 100%;
  display: flex;
  flex-direction: column;
}

.card-header-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 9px;
}

.upload-title {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  color: var(--tb-color-text, var(--text-regular, #344054));
  font-size: 13px;
}

.step-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  font-size: 11px;
  font-weight: 700;
  color: var(--tb-color-primary, #2563eb);
  background: var(--tb-color-primary-soft, #eef4ff);
  border: 1px solid rgba(37, 99, 235, .12);
  border-radius: 6px;
}

.upload-title strong {
  font-weight: 600;
}

.upload-title small {
  overflow: hidden;
  color: var(--tb-color-text-muted, #667085);
  font-weight: 400;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.status-tag {
  display: inline-flex;
  align-items: center;
  gap: 3px;
}

/* 就绪卡片态 */
.ready-file-card {
  animation: upload-ready-in 200ms var(--tb-ease-out, ease) both;
  width: 100%;
  height: 142px;
  padding: 16px 20px;
  background: linear-gradient(180deg, #fbfefd 0%, #ffffff 72%);
  border: 1px solid rgba(22, 133, 91, .36);
  border-radius: var(--tb-radius-lg, 12px);
  box-shadow: 0 4px 14px rgba(22, 133, 91, .08), var(--tb-shadow-xs, 0 1px 2px rgba(16, 24, 40, .05));
  display: flex;
  align-items: center;
  gap: 16px;
  transition: border-color var(--tb-motion-base, 180ms) ease, box-shadow var(--tb-motion-base, 180ms) ease;
}

.ready-file-card:hover {
  border-color: rgba(22, 133, 91, .55);
  box-shadow: 0 6px 18px rgba(22, 133, 91, .11), var(--tb-shadow-xs, 0 1px 2px rgba(16, 24, 40, .05));
}

.excel-icon-box {
  width: 52px;
  height: 58px;
  background: var(--tb-color-success-soft, #e8f3ef);
  border: 1px solid rgba(22, 133, 91, .2);
  border-radius: 9px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  color: var(--tb-color-success, #16855b);
  position: relative;
}

.excel-icon-box .el-icon {
  font-size: 24px;
}

.file-ext {
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.5px;
  line-height: 1;
  margin-top: 2px;
}

.file-info-col {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.file-name {
  font-size: 14px;
  font-weight: 600;
  color: var(--tb-color-text-strong, #101828);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.file-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 12px;
}

.meta-size {
  padding: 2px 7px;
  color: var(--tb-color-text-muted, #667085);
  background: var(--tb-color-surface-subtle, #f8fafc);
  border: 1px solid var(--tb-color-border, #e4e7ec);
  border-radius: var(--tb-radius-xs, 6px);
  font-variant-numeric: tabular-nums;
}

.meta-ready {
  color: var(--tb-color-success, #16855b);
  font-weight: 500;
}

.file-actions-col {
  display: flex;
  flex-direction: column;
  gap: 6px;
  flex-shrink: 0;
}

/* 拖拽上传框微调 */
.upload-dragger-wrap :deep(.el-upload) {
  width: 100%;
}

.upload-dragger-wrap :deep(.el-upload-dragger) {
  width: 100%;
  height: 142px;
  padding: 18px 12px;
  border-radius: var(--tb-radius-lg, 12px);
  border: 1.5px dashed var(--tb-color-border-strong, #d0d5dd);
  background: var(--tb-color-surface, #fff);
  display: flex;
  align-items: center;
  justify-content: center;
  transition: border-color var(--tb-motion-fast, 120ms) ease, background-color var(--tb-motion-fast, 120ms) ease, box-shadow var(--tb-motion-base, 180ms) ease;
}

.upload-dragger-wrap :deep(.el-upload-dragger:hover) {
  border-color: var(--tb-color-primary, #2563eb);
  background: var(--tb-color-primary-softer, #f5f8ff);
}

.upload-dragger-wrap :deep(.el-upload-dragger.is-dragover) {
  border-color: var(--tb-color-primary, #2563eb);
  background: var(--tb-color-primary-soft, #eef4ff);
  box-shadow: 0 0 0 3px rgba(37, 99, 235, .1);
}

.dragger-content {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
}

.upload-icon-circle {
  width: 44px;
  height: 44px;
  border-radius: 12px;
  background: var(--tb-color-primary-soft, #eef4ff);
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--tb-color-primary, #2563eb);
  transition: transform var(--tb-motion-base, 180ms) var(--tb-ease-out, ease), background-color var(--tb-motion-fast, 120ms) ease;
}

.upload-dragger-wrap :deep(.el-upload-dragger:hover) .upload-icon-circle {
  background: #e1ecff;
  transform: translateY(-1px);
}

.upload-icon-circle .el-icon--upload {
  font-size: 24px !important;
  margin-bottom: 0 !important;
  color: var(--tb-color-primary, #2563eb) !important;
}

.el-upload__text {
  font-size: 13px;
  color: var(--tb-color-text, #344054);
}

.primary-text {
  color: var(--tb-color-primary, #2563eb);
  font-weight: 600;
}

.dragger-hint {
  font-size: 11px;
  color: var(--tb-color-text-placeholder, #98a2b3);
}

.visually-hidden {
  display: none !important;
}

@keyframes upload-ready-in {
  from {
    opacity: 0;
    transform: translateY(4px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}

@media (max-width: 640px) {
  .ready-file-card {
    height: auto;
    min-height: 142px;
    align-items: flex-start;
    flex-wrap: wrap;
    padding: 14px;
  }

  .file-actions-col {
    width: 100%;
    flex-direction: row;
    justify-content: flex-end;
  }
}

@media (prefers-reduced-motion: reduce) {
  .ready-file-card,
  .upload-icon-circle {
    animation: none !important;
    transition: none !important;
  }
}
</style>
