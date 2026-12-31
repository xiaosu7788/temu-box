<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Refresh } from '@element-plus/icons-vue'
import {
  errorMessage,
  getAdminFeishuTableColumnSettings,
  getAdminInventoryItems,
  getFeishuTableColumnValues,
  getFeishuTableRecords,
  getInventoryItems,
  saveAdminFeishuColumnWidths,
  saveAdminFeishuColumns,
  saveAdminFeishuTableColumnWidths,
  saveAdminFeishuTableColumns,
} from '../api'
import type { InventoryItemFilters } from '../api'
import { notifyError } from '../feedback'
import type { FeishuTableSource, InventoryStatus, SkuResult, TableFilterCondition } from '../types'
import FeishuInventoryDetailDrawer from './FeishuInventoryDetailDrawer.vue'
import FeishuInventoryTable from './FeishuInventoryTable.vue'
import FeishuTableTitleDropdown from './FeishuTableTitleDropdown.vue'
import InventoryFilterBar from './InventoryFilterBar.vue'
import TablePaginationBar from './ui/TablePaginationBar.vue'

const props = defineProps<{
  tables: FeishuTableSource[]
  selectedTableId: number | null
  mode: 'user' | 'admin'
  primaryStatus?: InventoryStatus | null
  initialPrimaryData?: { items: SkuResult[]; total: number } | null
}>()

const emit = defineEmits<{
  'update:selectedTableId': [value: number]
  'table-change': [value: number]
}>()

const prefetchedPrimary = props.initialPrimaryData
const items = ref<SkuResult[]>(prefetchedPrimary?.items ?? [])
const columns = ref<string[]>([])
const columnWidths = ref<Record<string, number>>({})
const total = ref(prefetchedPrimary?.total ?? 0)
const page = ref(1)
const pageSize = ref(10)
const loading = ref(false)
const error = ref('')
const filters = ref<InventoryItemFilters>({ query: '', filters: [], filterMatch: 'all' })
const customFilters = ref<InventoryItemFilters>({ query: '', filters: [], filterMatch: 'all' })
const appliedQuery = ref('')
const appliedFilters = ref<TableFilterCondition[]>([])
const appliedFilterMatch = ref<'all' | 'any'>('all')
const detailVisible = ref(false)
const detailItem = ref<SkuResult | null>(null)
const columnSettingsCache = new Map<number, { columns: string[]; widths: Record<string, number> }>()
const loadedTableKey = ref(prefetchedPrimary ? 'primary' : '')
let loadSequence = 0

const selectedTable = computed(() => props.tables.find((table) => table.id === props.selectedTableId) ?? null)
const isPrimary = computed(() => !selectedTable.value || selectedTable.value.is_primary)
const isEditable = computed(() => props.mode === 'admin')
const primaryUsable = computed(() => Boolean(props.primaryStatus && props.primaryStatus.inventory_enabled !== false))
const primaryExists = computed(() => Boolean(props.primaryStatus?.exists))
const currentTableLabel = computed(
  () => selectedTable.value?.name || props.primaryStatus?.source_name || 'SKU基础信息表',
)
function hasFilterValue(value: unknown) {
  if (value === '' || value === null || value === undefined) return false
  if (Array.isArray(value)) return value.length > 0
  return true
}

const emptyText = computed(() => {
  if (isPrimary.value) {
    const hasFilters = Object.values(filters.value).some(hasFilterValue)
    return hasFilters ? '没有找到匹配的数据，试试调整筛选条件' : '暂无数据'
  }
  return appliedQuery.value || appliedFilters.value.length
    ? '没有找到匹配的数据，试试调整筛选条件'
    : '暂无数据'
})

const effectiveColumns = computed(() => {
  if (columns.value.length) return columns.value
  if (isPrimary.value && props.primaryStatus?.columns?.length) return props.primaryStatus.columns
  const firstFields = items.value.find((item) => item.fields && Object.keys(item.fields).length)?.fields
  return firstFields ? Object.keys(firstFields) : ['内容']
})

const filterColumns = computed(() => {
  if (columns.value.length) return columns.value
  if (isPrimary.value && props.primaryStatus?.columns?.length) return props.primaryStatus.columns
  const firstFields = items.value.find((item) => item.fields && Object.keys(item.fields).length)?.fields
  return firstFields ? Object.keys(firstFields) : []
})

