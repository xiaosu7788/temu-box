<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { Delete, Edit, Filter, Plus, Refresh, Search, Upload } from '@element-plus/icons-vue'
import { canAdminModule, isAdminUser } from '../permissions'
import type { UploadFile } from 'element-plus'
import { applyPendingInventory, createInventoryItem, deleteInventoryItem, discardPendingInventory, getAdminInventory, getAdminInventoryItems, getPendingInventory, previewInventory, rebuildInventory, saveAdminFeishuColumnWidths, saveAdminFeishuColumns, updateInventoryItem } from '../api'
import type { InventoryItemFilters } from '../api'
import { confirmAction, notifyError, notifySuccess } from '../feedback'
import type { InventoryDiffItem, InventoryPreview, InventoryStatus, SkuResult } from '../types'
import AdminHalfHeadcost from './AdminHalfHeadcost.vue'
import AdminWeightHeadcost from './AdminWeightHeadcost.vue'
import InventoryTopbar from '../components/InventoryTopbar.vue'
import CopyableText from '../components/CopyableText.vue'
import FeishuInventoryTable from '../components/FeishuInventoryTable.vue'
import FeishuInventoryDetailDrawer from '../components/FeishuInventoryDetailDrawer.vue'
type InventoryTab = 'inventory' | 'half-headcost' | 'weight-headcost'

