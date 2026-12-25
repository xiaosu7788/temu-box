<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { ArrowDown, Filter, Refresh, RefreshLeft, Search } from '@element-plus/icons-vue'
import type { InventoryFilterOptions, InventoryItemFilters } from '../api'
import { notifyWarning } from '../feedback'

const props = withDefaults(defineProps<{
  modelValue: InventoryItemFilters
  isFeishuSource: boolean
  options?: InventoryFilterOptions
  loading?: boolean
  itemsLoading?: boolean
  showRefresh?: boolean
}>(), {
  options: () => ({ suppliers: [], shipFrom: [], productStatuses: [], sourceSheets: [] }),
  loading: false,
  itemsLoading: false,
  showRefresh: true,
})

const emit = defineEmits<{
  'update:modelValue': [value: InventoryItemFilters]
  search: []
  refresh: []
}>()

type AdvancedForm = {
  sourceSheet: string
  priceMin: number | null
  priceMax: number | null
  rowMin: number | null
  rowMax: number | null
  supplier: string
  shipFrom: string
  productStatus: string
  germanyCostMin: number | null
  germanyCostMax: number | null
  ukCostMin: number | null
  ukCostMax: number | null
}

function emptyAdvancedForm(): AdvancedForm {
  return {
    sourceSheet: '',
    priceMin: null,
    priceMax: null,
    rowMin: null,
    rowMax: null,
    supplier: '',
    shipFrom: '',
    productStatus: '',
    germanyCostMin: null,
    germanyCostMax: null,
    ukCostMin: null,
    ukCostMax: null,
  }
}

function advancedFromFilters(filters: InventoryItemFilters): AdvancedForm {
  return {
    sourceSheet: filters.sourceSheet ?? '',
    priceMin: filters.priceMin ?? null,
    priceMax: filters.priceMax ?? null,
    rowMin: filters.rowMin ?? null,
    rowMax: filters.rowMax ?? null,
    supplier: filters.supplier ?? '',
    shipFrom: filters.shipFrom ?? '',
    productStatus: filters.productStatus ?? '',
    germanyCostMin: filters.germanyCostMin ?? null,
    germanyCostMax: filters.germanyCostMax ?? null,
    ukCostMin: filters.ukCostMin ?? null,
    ukCostMax: filters.ukCostMax ?? null,
  }
}

const advancedVisible = ref(false)
const advancedPanelRef = ref<HTMLElement | null>(null)
const advancedForm = ref<AdvancedForm>(advancedFromFilters(props.modelValue))

const query = computed({
  get: () => props.modelValue.query ?? '',
  set: (value: string) => emit('update:modelValue', { ...props.modelValue, query: value }),
})

const activeFilterCount = computed(() => {
  const filters = props.modelValue
  const values = props.isFeishuSource
    ? [
        filters.supplier,
        filters.shipFrom,
        filters.productStatus,
        filters.germanyCostMin,
        filters.germanyCostMax,
        filters.ukCostMin,
        filters.ukCostMax,
      ]
    : [filters.sourceSheet, filters.priceMin, filters.priceMax, filters.rowMin, filters.rowMax]
  return values.filter((value) => value !== '' && value !== null && value !== undefined).length
})

watch(() => props.isFeishuSource, () => {
  advancedVisible.value = false
  advancedForm.value = emptyAdvancedForm()
  emit('update:modelValue', { query: props.modelValue.query ?? '' })
})

function searchItems() {
  emit('search')
}

function clearSearch() {
  advancedForm.value = emptyAdvancedForm()
  advancedVisible.value = false
  emit('update:modelValue', { query: '' })
  emit('search')
}