const activeSourceId = computed(
  () => props.selectedTableId ?? props.tables.find((table) => table.is_primary)?.id ?? null,
)

async function loadFilterColumnValues(column: string) {
  if (!activeSourceId.value) return []
  return await getFeishuTableColumnValues(activeSourceId.value, column)
}

const storageKey = computed(() => {
  if (isPrimary.value) return props.primaryStatus?.source_name || 'SKU基础信息表'
  return `feishu-table-${selectedTable.value?.id || 0}`
})

function mergeOrder(base: string[], preferred: string[]) {
  const available = new Set(base)
  const ordered = preferred.filter((column) => available.has(column))
  const seen = new Set(ordered)
  return ordered.concat(base.filter((column) => !seen.has(column)))
}

function syncPrimaryColumns() {
  columns.value = [...(props.primaryStatus?.columns || [])]
  columnWidths.value = { ...(props.primaryStatus?.column_widths || {}) }
}

async function loadPrimary() {
  if (!primaryExists.value) {
    items.value = []
    total.value = 0
    return
  }
  const data = await (props.mode === 'admin'
    ? getAdminInventoryItems(filters.value, page.value, pageSize.value)
    : getInventoryItems(filters.value, page.value, pageSize.value))
  items.value = data.items
  total.value = data.total
}

async function loadCustom() {
  const table = selectedTable.value
  if (!table) {
    items.value = []
    total.value = 0
    return
  }
  const cachedSettings = props.mode === 'admin' ? columnSettingsCache.get(table.id) : undefined
  const [data, settings] = await Promise.all([
    getFeishuTableRecords(table.id, {
      query: appliedQuery.value,
      filters: appliedFilters.value,
      filterMatch: appliedFilterMatch.value,
      page: page.value,
      page_size: pageSize.value,
    }),
    props.mode === 'admin'
      ? (cachedSettings ? Promise.resolve(cachedSettings) : getAdminFeishuTableColumnSettings(table.id))
      : Promise.resolve(null),
  ])
  if (props.mode === 'admin' && settings && !cachedSettings) {
    columnSettingsCache.set(table.id, settings)
  }
  items.value = data.items
  total.value = data.total
  page.value = data.page
  columns.value = settings ? mergeOrder(data.columns, settings.columns) : data.columns
  columnWidths.value = settings?.widths || data.column_widths || {}
}

async function load() {
  const sequence = ++loadSequence
  error.value = ''
  loading.value = true
  try {
    if (isPrimary.value) {
      await loadPrimary()
    } else {
      await loadCustom()
    }
  } catch (err) {
    if (sequence !== loadSequence) return
    items.value = []
    total.value = 0
    error.value = errorMessage(err)
    notifyError(err)
  } finally {
    if (sequence === loadSequence) loading.value = false
  }
}

function searchPrimary() {
  page.value = 1
  void load()
}

function searchCustom() {
  appliedQuery.value = (customFilters.value.query ?? '').trim()
  appliedFilters.value = (customFilters.value.filters ?? []).map((condition) => ({ ...condition }))
  appliedFilterMatch.value = customFilters.value.filterMatch === 'any' ? 'any' : 'all'
  page.value = 1
  void load()
}

function handleSizeChange() {
  page.value = 1
  void load()
}

function openDetail(item: SkuResult) {
  detailItem.value = item
  detailVisible.value = true
}

function handleTableSelect(id: number) {
  emit('update:selectedTableId', id)
  emit('table-change', id)
}

function handleReorder(next: string[]) {
  if (!isEditable.value || !next.length) return
  columns.value = [...next]
  if (isPrimary.value) {
    void saveAdminFeishuColumns(columns.value).catch(notifyError)
    return
  }
  if (selectedTable.value) {
    const current = columnSettingsCache.get(selectedTable.value.id)
    columnSettingsCache.set(selectedTable.value.id, {
      columns: [...next],
      widths: current?.widths || { ...columnWidths.value },
    })
    void saveAdminFeishuTableColumns(selectedTable.value.id, columns.value).catch(notifyError)
  }
}