const activeTab = ref<InventoryTab>('inventory')
const status = ref<InventoryStatus | null>(null)
/** 头程名单是独立后台权限：没授权时不显示标签页，也不发起请求 */
const canHeadcost = computed(() => status.value?.headcost_enabled === true)
const canHalf = computed(() => canHeadcost.value && canAdminModule('half_headcost'))
const canWeight = computed(() => canHeadcost.value && canAdminModule('weight_headcost'))
const halfHeadcostRef = ref<{ reload: () => Promise<void> } | null>(null)
const weightHeadcostRef = ref<{ reload: () => Promise<void> } | null>(null)
const inventorySummary = computed(() => [
  { label: 'SKU', value: status.value?.sku_count || 0 },
  { label: '文件', value: status.value?.exists ? '正常' : '缺失' },
  { label: '大小', value: formatSize(status.value?.size ?? null) },
  { label: '缓存', value: status.value?.cache_valid ? '有效' : '待重建' },
  { label: '更新', value: status.value?.modified_at || '-' },
])
const items = ref<SkuResult[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(30)
const loading = ref(false)
const itemsLoading = ref(false)
const deleting = ref<string | null>(null)
const editing = ref<string | null>(null)
const itemDialogVisible = ref(false)
const itemSaving = ref(false)
const itemForm = ref({ sku: '', price: null as number | null, set_type: '单品', manual_combo: false })
const itemFormMode = ref<'create' | 'edit'>('create')

const inventoryEnabled = computed(() => status.value?.inventory_enabled !== false)
const isFeishuSource = computed(() => status.value?.source_type === 'feishu')
const feishuColumnOverride = ref<string[] | null>(null)
const feishuColumnWidths = ref<Record<string, number>>({})
const feishuColumns = computed(() => {
  const base = status.value?.columns ?? []
  const override = feishuColumnOverride.value
  if (!override?.length) return base
  const available = new Set(base)
  const ordered = override.filter((column) => available.has(column))
  const seen = new Set(ordered)
  return ordered.concat(base.filter((column) => !seen.has(column)))
})
const inventoryTabLabel = computed(() => isFeishuSource.value ? (status.value?.source_name || 'SKU基础信息表') : '库存数据')
const detailVisible = ref(false)
const detailItem = ref<SkuResult | null>(null)

// query 为唯一搜索框：同时匹配 SKU 与类型
const filters = ref<InventoryItemFilters>({ query: '' })
const advancedVisible = ref(false)
const advancedForm = ref({
  sourceSheet: '',
  priceMin: null as number | null,
  priceMax: null as number | null,
  rowMin: null as number | null,
  rowMax: null as number | null,
})
const knownSheets = ref<string[]>([])
const activeFilterCount = computed(() => {
  const f = filters.value
  const values = isFeishuSource.value
    ? [f.priceMin, f.priceMax]
    : [f.sourceSheet, f.priceMin, f.priceMax, f.rowMin, f.rowMax]
  return values
    .filter((v) => v !== '' && v !== null && v !== undefined).length
})


/** 顶栏刷新按钮：按当前标签刷新对应内容 */
function refreshActiveTab() {
  if (activeTab.value === 'half-headcost' && canHalf.value) {
    void halfHeadcostRef.value?.reload()
    return
  }
  if (activeTab.value === 'weight-headcost' && canWeight.value) {
    void weightHeadcostRef.value?.reload()
    return
  }
  // 当前标签没权限（权限被收回）时落回库存数据
  if (!canHalf.value && activeTab.value === 'half-headcost') activeTab.value = 'inventory'
  if (!canWeight.value && activeTab.value === 'weight-headcost') activeTab.value = 'inventory'
  void load()
}

function openCreateDialog() {
  if (isFeishuSource.value) return
  itemFormMode.value = 'create'
  itemForm.value = { sku: '', price: null, set_type: '单品', manual_combo: false }
  itemDialogVisible.value = true
}

function openDetail(item: SkuResult) {
  detailItem.value = item
  detailVisible.value = true
}

function onFeishuReorder(columns: string[]) {
  feishuColumnOverride.value = [...columns]
  void saveAdminFeishuColumns(columns).catch(() => {})
}

function onFeishuResize(payload: { column: string; width: number }) {
  const next = {
    ...feishuColumnWidths.value,
    [payload.column]: payload.width,
  }
  feishuColumnWidths.value = next
  void saveAdminFeishuColumnWidths(next).catch(() => {})
}

watch(() => status.value?.source_name, () => {
  feishuColumnOverride.value = null
})

function openEditDialog(item: SkuResult) {
  itemFormMode.value = 'edit'
  editing.value = item.sku
  itemForm.value = { sku: item.sku, price: item.price ?? null, set_type: item.set_type || '单品', manual_combo: Boolean(item.manual_combo) }
  itemDialogVisible.value = true
}

async function saveItem() {
  if (isFeishuSource.value) return
  const payload = {
    sku: itemForm.value.sku.trim(),
    price: itemForm.value.price,
    set_type: itemForm.value.set_type.trim() || '单品',
    manual_combo: itemForm.value.manual_combo,
  }
  if (!payload.sku) {
    notifyError('请输入 SKU')
    return
  }
  itemSaving.value = true
  try {
    if (itemFormMode.value === 'create') {
      await createInventoryItem(payload)
      notifySuccess('库存明细已添加')
    } else if (editing.value) {
      await updateInventoryItem(editing.value, payload)
      notifySuccess('库存明细已更新')
    }
    itemDialogVisible.value = false
    editing.value = null
    await load()
  } catch (error) {
    notifyError(error)
  } finally {
    itemSaving.value = false
  }
}

function formatSize(size: number | null) {
  if (size === null) return '-'
  return size > 1024 * 1024 ? `${(size / 1024 / 1024).toFixed(1)} MB` : `${(size / 1024).toFixed(0)} KB`
}

async function refreshStatus() {
  status.value = await getAdminInventory()
  feishuColumnWidths.value = { ...(status.value.column_widths || {}) }
}

async function loadItems() {
  if (!inventoryEnabled.value || (!status.value?.exists && !(isFeishuSource.value && status.value?.configured))) return
  itemsLoading.value = true
  try {
    const data = await getAdminInventoryItems(filters.value, page.value, pageSize.value)
    items.value = data.items
    total.value = data.total
    const sheets = data.items.map((i) => i.source_sheet).filter((s): s is string => Boolean(s))
    knownSheets.value = [...new Set([...knownSheets.value, ...sheets])].sort()
    if (isFeishuSource.value && status.value && !status.value.exists) await refreshStatus()
  } catch (error) {
    notifyError(error)
  } finally {
    itemsLoading.value = false
  }
}

async function load() {
  try {
    await refreshStatus()
    if (inventoryEnabled.value && (status.value?.exists || (isFeishuSource.value && status.value?.configured))) {
      await loadItems()
    } else {
      items.value = []
      total.value = 0
    }
  } catch (error) {
    notifyError(error)
  }
}

function searchItems() {
  page.value = 1
  void loadItems()
}

function handlePageSizeChange() {
  page.value = 1
  void loadItems()
}

function clearSearch() {
  filters.value = { query: '' }
  advancedForm.value = { sourceSheet: '', priceMin: null, priceMax: null, rowMin: null, rowMax: null }
  searchItems()
}

async function handleInventoryFile(file: UploadFile) {
  if (isFeishuSource.value) return
  if (!file.raw) return
  previewLoading.value = true
  try {
    const data = await previewInventory(file.raw)
    pendingPreview.value = data
    openPreviewDialog()
    notifySuccess('库存表已解析，请确认变更')
  } catch (error) {
    notifyError(error)
  } finally {
    previewLoading.value = false
  }
}

function applyAdvanced() {
  filters.value = {
    query: filters.value.query,
    sourceSheet: isFeishuSource.value ? '' : advancedForm.value.sourceSheet.trim(),
    priceMin: advancedForm.value.priceMin,
    priceMax: advancedForm.value.priceMax,
    rowMin: isFeishuSource.value ? null : advancedForm.value.rowMin,
    rowMax: isFeishuSource.value ? null : advancedForm.value.rowMax,
  }
  searchItems()
}

const previewDialogVisible = ref(false)
const previewLoading = ref(false)
const applying = ref(false)
const pendingPreview = ref<InventoryPreview | null>(null)
const previewTab = ref<'changed' | 'added' | 'removed'>('changed')
const keepSkus = ref<Set<string>>(new Set())
const skipSkus = ref<Set<string>>(new Set())
const previewQuery = ref('')

function previewMatches(item: InventoryDiffItem) {
  const keyword = previewQuery.value.trim().toUpperCase()
  return !keyword || item.sku.includes(keyword)
}

const filteredChanged = computed(() => (pendingPreview.value?.diff.changed ?? []).filter(previewMatches))
const filteredAdded = computed(() => (pendingPreview.value?.diff.added ?? []).filter(previewMatches))
const filteredRemoved = computed(() => (pendingPreview.value?.diff.removed ?? []).filter(previewMatches))

function formatPreview(item?: { price?: number; set_type?: string; source_sheet?: string }) {
  if (!item) return '-'
  const parts: string[] = []
  if (item.price != null) parts.push(`¥${item.price.toFixed(2)}`)
  if (item.set_type) parts.push(item.set_type)
  if (item.source_sheet) parts.push(item.source_sheet)
  return parts.join(' · ') || '-'
}

const skippedAdds = computed(() => {
  const removed = new Set(pendingPreview.value?.diff.removed.map((item) => item.sku) ?? [])
  return [...skipSkus.value].filter((sku) => !removed.has(sku)).length
})

const keptRemovals = computed(() => {
  const removed = new Set(pendingPreview.value?.diff.removed.map((item) => item.sku) ?? [])
  return [...skipSkus.value].filter((sku) => removed.has(sku)).length
})

function toggleKeep(sku: string) {
  const next = new Set(keepSkus.value)
  if (next.has(sku)) next.delete(sku)
  else next.add(sku)
  keepSkus.value = next
}

function toggleSkip(sku: string) {
  const next = new Set(skipSkus.value)
  if (next.has(sku)) next.delete(sku)
  else next.add(sku)
  skipSkus.value = next
}

/** 当前 tab 过滤后可见的 SKU（批量勾选只作用于搜索结果，符合所见即所选的预期） */
function visibleSkus(tab: 'changed' | 'added' | 'removed'): string[] {
  const list = tab === 'changed' ? filteredChanged.value : tab === 'added' ? filteredAdded.value : filteredRemoved.value
  return list.map((item) => item.sku)
}

/** 当前 tab 已经被勾选的条数 */
function selectedCount(tab: 'changed' | 'added' | 'removed'): number {
  const set = tab === 'changed' ? keepSkus.value : skipSkus.value
  return visibleSkus(tab).filter((sku) => set.has(sku)).length
}

function setTabSelection(tab: 'changed' | 'added' | 'removed', select: boolean) {
  const skus = visibleSkus(tab)
  if (!skus.length) return
  if (tab === 'changed') {
    const next = new Set(keepSkus.value)
    skus.forEach((sku) => (select ? next.add(sku) : next.delete(sku)))
    keepSkus.value = next
    return
  }
  const next = new Set(skipSkus.value)
  skus.forEach((sku) => (select ? next.add(sku) : next.delete(sku)))
  skipSkus.value = next
}

/** 手工维护项：Excel 里没有，后端自动保留 */
const protectedItems = computed(() => pendingPreview.value?.diff.protected ?? [])

function openPreviewDialog() {
  previewTab.value = 'changed'
  previewQuery.value = ''
  keepSkus.value = new Set()
  skipSkus.value = new Set()
  previewDialogVisible.value = true
}

async function checkPendingUpload() {
  if (!inventoryEnabled.value) return
  try {
    const data = await getPendingInventory()
    const target = data.pending
    if (target) {
      pendingPreview.value = target
      openPreviewDialog()
    }
  } catch {
    // 忽略：没有待确认上传
  }
}

async function applyPreview() {
  if (!pendingPreview.value) return
  applying.value = true
  try {
    const data = await applyPendingInventory([...keepSkus.value], [...skipSkus.value])
    notifySuccess(`${data.message}：共 ${data.sku_count} 个 SKU，保留旧值 ${data.kept} 项，跳过 ${data.skipped} 项`)
    previewDialogVisible.value = false
    pendingPreview.value = null
    page.value = 1
    await load()
  } catch (error) {
    notifyError(error)
  } finally {
    applying.value = false
  }
}

async function discardPreview() {
  applying.value = true
  try {
    await discardPendingInventory()
    notifySuccess('已取消本次上传')
    previewDialogVisible.value = false
    pendingPreview.value = null
  } catch (error) {
    notifyError(error)
  } finally {
    applying.value = false
  }
}

async function rebuild() {
  if (isFeishuSource.value) {
    loading.value = true
    try {
      await rebuildInventory()
      notifySuccess('飞书库存已同步')
      page.value = 1
      await load()
    } catch (error) {
      notifyError(error)
    } finally {
      loading.value = false
    }
    return
  }
  // 重建会以 Excel 为准重写公司库存明细，并清空排除名单，故需二次确认
  if (!await confirmAction('重建缓存会重新解析库存统计表，并以 Excel 为准覆盖当前公司的库存明细（手动添加/编辑的记录将丢失，已删除的 SKU 会重新出现）。是否继续？', '确认重建缓存')) return
  loading.value = true
  try {
    await rebuildInventory()
    notifySuccess('库存缓存已重建')
    page.value = 1
    await load()
  } catch (error) {
    notifyError(error)
  } finally {
    loading.value = false
  }
}

async function remove(item: SkuResult) {
  try {
    if (!await confirmAction(`删除库存明细 ${item.sku}？删除后会从当前库存查询中隐藏。`, '确认删除')) return
    deleting.value = item.sku
    await deleteInventoryItem(item.sku)
    notifySuccess('库存明细已删除')
    await load()
  } catch (error) {
    notifyError(error)
  } finally {
    deleting.value = null
  }
}

onMounted(() => {
  void load()
  void checkPendingUpload()
})
</script>

<template>
  <div class="admin-page admin-inventory-page admin-inventory-page--fixed">
    <!-- 页面标题行现在在内容区顶部，全局顶栏恢复成面包屑/搜索/版本/用户，与其他后台页面一致 -->
    <InventoryTopbar :admin="isAdminUser">
      <el-button :icon="Refresh" :loading="loading" @click="refreshActiveTab">刷新</el-button>
    </InventoryTopbar>

    <el-alert
      v-if="activeTab === 'inventory' && !inventoryEnabled"
      class="inventory-scope-alert"
      type="info"
      :closable="false"
      show-icon
      title="该公司尚未启用库存逻辑"
      description="该公司尚未接入库存逻辑；启用前需先确定库存数据来源与解析规则。"
    />
    <el-alert
      v-else-if="activeTab === 'inventory' && isFeishuSource && !status?.exists"
      class="inventory-scope-alert"
      :type="status?.configured ? 'info' : 'error'"
      :closable="false"
      show-icon
      :title="status?.configured ? '飞书库存尚未同步' : '飞书库存尚未配置'"
      :description="status?.configured ? '正在读取飞书数据；如未显示，请点击“同步飞书”。' : (status?.message || '请配置飞书 Wiki 链接和用户访问凭证。')"
    />

    <el-tabs v-model="activeTab" class="inventory-tabs inventory-tabs--fixed admin-inventory-tabs">
      <el-tab-pane name="inventory" :label="inventoryTabLabel">
      <!-- 搜索与操作统一放在卡片外，和切换器同层；状态信息并入「库存明细」副标题 -->
      <div v-if="inventoryEnabled" class="inventory-toolbar">
        <el-input
          v-model="filters.query"
          clearable
          :placeholder="isFeishuSource ? '搜索任意字段' : '搜索 SKU / 类型'"
          :title="isFeishuSource ? '可按飞书表格任意字段搜索，如子SKU编码、产品名、供应商' : '可按 SKU、类型搜索，如 MB131-100 或 6件套'"
          :prefix-icon="Search"
          @keyup.enter="searchItems"
          @clear="searchItems"
        />
        <el-button type="primary" :icon="Search" :loading="itemsLoading" @click="searchItems">查询</el-button>
        <el-button :disabled="!filters.query && !activeFilterCount" @click="clearSearch">显示全部</el-button>
        <el-button :icon="Filter" :type="activeFilterCount ? 'primary' : 'default'" @click="advancedVisible = !advancedVisible">
          高级搜索<span v-if="activeFilterCount"> ({{ activeFilterCount }})</span>
        </el-button>
        <div class="inventory-toolbar__actions">
          <el-upload v-if="!isFeishuSource" :show-file-list="false" :auto-upload="false" accept=".xlsx,.xlsm" @change="handleInventoryFile">
            <el-button type="primary" :icon="Upload" :loading="previewLoading">更新库存表</el-button>
          </el-upload>
          <el-button v-if="!isFeishuSource" type="success" :icon="Plus" @click="openCreateDialog">添加库存</el-button>
          <el-button :icon="Refresh" @click="rebuild">{{ isFeishuSource ? '同步飞书' : '重建缓存' }}</el-button>
        </div>
      </div>

      <div v-show="advancedVisible" class="inventory-advanced-panel">
        <div class="advanced-fields">
          <div v-if="!isFeishuSource" class="advanced-field">
            <span>来源工作表</span>
            <el-select v-model="advancedForm.sourceSheet" clearable filterable allow-create default-first-option placeholder="选择或输入">
              <el-option v-for="sheet in knownSheets" :key="sheet" :label="sheet" :value="sheet" />
            </el-select>
          </div>
          <div class="advanced-field">
            <span>{{ isFeishuSource ? '采购价区间' : '价格区间' }}</span>
            <div class="advanced-range">
              <el-input-number v-model="advancedForm.priceMin" :min="0" :precision="2" :controls="false" placeholder="最低" />
              <em>—</em>
              <el-input-number v-model="advancedForm.priceMax" :min="0" :precision="2" :controls="false" placeholder="最高" />
            </div>
          </div>
          <div v-if="!isFeishuSource" class="advanced-field">
            <span>行号区间</span>
            <div class="advanced-range">
              <el-input-number v-model="advancedForm.rowMin" :min="1" :controls="false" placeholder="起始" />
              <em>—</em>
              <el-input-number v-model="advancedForm.rowMax" :min="1" :controls="false" placeholder="结束" />
            </div>
          </div>
        </div>
        <div class="advanced-actions">
          <el-button type="primary" :icon="Search" @click="applyAdvanced">应用筛选</el-button>
          <el-button @click="clearSearch">清空条件</el-button>
        </div>
      </div>

      <section v-if="inventoryEnabled" class="section-band admin-inventory-data-panel">
      <div class="inventory-table-scroll">
        <FeishuInventoryTable
          v-if="isFeishuSource"
          :items="items"
          :columns="feishuColumns"
          :loading="itemsLoading"
          :storage-key="status?.source_name || 'SKU基础信息表'"
          :column-widths="feishuColumnWidths"
          :column-sortable="true"
          :column-resizable="true"
          @detail="openDetail"
          @reorder="onFeishuReorder"
          @resize="onFeishuResize"
        />
        <el-table v-else v-loading="itemsLoading" :data="items" height="100%" scrollbar-always-on stripe>
          <el-table-column label="SKU" min-width="200">
            <template #default="scope">
              <CopyableText :text="scope.row.sku" />
            </template>
          </el-table-column>
          <el-table-column label="价格" width="120" align="right" header-align="right">
            <template #default="scope">
              <span class="tabular-num">{{ scope.row.price != null ? `¥${scope.row.price.toFixed(2)}` : '-' }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="set_type" label="类型" width="120" />
          <el-table-column label="标记" width="110">
            <template #default="scope">
              <el-tag v-if="scope.row.manual_combo" type="warning" size="small">手动组合</el-tag>
              <span v-else class="muted">-</span>
            </template>
          </el-table-column>
          <el-table-column prop="source_sheet" label="来源工作表" min-width="150" />
          <el-table-column prop="source_row" label="行号" width="80" />
          <el-table-column prop="source_column" label="价格列" width="90" />
          <el-table-column label="操作" width="150" fixed="right"><template #default="scope"><el-button link type="primary" :icon="Edit" @click="openEditDialog(scope.row)">编辑</el-button><el-button link type="danger" :icon="Delete" :loading="deleting === scope.row.sku" @click="remove(scope.row)">删除</el-button></template></el-table-column>
        </el-table>
      </div>
      <div class="inventory-pagination-bar">
        <span class="inventory-total">共 {{ total }} 条</span>
        <el-tag v-if="status && !status.cache_valid" type="warning" size="small" effect="plain">
          {{ isFeishuSource ? '缓存待同步' : '缓存待重建' }}
        </el-tag>
        <el-pagination
          v-model:current-page="page"
          v-model:page-size="pageSize"
          :page-sizes="[10, 20, 30, 50, 100]"
          layout="sizes, prev, pager, next, jumper"
          :total="total"
          @size-change="handlePageSizeChange"
          @current-change="loadItems"
        />
      </div>
    </section>
      </el-tab-pane>
      <el-tab-pane v-if="canHalf" name="half-headcost" label="头程减半名单">
        <AdminHalfHeadcost ref="halfHeadcostRef" />
      </el-tab-pane>
      <el-tab-pane v-if="canWeight" name="weight-headcost" label="克重计算头程">
        <AdminWeightHeadcost ref="weightHeadcostRef" />
      </el-tab-pane>
    </el-tabs>
    <FeishuInventoryDetailDrawer
      v-model="detailVisible"
      :item="detailItem"
      :columns="feishuColumns"
    />

    <el-dialog v-model="itemDialogVisible" :title="itemFormMode === 'create' ? '添加库存明细' : '编辑库存明细'" width="min(520px, 92vw)">
      <el-form label-position="top" @submit.prevent="saveItem">
        <el-form-item label="SKU" required><el-input v-model="itemForm.sku" maxlength="255" placeholder="请输入 SKU" /></el-form-item>
        <el-form-item label="价格"><el-input-number v-model="itemForm.price" :min="0" :precision="2" :step="0.01" controls-position="right" placeholder="可留空" /></el-form-item>
        <el-form-item label="类型" required><el-input v-model="itemForm.set_type" maxlength="64" placeholder="例如：单品、6件套" /></el-form-item>
        <el-form-item label="手动组合">
          <el-checkbox v-model="itemForm.manual_combo">勾选后该 SKU 按库存货值计价（订单成本不再加头程），导出时货值列显示 /</el-checkbox>
        </el-form-item>
      </el-form>
      <template #footer><el-button @click="itemDialogVisible = false">取消</el-button><el-button type="primary" :loading="itemSaving" @click="saveItem">保存</el-button></template>
    </el-dialog>

    <el-dialog v-model="previewDialogVisible" title="确认公司库存表变更" width="min(880px, 94vw)" :close-on-click-modal="false">
      <div v-if="pendingPreview" class="inventory-preview">
        <el-alert type="info" :closable="false">
          上传于 {{ pendingPreview.uploaded_at }}，新表共 {{ pendingPreview.sku_count }} 个 SKU。默认应用全部变更，勾选条目可逐项调整。
        </el-alert>
        <el-alert
          v-if="protectedItems.length"
          class="preview-protected"
          type="success"
          :closable="false"
          show-icon
          :title="`另有 ${protectedItems.length} 条手工维护的库存记录已自动保留`"
          description="这些是后台「添加库存」手工录入的 SKU，Excel 里没有对应行。它们不会出现在「删除」里，本次变更也不会删掉它们。"
        />
        <div class="inventory-preview-search">
          <el-input v-model="previewQuery" clearable placeholder="输入 SKU 过滤" :prefix-icon="Search" />
        </div>
        <el-tabs v-model="previewTab">
          <el-tab-pane :label="`变更 (${pendingPreview.diff.changed.length})`" name="changed">
            <div class="preview-bulk">
              <span class="preview-bulk__count">已勾选 {{ selectedCount('changed') }} / {{ visibleSkus('changed').length }}</span>
              <el-button size="small" :disabled="!visibleSkus('changed').length" @click="setTabSelection('changed', true)">全选保留旧值</el-button>
              <el-button size="small" :disabled="!selectedCount('changed')" @click="setTabSelection('changed', false)">取消全选</el-button>
            </div>
            <el-table :data="filteredChanged" max-height="380">
              <el-table-column prop="sku" label="SKU" min-width="150" />
              <el-table-column label="当前值" min-width="120"><template #default="scope">{{ formatPreview(scope.row.old) }}</template></el-table-column>
              <el-table-column label="新值" min-width="120"><template #default="scope">{{ formatPreview(scope.row.new) }}</template></el-table-column>
              <el-table-column label="保留旧值" width="110" fixed="right">
                <template #default="scope">
                  <el-checkbox :model-value="keepSkus.has(scope.row.sku)" @change="toggleKeep(scope.row.sku)">保留</el-checkbox>
                </template>
              </el-table-column>
            </el-table>
          </el-tab-pane>
          <el-tab-pane :label="`新增 (${pendingPreview.diff.added.length})`" name="added">
            <div class="preview-bulk">
              <span class="preview-bulk__count">已勾选 {{ selectedCount('added') }} / {{ visibleSkus('added').length }}</span>
              <el-button size="small" :disabled="!visibleSkus('added').length" @click="setTabSelection('added', true)">全选跳过</el-button>
              <el-button size="small" :disabled="!selectedCount('added')" @click="setTabSelection('added', false)">取消全选</el-button>
            </div>
            <el-table :data="filteredAdded" max-height="380">
              <el-table-column prop="sku" label="SKU" min-width="150" />
              <el-table-column label="新值" min-width="120"><template #default="scope">{{ formatPreview(scope.row.new) }}</template></el-table-column>
              <el-table-column label="跳过" width="110" fixed="right">
                <template #default="scope">
                  <el-checkbox :model-value="skipSkus.has(scope.row.sku)" @change="toggleSkip(scope.row.sku)">跳过</el-checkbox>
                </template>
              </el-table-column>
            </el-table>
          </el-tab-pane>
          <el-tab-pane :label="`删除 (${pendingPreview.diff.removed.length})`" name="removed">
            <div class="preview-bulk">
              <span class="preview-bulk__count">已勾选 {{ selectedCount('removed') }} / {{ visibleSkus('removed').length }}</span>
              <el-button size="small" :disabled="!visibleSkus('removed').length" @click="setTabSelection('removed', true)">全选保留</el-button>
              <el-button size="small" :disabled="!selectedCount('removed')" @click="setTabSelection('removed', false)">取消全选</el-button>
            </div>
            <el-table :data="filteredRemoved" max-height="380">
              <el-table-column prop="sku" label="SKU" min-width="150" />
              <el-table-column label="当前值" min-width="120"><template #default="scope">{{ formatPreview(scope.row.old) }}</template></el-table-column>
              <el-table-column label="保留" width="110" fixed="right">
                <template #default="scope">
                  <el-checkbox :model-value="skipSkus.has(scope.row.sku)" @change="toggleSkip(scope.row.sku)">保留</el-checkbox>
                </template>
              </el-table-column>
            </el-table>
          </el-tab-pane>
        </el-tabs>
        <div class="inventory-preview-summary">
          变更 {{ pendingPreview.diff.changed.length }} 项（保留旧值 {{ keepSkus.size }} 项）、新增 {{ pendingPreview.diff.added.length }} 项（跳过 {{ skippedAdds }} 项）、删除 {{ pendingPreview.diff.removed.length }} 项（保留 {{ keptRemovals }} 项）、无变化 {{ pendingPreview.diff.unchanged.length }} 项
        </div>
      </div>
      <template #footer>
        <el-button :loading="applying" @click="discardPreview">取消上传</el-button>
        <el-button type="primary" :loading="applying" @click="applyPreview">确认应用</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
/* 预览弹窗：每条 tab 的批量勾选工具条 */
.preview-bulk {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}
.preview-bulk__count {
  margin-right: auto;
  font-size: 12px;
  color: var(--text-muted);
}
.preview-protected {
  margin-top: 8px;
}

.admin-inventory-page--fixed {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.admin-inventory-data-panel {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  padding: 10px 14px 6px;
}

.admin-inventory-data-panel .section-heading {
  align-items: center;
  padding-bottom: 6px;
  margin-bottom: 0;
}

/* 操作按钮区：flex + wrap，后续新增按钮直接追加即可自动换行 */
.inventory-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  justify-content: flex-end;
}

.inventory-actions .el-upload {
  display: inline-flex;
}

/* 「更多操作」下拉：与相邻按钮保持同一行高，菜单项左对齐 */
.inventory-actions .el-dropdown {
  display: inline-flex;
}

.inventory-actions :deep(.el-dropdown-menu__item) {
  min-width: 148px;
}

/* 高级筛选：标签在上、控件在下，按钮独立成组靠右，避免挤压错位 */
.inventory-advanced-panel {
  flex: 0 0 auto;
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 10px 16px;
  flex-wrap: wrap;
  margin-bottom: 8px;
  padding: 10px 12px;
  background: var(--el-fill-color-light);
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
}

.advanced-fields {
  display: flex;
  align-items: flex-end;
  gap: 20px;
  flex-wrap: wrap;
}

.advanced-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.advanced-field > span {
  font-size: 12px;
  line-height: 1;
  color: var(--el-text-color-regular);
}

.advanced-field :deep(.el-select) {
  width: 190px;
}

.advanced-range {
  display: flex;
  align-items: center;
  gap: 8px;
}

.advanced-range :deep(.el-input-number) {
  width: 116px;
}

.advanced-range em {
  font-style: normal;
  color: var(--el-text-color-placeholder);
}

.advanced-actions {
  display: flex;
  gap: 8px;
  margin-left: auto;
}

.inventory-search-row {
  flex: 0 0 auto;
  margin-bottom: 12px;
}

.inventory-table-scroll {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}

.inventory-table-scroll :deep(.el-table) {
  font-size: 13px;
  height: 100%;
}

.inventory-pagination {
  flex: 0 0 auto;
  display: flex;
  justify-content: flex-end;
  padding-top: 2px;
}

.inventory-pagination-bar {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 12px;
  padding-top: 4px;
}

.inventory-total {
  color: #667085;
  font-size: 13px;
  white-space: nowrap;
}
</style>

.field-hint {
  margin-top: 4px;
  font-size: 12px;
  line-height: 1.4;
  color: var(--el-text-color-secondary);
}