function validateAdvanced() {
  const form = advancedForm.value
  if (props.isFeishuSource) {
    if (form.germanyCostMin !== null && form.germanyCostMax !== null && form.germanyCostMin > form.germanyCostMax) {
      notifyWarning('德国成本最低价不能高于最高价')
      return false
    }
    if (form.ukCostMin !== null && form.ukCostMax !== null && form.ukCostMin > form.ukCostMax) {
      notifyWarning('英国成本最低价不能高于最高价')
      return false
    }
    return true
  }
  if (form.priceMin !== null && form.priceMax !== null && form.priceMin > form.priceMax) {
    notifyWarning('最低价格不能高于最高价格')
    return false
  }
  if (form.rowMin !== null && form.rowMax !== null && form.rowMin > form.rowMax) {
    notifyWarning('起始行号不能高于结束行号')
    return false
  }
  return true
}

function applyAdvanced() {
  if (!validateAdvanced()) return
  const form = advancedForm.value
  const next: InventoryItemFilters = props.isFeishuSource
    ? {
        query: props.modelValue.query ?? '',
        supplier: form.supplier.trim(),
        shipFrom: form.shipFrom.trim(),
        productStatus: form.productStatus.trim(),
        germanyCostMin: form.germanyCostMin,
        germanyCostMax: form.germanyCostMax,
        ukCostMin: form.ukCostMin,
        ukCostMax: form.ukCostMax,
      }
    : {
        query: props.modelValue.query ?? '',
        sourceSheet: form.sourceSheet.trim(),
        priceMin: form.priceMin,
        priceMax: form.priceMax,
        rowMin: form.rowMin,
        rowMax: form.rowMax,
      }
  emit('update:modelValue', next)
  emit('search')
}

function clearAdvanced() {
  advancedForm.value = emptyAdvancedForm()
  emit('update:modelValue', { query: props.modelValue.query ?? '' })
  emit('search')
}

async function toggleAdvanced() {
  advancedVisible.value = !advancedVisible.value
  if (!advancedVisible.value) return
  await nextTick()
  advancedPanelRef.value?.querySelector<HTMLInputElement>('input')?.focus()
}
</script>

