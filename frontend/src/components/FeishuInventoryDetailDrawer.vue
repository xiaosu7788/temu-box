<script setup lang="ts">
import { computed, ref } from 'vue'
import type { SkuResult } from '../types'
import { formatFeishuField } from '../feishuFormat'

const props = defineProps<{
  modelValue: boolean
  item: SkuResult | null
  columns: string[]
}>()

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
}>()

const activeTab = ref('detail')
const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value),
})

const title = computed(() => props.item?.product_name || props.item?.sku || 'SKU 详情')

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

function isUrl(value: string) {
  return /^https?:\/\//i.test(value.trim())
}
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
        <span v-if="item?.sku" class="detail-sku">{{ item.sku }}</span>
      </div>
    </template>
    <el-tabs v-model="activeTab" class="detail-tabs">
      <el-tab-pane label="详情" name="detail">
        <div v-if="fields.length" class="detail-grid">
          <div v-for="field in fields" :key="field.label" class="detail-field">
            <span class="detail-label">{{ field.label }}</span>
            <a
              v-if="isUrl(field.value)"
              class="detail-link"
              :href="field.value"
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
}

.detail-sku {
  color: #667085;
  font-size: 13px;
}

.detail-tabs :deep(.el-tabs__header) {
  margin-bottom: 16px;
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
  border-bottom: 1px solid #edf0f5;
}

.detail-label {
  color: #667085;
  font-size: 12px;
  line-height: 1.4;
}

.detail-value {
  color: #1d2939;
  font-size: 14px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.detail-link {
  width: fit-content;
  color: #2563eb;
  font-size: 14px;
  line-height: 1.5;
  text-decoration: none;
}

.detail-link:hover {
  text-decoration: underline;
}

@media (max-width: 640px) {
  .detail-grid {
    grid-template-columns: 1fr;
  }
}
</style>
