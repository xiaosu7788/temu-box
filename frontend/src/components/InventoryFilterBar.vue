<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Close, Filter, Plus, Refresh, RefreshLeft, Search } from '@element-plus/icons-vue'
import type { InventoryItemFilters } from '../api'
import type { TableFilterCondition, TableFilterOperator } from '../types'

const props = withDefaults(defineProps<{
  modelValue: InventoryItemFilters
  columns?: string[]
  isFeishuSource?: boolean
  loading?: boolean
  itemsLoading?: boolean
  showRefresh?: boolean
  loadColumnValues?: (column: string) => Promise<string[]>
}>(), {
  columns: () => [],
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

const operatorOptions: Array<{ value: TableFilterOperator; label: string }> = [
  { value: 'contains', label: '包含' },
  { value: 'not_contains', label: '不包含' },
  { value: 'equals', label: '等于' },
  { value: 'not_equals', label: '不等于' },
  { value: 'starts_with', label: '开头是' },
  { value: 'ends_with', label: '结尾是' },
  { value: 'is_empty', label: '为空' },
  { value: 'not_empty', label: '不为空' },
  { value: 'gte', label: '大于等于' },
  { value: 'lte', label: '小于等于' },
  { value: 'gt', label: '大于' },
  { value: 'lt', label: '小于' },
]

const filterVisible = ref(false)
const draftConditions = ref<TableFilterCondition[]>([])
const draftMatch = ref<'all' | 'any'>('all')
const filterError = ref('')
const columnValues = ref<Record<string, string[]>>({})
const loadingColumns = ref<string[]>([])
const activeValueIndex = ref<number | null>(null)
let suggestionCloseTimer: ReturnType<typeof setTimeout> | null = null
let columnValuesVersion = 0

const query = computed({
  get: () => props.modelValue.query ?? '',
  set: (value: string) => emit('update:modelValue', { ...props.modelValue, query: value }),
})
const activeConditions = computed(() => props.modelValue.filters ?? [])
const activeFilterCount = computed(() => activeConditions.value.length)
const activeFilterMatch = computed(() => props.modelValue.filterMatch === 'any' ? 'any' : 'all')
const hasActiveFilters = computed(() => Boolean(query.value || activeFilterCount.value))
const defaultColumn = computed(() => {
  const preferred = props.columns.find((column) => !/(图|图片|视频|附件|pdf|链接)$/i.test(column.trim()))
  return preferred ?? props.columns[0] ?? ''
})

function needsValue(operator: TableFilterOperator) {
  return operator !== 'is_empty' && operator !== 'not_empty'
}

function operatorLabel(operator: TableFilterOperator) {
  return operatorOptions.find((option) => option.value === operator)?.label ?? operator
}

function conditionLabel(condition: TableFilterCondition) {
  if (!needsValue(condition.operator)) return `${condition.column} ${operatorLabel(condition.operator)}`
  return `${condition.column} ${operatorLabel(condition.operator)} ${condition.value}`
}

function cloneDraft() {
  draftConditions.value = (props.modelValue.filters ?? []).map((condition) => ({ ...condition }))
  draftMatch.value = props.modelValue.filterMatch === 'any' ? 'any' : 'all'
  filterError.value = ''
  activeValueIndex.value = null
}

function addCondition() {
  if (!props.columns.length) return
  filterError.value = ''
  draftConditions.value.push({
    column: defaultColumn.value,
    operator: 'equals',
    value: '',
  })
  void ensureColumnValues(defaultColumn.value)
}

function resetColumnValues() {
  columnValuesVersion += 1
  columnValues.value = {}
  loadingColumns.value = []
  activeValueIndex.value = null
}

async function ensureColumnValues(column: string) {
  if (!column || !props.loadColumnValues || columnValues.value[column] !== undefined) return
  if (loadingColumns.value.includes(column)) return
  const version = columnValuesVersion
  loadingColumns.value = [...loadingColumns.value, column]
  try {
    const values = await props.loadColumnValues(column)
    if (version !== columnValuesVersion) return
    columnValues.value = { ...columnValues.value, [column]: values }
  } catch {
    if (version !== columnValuesVersion) return
    columnValues.value = { ...columnValues.value, [column]: [] }
  } finally {
    if (version === columnValuesVersion) {
      loadingColumns.value = loadingColumns.value.filter((item) => item !== column)
    }
  }
}

function handleColumnChange(condition: TableFilterCondition) {
  condition.value = ''
  filterError.value = ''
  activeValueIndex.value = null
  void ensureColumnValues(condition.column)
}

function removeDraft(index: number) {
  draftConditions.value.splice(index, 1)
  filterError.value = ''
  activeValueIndex.value = null
}

function clearSuggestionTimer() {
  if (suggestionCloseTimer !== null) {
    clearTimeout(suggestionCloseTimer)
    suggestionCloseTimer = null
  }
}

function openValueSuggestions(index: number, condition: TableFilterCondition) {
  clearSuggestionTimer()
  activeValueIndex.value = index
  void ensureColumnValues(condition.column)
}

function closeValueSuggestions() {
  clearSuggestionTimer()
  suggestionCloseTimer = setTimeout(() => {
    activeValueIndex.value = null
    suggestionCloseTimer = null
  }, 120)
}

function selectValueSuggestion(condition: TableFilterCondition, value: string) {
  clearSuggestionTimer()
  condition.value = value
  activeValueIndex.value = null
}

function valueSuggestions(condition: TableFilterCondition) {
  const options = columnValues.value[condition.column] || []
  const keyword = condition.value.trim().toLowerCase()
  const matched = keyword
    ? options.filter((option) => option.toLowerCase().includes(keyword))
    : options
  return matched.slice(0, 80)
}

function handleOperatorChange(condition: TableFilterCondition, index: number) {
  if (!needsValue(condition.operator) && activeValueIndex.value === index) {
    activeValueIndex.value = null
  }
}

function applyFilters() {
  filterError.value = ''
  activeValueIndex.value = null
  const hasIncompleteValue = draftConditions.value.some(
    (condition) => condition.column && needsValue(condition.operator) && !condition.value.trim(),
  )
  if (hasIncompleteValue) {
    filterError.value = '有筛选条件还没有填写值'
    return
  }
  const next = draftConditions.value
    .filter((condition) => condition.column)
    .map((condition) => ({
      column: condition.column,
      operator: condition.operator,
      value: needsValue(condition.operator) ? condition.value.trim() : '',
    }))
  emit('update:modelValue', {
    ...props.modelValue,
    filters: next,
    filterMatch: draftMatch.value,
  })
  emit('search')
  filterVisible.value = false
}

function clearFilters() {
  draftConditions.value = []
  draftMatch.value = 'all'
  filterError.value = ''
  activeValueIndex.value = null
  emit('update:modelValue', {
    ...props.modelValue,
    filters: [],
    filterMatch: 'all',
  })
  emit('search')
  filterVisible.value = false
}

function clearActiveFilters() {
  activeValueIndex.value = null
  emit('update:modelValue', {
    ...props.modelValue,
    filters: [],
    filterMatch: 'all',
  })
  emit('search')
}

function removeActive(index: number) {
  emit('update:modelValue', {
    ...props.modelValue,
    filters: activeConditions.value.filter((_, current) => current !== index),
  })
  emit('search')
}

function searchItems() {
  emit('search')
}

function clearSearch() {
  activeValueIndex.value = null
  emit('update:modelValue', {
    ...props.modelValue,
    query: '',
    filters: [],
    filterMatch: 'all',
  })
  emit('search')
}

watch(filterVisible, (visible) => {
  if (!visible) {
    activeValueIndex.value = null
    return
  }
  cloneDraft()
  resetColumnValues()
  if (!draftConditions.value.length && props.columns.length) {
    draftConditions.value.push({
      column: defaultColumn.value,
      operator: 'equals',
      value: '',
    })
  }
  for (const condition of draftConditions.value) {
    void ensureColumnValues(condition.column)
  }
})

watch(
  () => props.columns.join('\u0001'),
  () => resetColumnValues(),
)

watch(
  () => [props.modelValue.filters, props.modelValue.filterMatch] as const,
  () => {
    if (!filterVisible.value) cloneDraft()
  },
  { deep: true },
)

onBeforeUnmount(clearSuggestionTimer)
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
      <div class="inventory-toolbar__tools">
        <el-popover
          v-if="isFeishuSource"
          v-model:visible="filterVisible"
          placement="bottom-end"
          :width="620"
          trigger="click"
          popper-class="inventory-filter-popover"
          :show-arrow="false"
        >
          <template #reference>
            <el-button
              class="inventory-filter-trigger"
              :class="{ 'is-active': activeFilterCount > 0 }"
              :icon="Filter"
              :disabled="!columns.length"
            >
              筛选
              <span v-if="activeFilterCount" class="inventory-filter-count">{{ activeFilterCount }}</span>
            </el-button>
          </template>
          <div class="inventory-filter-panel">
            <div class="inventory-filter-panel__head">
              <span class="inventory-filter-panel__title">筛选条件</span>
              <el-radio-group v-model="draftMatch" size="small">
                <el-radio-button value="all">全部满足</el-radio-button>
                <el-radio-button value="any">任一满足</el-radio-button>
              </el-radio-group>
            </div>
            <div v-if="draftConditions.length" class="inventory-filter-rows">
              <div v-for="(condition, index) in draftConditions" :key="index" class="inventory-filter-condition">
                <div class="inventory-filter-row">
                  <el-select
                    v-model="condition.column"
                    filterable
                    :teleported="false"
                    :fit-input-width="false"
                    placeholder="选择列"
                    class="inventory-filter-column"
                    @change="handleColumnChange(condition)"
                  >
                    <el-option v-for="column in columns" :key="column" :label="column" :value="column" />
                  </el-select>
                  <el-select
                    v-model="condition.operator"
                    :teleported="false"
                    class="inventory-filter-operator"
                    @change="handleOperatorChange(condition, index)"
                  >
                    <el-option
                      v-for="option in operatorOptions"
                      :key="option.value"
                      :label="option.label"
                      :value="option.value"
                    />
                  </el-select>
                  <el-input
                    v-if="needsValue(condition.operator)"
                    v-model="condition.value"
                    clearable
                    placeholder="选择或输入筛选值"
                    class="inventory-filter-value"
                    @focus="openValueSuggestions(index, condition)"
                    @blur="closeValueSuggestions"
                    @keydown.enter.prevent="applyFilters"
                  />
                  <span v-else class="inventory-filter-value-placeholder">无需填写</span>
                  <el-button
                    class="inventory-filter-remove"
                    link
                    :icon="Close"
                    aria-label="删除条件"
                    @click="removeDraft(index)"
                  />
                </div>
                <div
                  v-if="activeValueIndex === index && valueSuggestions(condition).length"
                  class="inventory-filter-suggestions"
                >
                  <button
                    v-for="option in valueSuggestions(condition)"
                    :key="option"
                    type="button"
                    class="inventory-filter-suggestion"
                    :title="option"
                    @mousedown.prevent
                    @click="selectValueSuggestion(condition, option)"
                  >
                    {{ option }}
                  </button>
                </div>
              </div>
            </div>
            <div v-if="filterError" class="inventory-filter-error">{{ filterError }}</div>
            <div class="inventory-filter-panel__footer">
              <el-button link :icon="Plus" :disabled="!columns.length" @click="addCondition">添加条件</el-button>
              <div class="inventory-filter-panel__actions">
                <el-button @click="clearFilters">清空</el-button>
                <el-button type="primary" @click="applyFilters">应用筛选</el-button>
              </div>
            </div>
          </div>
        </el-popover>
        <el-button
          class="inventory-reset-button"
          :icon="RefreshLeft"
          :disabled="!hasActiveFilters"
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
    <div v-if="activeFilterCount" class="inventory-active-filters">
      <span class="inventory-active-filters__label">{{ activeFilterMatch === 'any' ? '任一' : '全部' }}</span>
      <span
        v-for="(condition, index) in activeConditions"
        :key="index"
        class="inventory-active-filter"
        :title="conditionLabel(condition)"
      >
        <span class="inventory-active-filter__text">{{ conditionLabel(condition) }}</span>
        <button
          type="button"
          class="inventory-active-filter__remove"
          aria-label="移除筛选条件"
          @click="removeActive(index)"
        >
          ×
        </button>
      </span>
      <button type="button" class="inventory-active-filters__clear" @click="clearActiveFilters">清空筛选</button>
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

.inventory-toolbar__tools {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-left: auto;
}

.inventory-toolbar__tools :deep(.inventory-toolbar__actions) {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-left: 0;
}

.inventory-filter-trigger,
.inventory-reset-button {
  height: 34px;
  border-radius: 9px;
  transition: color 140ms ease, background-color 140ms ease, border-color 140ms ease, box-shadow 140ms ease;
}

.inventory-filter-trigger {
  color: var(--tb-color-text, #344054);
  background: #fff;
  border-color: var(--tb-color-border, #d9e1ec);
}

.inventory-filter-trigger:hover:not(.is-disabled) {
  color: var(--tb-color-primary, #2563eb);
  border-color: rgba(37, 99, 235, .35);
  background: #f8fbff;
}

.inventory-filter-trigger.is-active {
  color: var(--tb-color-primary, #2563eb);
  background: #f0f6ff;
  border-color: rgba(37, 99, 235, .35);
  box-shadow: inset 0 0 0 1px rgba(37, 99, 235, .06);
}

.inventory-filter-count {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 18px;
  height: 18px;
  margin-left: 5px;
  padding: 0 5px;
  border-radius: 999px;
  color: #fff;
  background: var(--tb-color-primary, #2563eb);
  font-size: 11px;
  font-weight: 600;
  line-height: 1;
}

.inventory-reset-button {
  color: var(--tb-color-text-muted, #667085);
  background: transparent;
  border-color: transparent;
}

.inventory-reset-button:hover:not(.is-disabled) {
  color: var(--tb-color-text, #344054);
  background: #f2f5f9;
}

.inventory-active-filters {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  padding: 0 14px 10px;
}

.inventory-active-filters__label {
  color: #98a2b3;
  font-size: 12px;
}

.inventory-active-filter {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
  max-width: 300px;
  padding: 3px 5px 3px 9px;
  color: #475467;
  background: #f4f7fb;
  border: 1px solid #e3eaf3;
  border-radius: 999px;
  font-size: 12px;
  line-height: 1.45;
}

.inventory-active-filter__text {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.inventory-active-filter__remove {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 17px;
  height: 17px;
  padding: 0;
  color: #98a2b3;
  background: transparent;
  border: 0;
  border-radius: 50%;
  cursor: pointer;
  font-size: 14px;
  line-height: 1;
  transition: color 140ms ease, background-color 140ms ease;
}

.inventory-active-filter__remove:hover {
  color: #d92d20;
  background: #fee4e2;
}

.inventory-active-filters__clear {
  padding: 3px 6px;
  color: var(--tb-color-primary, #2563eb);
  background: transparent;
  border: 0;
  border-radius: 6px;
  cursor: pointer;
  font-size: 12px;
  transition: background-color 140ms ease;
}

.inventory-active-filters__clear:hover {
  background: #eef4ff;
}

@media (max-width: 720px) {
  .inventory-search-group {
    flex: 1 1 100%;
    min-width: 0;
  }

  .inventory-toolbar__tools {
    width: 100%;
    margin-left: 0;
  }
}

@media (prefers-reduced-motion: reduce) {
  .inventory-search-group,
  .inventory-search-group :deep(.el-button),
  .inventory-filter-trigger,
  .inventory-reset-button,
  .inventory-active-filter__remove,
  .inventory-active-filters__clear {
    transition: none !important;
  }
}
</style>

<style>
.inventory-filter-popover {
  max-width: calc(100vw - 24px);
  padding: 0 !important;
  border: 1px solid var(--tb-color-border, #e4e7ec) !important;
  border-radius: 14px !important;
  box-shadow: 0 16px 40px rgba(16, 24, 40, .14), 0 2px 6px rgba(16, 24, 40, .06) !important;
}

.inventory-filter-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 14px;
}

.inventory-filter-panel__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.inventory-filter-panel__title {
  color: #1d2939;
  font-size: 14px;
  font-weight: 600;
}

.inventory-filter-rows {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-right: 2px;
}

.inventory-filter-condition {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.inventory-filter-row {
  display: grid;
  grid-template-columns: minmax(130px, 1.1fr) 118px minmax(110px, 1fr) 28px;
  align-items: center;
  gap: 6px;
}

.inventory-filter-row .el-select,
.inventory-filter-row .el-input {
  width: 100%;
}

.inventory-filter-value-placeholder {
  padding-left: 4px;
  color: #98a2b3;
  font-size: 13px;
}

.inventory-filter-suggestions {
  display: flex;
  flex-direction: column;
  max-height: 168px;
  padding: 4px;
  overflow-y: auto;
  background: #fff;
  border: 1px solid #e4e7ec;
  border-radius: 10px;
  box-shadow: 0 8px 18px rgba(16, 24, 40, .08);
}

.inventory-filter-suggestion {
  flex: 0 0 auto;
  min-width: 0;
  padding: 6px 8px;
  overflow: hidden;
  color: #344054;
  background: transparent;
  border: 0;
  border-radius: 6px;
  cursor: pointer;
  font-size: 12.5px;
  line-height: 1.35;
  text-align: left;
  text-overflow: ellipsis;
  white-space: nowrap;
  transition: color 120ms ease, background-color 120ms ease;
}

.inventory-filter-suggestion:hover,
.inventory-filter-suggestion:focus-visible {
  color: var(--tb-color-primary, #2563eb);
  background: #f2f6fc;
  outline: none;
}

.inventory-filter-panel__footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding-top: 2px;
}

.inventory-filter-panel__actions {
  display: flex;
  gap: 8px;
}

.inventory-filter-error {
  color: #d92d20;
  font-size: 12px;
}

@media (max-width: 640px) {
  .inventory-filter-panel__head {
    align-items: flex-start;
    flex-direction: column;
  }

  .inventory-filter-row {
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  }

  .inventory-filter-value,
  .inventory-filter-value-placeholder {
    grid-column: 1 / 2;
  }

  .inventory-filter-remove {
    grid-column: 2 / 3;
    justify-self: end;
  }
}
</style>
