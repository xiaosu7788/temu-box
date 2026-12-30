<script setup lang="ts">
import { computed, ref } from 'vue'
import type { SkuResult } from '../types'
import { formatFeishuField, imagePreviewUrl, isLinkValue, linkHref } from '../feishuFormat'

const props = defineProps<{
  modelValue: boolean
  item: SkuResult | null
  columns: string[]
  titleOverride?: string
  showSku?: boolean
}>()

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
}>()

const activeTab = ref('detail')
const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value),
})

const title = computed(() => props.titleOverride || props.item?.product_name || props.item?.sku || '详情')

const fields = computed(() => {
  const columns = props.columns.length
    ? props.columns
    : Object.keys(props.item?.fields || {})
  return columns
    .map((column) => {
      const rawValue = props.item?.fields?.[column] ?? (column === props.item?.sku ? props.item?.sku : '') ?? ''
      return {
        label: column,
        value: formatFeishuField(column, String(rawValue)),
      }
    })
    .filter((field) => String(field.value).trim())
})

</script>

<template>
  <el-drawer
    v-model="visible"
    direction="rtl"
    size="min(720px, 94vw)"
    class="feishu-detail-drawer"
  >
    <template #header>
      <div class="detail-header">
        <h3>{{ title }}</h3>
        <span v-if="showSku !== false && item?.sku" class="detail-sku">{{ item.sku }}</span>
      </div>
    </template>
    <el-tabs v-model="activeTab" class="detail-tabs">
      <el-tab-pane label="详情" name="detail">
        <div v-if="fields.length" class="detail-grid">
          <div v-for="field in fields" :key="field.label" class="detail-field">
            <span class="detail-label">{{ field.label }}</span>
            <el-image
              v-if="imagePreviewUrl(field.value)"
              class="detail-image"
              :src="imagePreviewUrl(field.value)"
              :preview-src-list="[imagePreviewUrl(field.value)]"
              :initial-index="0"
              fit="contain"
              preview-teleported
              hide-on-click-modal
            />
            <a
              v-else-if="isLinkValue(field.value)"
              class="detail-link"
              :href="linkHref(field.value)"
              target="_blank"
              rel="noopener noreferrer"
            >
              打开链接
            </a>
            <span v-else class="detail-value">{{ field.value }}</span>
          </div>
        </div>
        <el-empty v-else :image-size="48" description="暂无详情" />
      </el-tab-pane>
    </el-tabs>
  </el-drawer>
</template>

<style scoped>
.detail-header {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.detail-header h3 {
  margin: 0;
  font-size: 20px;
  line-height: 1.35;
  letter-spacing: -.01em;
}

.detail-sku {
  color: var(--tb-color-text-muted, #667085);
  font-size: 13px;
}

.detail-tabs :deep(.el-tabs__header) {
  margin-bottom: 18px;
}

.detail-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 18px 28px;
}

.detail-field {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--tb-color-border-subtle, #edf0f4);
}

.detail-label {
  color: var(--tb-color-text-muted, #667085);
  font-size: 12px;
  line-height: 1.4;
}

.detail-value {
  color: var(--tb-color-text-strong, #101828);
  font-size: 14px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}

.detail-link {
  display: inline-flex;
  width: fit-content;
  align-items: center;
  color: var(--tb-color-primary, #2563eb);
  font-size: 14px;
  line-height: 1.5;
  font-weight: 500;
  text-decoration: none;
}

.detail-link:hover {
  color: var(--tb-color-primary-hover, #1d4ed8);
  text-decoration: underline;
  text-underline-offset: 2px;
}

.detail-image {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  max-width: 100%;
  overflow: hidden;
  border: 1px solid var(--tb-color-border, #e4e7ec);
  border-radius: 8px;
  background: var(--tb-color-surface-subtle, #f8fafc);
  transition: transform var(--tb-motion-base, 180ms) var(--tb-ease-out, ease), box-shadow var(--tb-motion-base, 180ms) ease;
}

.detail-image :deep(.el-image__inner) {
  display: block;
  max-width: 100%;
  max-height: 200px;
  object-fit: contain;
}

.detail-image:hover {
  transform: scale(1.015);
  box-shadow: var(--tb-shadow-md, 0 8px 24px rgba(16, 24, 40, .08));
}

@media (max-width: 640px) {
  .detail-grid {
    grid-template-columns: 1fr;
  }
}
</style>
