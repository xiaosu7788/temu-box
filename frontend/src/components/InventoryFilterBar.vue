<script setup lang="ts">
import { computed } from 'vue'
import { Refresh, RefreshLeft, Search } from '@element-plus/icons-vue'
import type { InventoryItemFilters } from '../api'

const props = withDefaults(defineProps<{
  modelValue: InventoryItemFilters
  isFeishuSource?: boolean
  loading?: boolean
  itemsLoading?: boolean
  showRefresh?: boolean
}>(), {
  isFeishuSource: false,
  loading: false,
  itemsLoading: false,
  showRefresh: true,
})

const emit = defineEmits<{
  'update:modelValue': [value: InventoryItemFilters]
  search: []
  refresh: []
}>()

const query = computed({
  get: () => props.modelValue.query ?? '',
  set: (value: string) => emit('update:modelValue', { ...props.modelValue, query: value }),
})

function searchItems() {
  emit('search')
}

function clearSearch() {
  emit('update:modelValue', { ...props.modelValue, query: '' })
  emit('search')
}
</script>

<template>
  <div class="inventory-search-shell">
    <div class="inventory-toolbar">
      <div class="inventory-search-group">
        <el-input
          v-model="query"
          clearable
          :placeholder="isFeishuSource ? '搜索任意字段' : '搜索 SKU / 类型'"
          :title="isFeishuSource ? '可按飞书表格任意字段搜索，如子SKU编码、产品名、供应商' : '可按 SKU、类型搜索，如 MB131-100 或 6件套'"
          :prefix-icon="Search"
          @keyup.enter="searchItems"
          @clear="searchItems"
        />
        <el-button type="primary" :icon="Search" :loading="itemsLoading" @click="searchItems">查询</el-button>
      </div>
      <el-button
        class="inventory-reset-button"
        :icon="RefreshLeft"
        :disabled="!query"
        @click="clearSearch"
      >
        显示全部
      </el-button>
      <div v-if="showRefresh || $slots.actions" class="inventory-toolbar__actions">
        <slot name="actions" />
        <el-button v-if="showRefresh" :icon="Refresh" :loading="loading" @click="emit('refresh')">刷新</el-button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.inventory-search-shell {
  flex: 0 0 auto;
  background: var(--tb-color-surface, #fff);
  border: 1px solid var(--tb-color-border, #e4e7ec);
  border-radius: 14px;
  box-shadow: 0 1px 2px rgba(16, 24, 40, .03), 0 10px 28px rgba(16, 24, 40, .04);
}

.inventory-search-shell :deep(.inventory-toolbar) {
  padding: 10px 14px;
  background: transparent;
  border: 0;
  border-radius: 0;
  box-shadow: none;
}

.inventory-search-shell :deep(.inventory-toolbar .el-input) {
  width: auto;
}

.inventory-search-group {
  flex: 0 1 520px;
  min-width: 280px;
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 3px;
  background: #f7f9fc;
  border: 1px solid transparent;
  border-radius: 11px;
  transition: background-color 160ms ease, border-color 160ms ease, box-shadow 160ms ease;
}

.inventory-search-group:focus-within {
  background: #fff;
  border-color: rgba(37, 99, 235, .55);
  box-shadow: 0 0 0 3px rgba(37, 99, 235, .12);
}

.inventory-search-group :deep(.el-input) {
  flex: 1;
  min-width: 0;
  width: auto;
}

.inventory-search-group :deep(.el-input__wrapper) {
  min-height: 32px;
  padding: 0 8px;
  background: transparent;
  border-radius: 8px;
  box-shadow: none !important;
}

.inventory-search-group :deep(.el-button) {
  flex: 0 0 auto;
  height: 32px;
  margin: 0;
  padding: 0 12px;
  border: 0;
  border-radius: 8px;
  font-weight: 500;
  box-shadow: 0 1px 2px rgba(37, 99, 235, .25);
  transition: background-color 140ms ease, box-shadow 140ms ease, transform 140ms ease;
}

.inventory-search-group :deep(.el-button:hover) {
  box-shadow: 0 2px 6px rgba(37, 99, 235, .28);
}

.inventory-search-group :deep(.el-button:active) {
  transform: scale(.97);
}

.inventory-reset-button {
  color: var(--tb-color-text-muted, #667085);
  background: transparent;
  border-color: transparent;
  border-radius: 9px;
}

.inventory-reset-button:hover:not(.is-disabled) {
  color: var(--tb-color-text, #344054);
  background: #f2f5f9;
}

@media (max-width: 720px) {
  .inventory-search-group {
    flex: 1 1 100%;
    min-width: 0;
  }

  .inventory-search-shell :deep(.inventory-toolbar__actions) {
    margin-left: 0;
  }
}

@media (prefers-reduced-motion: reduce) {
  .inventory-search-group,
  .inventory-search-group :deep(.el-button) {
    transition: none !important;
  }
}
</style>