<template>
  <div class="inventory-search-shell" :class="{ 'is-advanced-open': advancedVisible }" @keydown.esc="advancedVisible = false">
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
      <el-button :icon="RefreshLeft" :disabled="!query && !activeFilterCount" @click="clearSearch">显示全部</el-button>
      <el-button
        class="inventory-advanced-toggle"
        :class="{ 'is-open': advancedVisible, 'has-filters': activeFilterCount > 0 }"
        :icon="Filter"
        :aria-expanded="advancedVisible"
        aria-controls="inventory-advanced-panel"
        @click="toggleAdvanced"
      >
        高级搜索
        <span v-if="activeFilterCount" class="inventory-filter-count">{{ activeFilterCount }}</span>
        <el-icon class="inventory-advanced-arrow" :class="{ 'is-open': advancedVisible }"><ArrowDown /></el-icon>
      </el-button>
      <div class="inventory-toolbar__actions">
        <slot name="actions" />
        <el-button v-if="showRefresh" :icon="Refresh" :loading="loading" @click="emit('refresh')">刷新</el-button>
      </div>
    </div>

    <div
      id="inventory-advanced-panel"
      ref="advancedPanelRef"
      class="inventory-advanced-reveal"
      :class="{ 'is-open': advancedVisible }"
      :aria-hidden="!advancedVisible"
      :inert="!advancedVisible"
    >
      <div class="inventory-advanced-reveal__inner">
        <div class="inventory-advanced-panel">
          <div class="advanced-fields">
            <template v-if="isFeishuSource">
              <div class="advanced-field">
                <span>供应商</span>
                <el-select v-model="advancedForm.supplier" clearable filterable placeholder="全部">
                  <el-option v-for="supplier in options.suppliers" :key="supplier" :label="supplier" :value="supplier" />
                </el-select>
              </div>
              <div class="advanced-field">
                <span>发货地</span>
                <el-select v-model="advancedForm.shipFrom" clearable filterable placeholder="全部">
                  <el-option v-for="origin in options.shipFrom" :key="origin" :label="origin" :value="origin" />
                </el-select>
              </div>
              <div class="advanced-field">
                <span>产品状态</span>
                <el-select v-model="advancedForm.productStatus" clearable placeholder="全部">
                  <el-option v-for="status in options.productStatuses" :key="status" :label="status" :value="status" />
                </el-select>
              </div>
              <div class="advanced-field">
                <span>德国成本区间</span>
                <div class="advanced-range" @keyup.enter="applyAdvanced">
                  <el-input-number v-model="advancedForm.germanyCostMin" :min="0" :precision="2" :controls="false" placeholder="最低">
                    <template #prefix>¥</template>
                  </el-input-number>
                  <em>—</em>
                  <el-input-number v-model="advancedForm.germanyCostMax" :min="0" :precision="2" :controls="false" placeholder="最高">
                    <template #prefix>¥</template>
                  </el-input-number>
                </div>
              </div>
              <div class="advanced-field">
                <span>英国成本区间</span>
                <div class="advanced-range" @keyup.enter="applyAdvanced">
                  <el-input-number v-model="advancedForm.ukCostMin" :min="0" :precision="2" :controls="false" placeholder="最低">
                    <template #prefix>¥</template>
                  </el-input-number>
                  <em>—</em>
                  <el-input-number v-model="advancedForm.ukCostMax" :min="0" :precision="2" :controls="false" placeholder="最高">
                    <template #prefix>¥</template>
                  </el-input-number>
                </div>
              </div>
            </template>
            <template v-else>
              <div class="advanced-field">
                <span>来源工作表</span>
                <el-select v-model="advancedForm.sourceSheet" clearable filterable allow-create default-first-option placeholder="选择或输入">
                  <el-option v-for="sheet in options.sourceSheets" :key="sheet" :label="sheet" :value="sheet" />
                </el-select>
              </div>
              <div class="advanced-field">
                <span>价格区间</span>
                <div class="advanced-range" @keyup.enter="applyAdvanced">
                  <el-input-number v-model="advancedForm.priceMin" :min="0" :precision="2" :controls="false" placeholder="最低">
                    <template #prefix>¥</template>
                  </el-input-number>
                  <em>—</em>
                  <el-input-number v-model="advancedForm.priceMax" :min="0" :precision="2" :controls="false" placeholder="最高">
                    <template #prefix>¥</template>
                  </el-input-number>
                </div>
              </div>
              <div class="advanced-field">
                <span>行号区间</span>
                <div class="advanced-range" @keyup.enter="applyAdvanced">
                  <el-input-number v-model="advancedForm.rowMin" :min="1" :controls="false" placeholder="起始" />
                  <em>—</em>
                  <el-input-number v-model="advancedForm.rowMax" :min="1" :controls="false" placeholder="结束" />
                </div>
              </div>
            </template>
          </div>
          <div class="advanced-actions">
            <el-button type="primary" :icon="Search" :loading="itemsLoading" @click="applyAdvanced">应用筛选</el-button>
            <el-button @click="clearAdvanced">清空条件</el-button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.inventory-search-shell {
  flex: 0 0 auto;
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 10px;
  box-shadow: 0 1px 3px rgba(16, 24, 40, .04), 0 1px 2px rgba(16, 24, 40, .02);
  transition: border-color .2s ease, box-shadow .2s ease;
}

.inventory-search-shell.is-advanced-open {
  border-color: #c9daf7;
  box-shadow: 0 4px 18px rgba(37, 99, 235, .07);
}

.inventory-search-shell :deep(.inventory-toolbar) {
  padding: 10px 12px;
  background: transparent;
  border: 0;
  border-radius: 0;
  box-shadow: none;
}

.inventory-search-shell :deep(.inventory-toolbar .el-input) {
  width: auto;
}