function handleResize(payload: { column: string; width: number }) {
  if (!isEditable.value) return
  columnWidths.value = {
    ...columnWidths.value,
    [payload.column]: payload.width,
  }
  if (isPrimary.value) {
    void saveAdminFeishuColumnWidths(columnWidths.value).catch(notifyError)
    return
  }
  if (selectedTable.value) {
    const current = columnSettingsCache.get(selectedTable.value.id)
    columnSettingsCache.set(selectedTable.value.id, {
      columns: current?.columns || [...columns.value],
      widths: { ...columnWidths.value },
    })
    void saveAdminFeishuTableColumnWidths(selectedTable.value.id, columnWidths.value).catch(notifyError)
  }
}

function tableKeyFor(id: number | null) {
  const table = props.tables.find((item) => item.id === id) ?? null
  return !table || table.is_primary ? 'primary' : `table:${id}`
}

watch(() => props.selectedTableId, (nextId, previousId) => {
  const nextKey = tableKeyFor(nextId)
  if (
    nextKey === loadedTableKey.value
    && (nextId === previousId || previousId === null || previousId === undefined)
  ) {
    return
  }
  loadedTableKey.value = nextKey
  page.value = 1
  customFilters.value = { query: '', filters: [], filterMatch: 'all' }
  appliedQuery.value = ''
  appliedFilters.value = []
  appliedFilterMatch.value = 'all'
  filters.value = { query: '', filters: [], filterMatch: 'all' }
  items.value = []
  columns.value = []
  columnWidths.value = {}
  detailVisible.value = false
  if (isPrimary.value) syncPrimaryColumns()
  void load()
}, { immediate: true })

watch(() => props.primaryStatus?.exists, () => {
  if (isPrimary.value) void load()
})

watch(() => props.primaryStatus?.columns, (value) => {
  if (isPrimary.value) columns.value = [...(value || [])]
}, { immediate: true })

watch(() => props.primaryStatus?.column_widths, (value) => {
  if (isPrimary.value) columnWidths.value = { ...(value || {}) }
}, { immediate: true, deep: true })

defineExpose({ reload: load })
</script>

<template>
  <div class="feishu-table-workspace">
    <header class="feishu-table-workspace__header">
      <div class="feishu-table-workspace__identity">
        <FeishuTableTitleDropdown
          :tables="tables"
          :model-value="selectedTableId"
          :label="currentTableLabel"
          @update:model-value="handleTableSelect"
        />
      </div>
      <div class="feishu-table-workspace__actions">
        <slot name="actions" />
        <el-button
          v-if="mode === 'user'"
          class="feishu-table-workspace__refresh"
          :icon="Refresh"
          :loading="loading"
          @click="load"
        >
          刷新
        </el-button>
      </div>
    </header>

    <InventoryFilterBar
      v-if="isPrimary && primaryUsable"
      v-model="filters"
      class="feishu-table-workspace__filter"
      :is-feishu-source="true"
      :columns="filterColumns"
      :load-column-values="loadFilterColumnValues"
      :loading="loading"
      :items-loading="loading"
      :show-refresh="false"
      @search="searchPrimary"
    />

    <InventoryFilterBar
      v-else-if="!isPrimary"
      v-model="customFilters"
      class="feishu-table-workspace__filter"
      :is-feishu-source="true"
      :columns="filterColumns"
      :load-column-values="loadFilterColumnValues"
      :loading="loading"
      :items-loading="loading"
      :show-refresh="false"
      @search="searchCustom"
    />

    <section v-if="!isPrimary || primaryUsable" class="feishu-table-workspace__panel">
      <div v-if="error" class="feishu-table-workspace__error">
        <el-empty :image-size="64" :description="error">
          <el-button type="primary" @click="load">重新加载</el-button>
        </el-empty>
      </div>
      <div v-else class="feishu-table-workspace__scroll inventory-table-scroll">
        <FeishuInventoryTable
          :items="items"
          :columns="effectiveColumns"
          :loading="loading"
          :storage-key="storageKey"
          :column-sortable="isEditable"
          :column-resizable="isEditable"
          :column-widths="columnWidths"
          :empty-text="emptyText"
          @detail="openDetail"
          @reorder="handleReorder"
          @resize="handleResize"
        />
      </div>
      <div class="feishu-table-workspace__footer">
        <TablePaginationBar
          v-model:page="page"
          v-model:page-size="pageSize"
          :total="total"
          @size-change="handleSizeChange"
          @current-change="() => load()"
        >
          <el-tag
            v-if="isPrimary && mode === 'admin' && primaryStatus && !primaryStatus.cache_valid"
            type="warning"
            size="small"
            effect="plain"
          >
            缓存待同步
          </el-tag>
        </TablePaginationBar>
      </div>
    </section>

    <FeishuInventoryDetailDrawer
      v-model="detailVisible"
      :item="detailItem"
      :columns="effectiveColumns"
      :show-sku="isPrimary"
    />
  </div>