.inventory-search-group {
  flex: 0 1 440px;
  min-width: 280px;
  display: flex;
  align-items: center;
  border-radius: 8px;
  transition: box-shadow .18s ease;
}

.inventory-search-group:focus-within {
  box-shadow: 0 0 0 3px rgba(64, 158, 255, .12);
}

.inventory-search-group :deep(.el-input) {
  flex: 1;
  min-width: 0;
  width: auto;
}

.inventory-search-group :deep(.el-input__wrapper) {
  border-radius: 8px 0 0 8px;
}

.inventory-search-group :deep(.el-button) {
  margin-left: -1px;
  padding-left: 14px;
  padding-right: 14px;
  border-radius: 0 8px 8px 0;
}

.inventory-advanced-toggle {
  border-radius: 8px;
  transition: color .18s ease, border-color .18s ease, background-color .18s ease;
}

.inventory-advanced-toggle.is-open,
.inventory-advanced-toggle.has-filters {
  color: var(--primary);
  border-color: color-mix(in srgb, var(--primary) 45%, var(--border));
  background: #f3f8ff;
}

.inventory-advanced-toggle.is-open {
  background: #eaf4ff;
}

.inventory-filter-count {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 18px;
  height: 18px;
  margin-left: 6px;
  padding: 0 5px;
  border-radius: 999px;
  color: #fff;
  background: var(--primary);
  font-size: 11px;
  line-height: 1;
  font-variant-numeric: tabular-nums;
}

.inventory-advanced-arrow {
  margin-left: 4px;
  font-size: 12px;
  transition: transform .2s ease;
}

.inventory-advanced-arrow.is-open {
  transform: rotate(180deg);
}

.inventory-advanced-reveal {
  display: grid;
  grid-template-rows: 0fr;
  opacity: 0;
  visibility: hidden;
  transition:
    grid-template-rows .24s cubic-bezier(.2, .7, .2, 1),
    opacity .18s ease,
    visibility 0s linear .24s;
}

.inventory-advanced-reveal.is-open {
  grid-template-rows: 1fr;
  opacity: 1;
  visibility: visible;
  transition:
    grid-template-rows .24s cubic-bezier(.2, .7, .2, 1),
    opacity .18s ease,
    visibility 0s;
}

.inventory-advanced-reveal__inner {
  min-height: 0;
  overflow: hidden;
}

.inventory-advanced-panel {
  display: flex;
  align-items: flex-end;
  justify-content: flex-start;
  gap: 12px 20px;
  flex-wrap: wrap;
  margin: 0;
  padding: 12px;
  background: #f8fafc;
  border-top: 1px solid var(--border);
}

.advanced-fields {
  display: flex;
  align-items: flex-end;
  gap: 16px;
  flex-wrap: wrap;
}

.advanced-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.advanced-field > span {
  font-size: 12px;
  font-weight: 500;
  line-height: 1.2;
  color: var(--text-muted);
}

.advanced-field :deep(.el-select) {
  width: 180px;
}

.advanced-range {
  display: flex;
  align-items: center;
  gap: 8px;
}

.advanced-range :deep(.el-input-number) {
  width: 118px;
}

.advanced-range em {
  font-style: normal;
  color: var(--el-text-color-placeholder);
}

.advanced-actions {
  display: flex;
  gap: 8px;
  margin-left: 0;
}

@media (max-width: 720px) {
  .inventory-search-group {
    flex: 1 1 100%;
    min-width: 0;
  }

  .inventory-search-shell :deep(.inventory-toolbar__actions) {
    margin-left: 0;
  }

  .advanced-actions {
    width: 100%;
  }

  .advanced-actions .el-button {
    flex: 1;
  }
}

@media (prefers-reduced-motion: reduce) {
  .inventory-search-shell,
  .inventory-search-group,
  .inventory-advanced-toggle,
  .inventory-advanced-arrow,
  .inventory-advanced-reveal {
    transition: none !important;
  }
}
</style>