</template>

<style scoped>
.feishu-table-workspace {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-height: 0;
  width: 100%;
  overflow: hidden;
  background: var(--tb-color-surface, #fff);
  border: 1px solid var(--tb-color-border, #e4e7ec);
  border-radius: 14px;
  box-shadow: 0 1px 2px rgba(16, 24, 40, .03), 0 10px 28px rgba(16, 24, 40, .04);
}

.feishu-table-workspace__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex: 0 0 auto;
  min-height: 56px;
  padding: 8px 14px 8px 12px;
  background: linear-gradient(180deg, #fff 0%, #fcfdff 100%);
  border-bottom: 1px solid var(--tb-color-border-subtle, #edf0f4);
}

.feishu-table-workspace__identity {
  display: flex;
  flex: 1 1 auto;
  align-items: center;
  min-width: 0;
}

.feishu-table-workspace__actions {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 8px;
}

.feishu-table-workspace__actions :deep(.el-button),
.feishu-table-workspace__refresh.el-button {
  height: 32px;
  padding: 0 12px;
  color: var(--tb-color-text, #344054);
  background: var(--tb-color-surface, #fff);
  border-color: var(--tb-color-border, #e4e7ec);
  border-radius: 9px;
  font-weight: 500;
  box-shadow: var(--tb-shadow-xs, 0 1px 2px rgba(16, 24, 40, .05));
  transition: color 140ms ease, background-color 140ms ease, border-color 140ms ease, transform 140ms ease;
}

.feishu-table-workspace__actions :deep(.el-button:hover),
.feishu-table-workspace__refresh.el-button:hover {
  color: var(--tb-color-text-strong, #101828);
  background: var(--tb-color-surface-subtle, #f8fafc);
  border-color: var(--tb-color-border-strong, #d0d5dd);
}

.feishu-table-workspace__actions :deep(.el-button:active),
.feishu-table-workspace__refresh.el-button:active {
  transform: scale(.97);
}

.feishu-table-workspace__actions :deep(.el-button--primary) {
  color: var(--tb-color-primary, #2563eb);
  background: var(--tb-color-primary-softer, #f5f8ff);
  border-color: rgba(37, 99, 235, .24);
  box-shadow: none;
}

.feishu-table-workspace__actions :deep(.el-button--primary:hover) {
  color: var(--tb-color-primary-hover, #1d4ed8);
  background: var(--tb-color-primary-soft, #eef4ff);
  border-color: rgba(37, 99, 235, .4);
}

.feishu-table-workspace :deep(.inventory-search-shell) {
  flex: 0 0 auto;
  background: transparent;
  border: 0;
  border-radius: 0;
  box-shadow: none;
}

.feishu-table-workspace :deep(.inventory-search-shell .inventory-toolbar) {
  padding: 10px 16px;
  border-bottom: 1px solid var(--tb-color-border-subtle, #edf0f4);
}

.feishu-table-workspace__panel {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-height: 0;
  margin: 0;
  padding: 0;
  overflow: hidden;
  background: transparent;
  border: 0;
  border-radius: 0;
  box-shadow: none;
}

.feishu-table-workspace__scroll,
.feishu-table-workspace__error {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}

.feishu-table-workspace__error {
  display: flex;
  align-items: center;
  justify-content: center;
}

.feishu-table-workspace__footer {
  flex: 0 0 auto;
  padding: 8px 16px;
  background: var(--tb-color-surface, #fff);
  border-top: 1px solid var(--tb-color-border-subtle, #edf0f4);
}

@media (max-width: 720px) {
  .feishu-table-workspace__header {
    flex-wrap: wrap;
    padding: 8px 12px;
  }

  .feishu-table-workspace__footer {
    padding: 8px 12px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .feishu-table-workspace__actions :deep(.el-button),
  .feishu-table-workspace__refresh.el-button {
    transition: none;
  }
}

</style>
