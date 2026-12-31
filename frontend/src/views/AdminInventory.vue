<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Delete, Edit, Plus, Refresh, Search, Upload } from '@element-plus/icons-vue'
import { canAdminModule } from '../permissions'
import type { UploadFile } from 'element-plus'
import { applyPendingInventory, createInventoryItem, deleteInventoryItem, discardPendingInventory, getAdminInventory, getAdminInventoryItems, getFeishuTables, getPendingInventory, previewInventory, rebuildInventory, updateInventoryItem } from '../api'
import type { InventoryItemFilters } from '../api'
import { confirmAction, notifyError, notifySuccess } from '../feedback'
import type { FeishuTableSource, InventoryDiffItem, InventoryPreview, InventoryStatus, SkuResult } from '../types'
import AdminHalfHeadcost from './AdminHalfHeadcost.vue'
import AdminWeightHeadcost from './AdminWeightHeadcost.vue'
import CopyableText from '../components/CopyableText.vue'
import FeishuTableWorkspace from '../components/FeishuTableWorkspace.vue'
import InventoryFilterBar from '../components/InventoryFilterBar.vue'
import InventoryStartupSkeleton from '../components/InventoryStartupSkeleton.vue'
import TablePaginationBar from '../components/ui/TablePaginationBar.vue'
type InventoryTab = 'inventory' | 'half-headcost' | 'weight-headcost'

const activeTab = ref<InventoryTab>('inventory')
const status = ref<InventoryStatus | null>(null)
/** 头程名单是独立后台权限：没授权时不显示标签页，也不发起请求 */
const canHeadcost = computed(() => status.value?.headcost_enabled === true)
const canHalf = computed(() => canHeadcost.value && canAdminModule('half_headcost'))
const canWeight = computed(() => canHeadcost.value && canAdminModule('weight_headcost'))
const showTabHeader = computed(() => 1 + (canHalf.value ? 1 : 0) + (canWeight.value ? 1 : 0) > 1)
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
const pageSize = ref(10)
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
const feishuTables = ref<FeishuTableSource[]>([])
const selectedTableId = ref<number | null>(null)
const statusLoaded = ref(false)
const startupData = ref<{ items: SkuResult[]; total: number } | null>(null)
const workspaceRef = ref<InstanceType<typeof FeishuTableWorkspace> | null>(null)
const selectedTable = computed(() => feishuTables.value.find((table) => table.id === selectedTableId.value) ?? null)
const isPrimaryTable = computed(() => !selectedTable.value || selectedTable.value.is_primary)

// query 为唯一搜索框：同时匹配 SKU 与类型
const filters = ref<InventoryItemFilters>({ query: '' })


async function refreshFeishuWorkspace() {
  loading.value = true
  try {
    await Promise.all([refreshStatus(), loadFeishuTables()])
    await workspaceRef.value?.reload()
  } catch (error) {
    notifyError(error)
  } finally {
    loading.value = false
  }
}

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
  if (activeTab.value === 'inventory' && isFeishuSource.value) {
    void refreshFeishuWorkspace()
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
}

function applyFeishuTables(tables: FeishuTableSource[]) {
  feishuTables.value = tables
  const current = tables.find((table) => table.id === selectedTableId.value)
  const primary = tables.find((table) => table.is_primary) || tables[0] || null
  selectedTableId.value = current?.id ?? primary?.id ?? null
}

async function loadFeishuTables() {
  if (!isFeishuSource.value || !inventoryEnabled.value) {
    feishuTables.value = []
    selectedTableId.value = null
    return
  }
  try {
    const tables = await getFeishuTables()
    applyFeishuTables(tables)
  } catch (error) {
    notifyError(error)
  }
}

async function loadItems() {
  if (!inventoryEnabled.value || !status.value?.exists) return
  itemsLoading.value = true
  try {
    const data = await getAdminInventoryItems(filters.value, page.value, pageSize.value)
    items.value = data.items
    total.value = data.total
  } catch (error) {
    notifyError(error)
  } finally {
    itemsLoading.value = false
  }
}

async function load() {
  try {
    await refreshStatus()
    statusLoaded.value = true
    await loadFeishuTables()
    if (isFeishuSource.value) {
      items.value = []
      total.value = 0
      return
    }
    if (inventoryEnabled.value && status.value?.exists) {
      await loadItems()
    } else {
      items.value = []
      total.value = 0
    }
  } catch (error) {
    statusLoaded.value = true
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
      await workspaceRef.value?.reload()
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

async function initialize() {
  const tablesPromise = getFeishuTables()
    .then((tables) => ({ tables, error: null as unknown }))
    .catch((error: unknown) => ({ tables: null, error }))
  const itemsPromise = getAdminInventoryItems(filters.value, page.value, pageSize.value)
    .then((data) => ({ data, error: null as unknown }))
    .catch((error: unknown) => ({ data: null, error }))

  const statusPromise = refreshStatus().catch(notifyError)
  const [itemsResult] = await Promise.all([itemsPromise, statusPromise])
  statusLoaded.value = true

  if (!status.value) {
    void tablesPromise
    return
  }

  const prefetched = itemsResult && itemsResult.data ? itemsResult.data : null
  if (!isFeishuSource.value) {
    void tablesPromise
    if (inventoryEnabled.value && status.value.exists) {
      if (prefetched) {
        items.value = prefetched.items
        total.value = prefetched.total
      } else {
        await loadItems()
      }
    } else {
      items.value = []
      total.value = 0
    }
    return
  }

  if (prefetched) {
    startupData.value = { items: prefetched.items, total: prefetched.total }
  }
  void tablesPromise.then((tableResult) => {
    if (tableResult.error) notifyError(tableResult.error)
    else if (tableResult.tables) applyFeishuTables(tableResult.tables)
  })
}

onMounted(() => {
  void initialize()
  void checkPendingUpload()
})
</script>

<template>
  <div class="admin-page admin-inventory-page admin-inventory-page--fixed">
    <el-alert
      v-if="statusLoaded && activeTab === 'inventory' && !inventoryEnabled"
      class="inventory-scope-alert"
      type="info"
      :closable="false"
      show-icon
      title="该公司尚未启用库存逻辑"
      description="该公司尚未接入库存逻辑；启用前需先确定库存数据来源与解析规则。"
    />
    <el-alert
      v-else-if="statusLoaded && activeTab === 'inventory' && isPrimaryTable && isFeishuSource && !status?.exists"
      class="inventory-scope-alert"
      :type="status?.configured ? 'info' : 'error'"
      :closable="false"
      show-icon
      :title="status?.configured ? '飞书库存尚未同步' : '飞书库存尚未配置'"
      :description="status?.configured ? '正在读取飞书数据；如未显示，请点击“同步飞书”。' : (status?.message || '请配置飞书 Wiki 链接和用户访问凭证。')"
    />

    <el-tabs
      v-model="activeTab"
      class="inventory-tabs inventory-tabs--fixed admin-inventory-tabs"
      :class="{ 'inventory-tabs--single': !showTabHeader }"
    >
      <el-tab-pane name="inventory">
        <template #label>
          <span>库存数据</span>
        </template>
        <InventoryStartupSkeleton v-if="!statusLoaded" />
        <div v-else-if="!status" class="inventory-missing">
          <el-alert type="error" :closable="false" show-icon title="库存状态加载失败" description="请稍后重试。" />
        </div>
        <FeishuTableWorkspace
          v-else-if="isFeishuSource && inventoryEnabled"
          ref="workspaceRef"
          v-model:selected-table-id="selectedTableId"
          :tables="feishuTables"
          :primary-status="status"
          :initial-primary-data="startupData"
          mode="admin"
        >
          <template #actions>
            <el-button :icon="Refresh" :loading="loading" @click="refreshActiveTab">刷新</el-button>
            <el-button v-if="isPrimaryTable" type="primary" :icon="Refresh" @click="rebuild">同步飞书</el-button>
          </template>
        </FeishuTableWorkspace>
        <template v-else>
          <InventoryFilterBar
            v-if="!isFeishuSource && inventoryEnabled"
            v-model="filters"
            :is-feishu-source="false"
            :items-loading="itemsLoading"
            :show-refresh="false"
            @search="searchItems"
          >
            <template #actions>
              <el-button :icon="Refresh" :loading="loading" @click="refreshActiveTab">刷新</el-button>
              <el-upload :show-file-list="false" :auto-upload="false" accept=".xlsx,.xlsm" @change="handleInventoryFile">
                <el-button type="primary" :icon="Upload" :loading="previewLoading">更新库存表</el-button>
              </el-upload>
              <el-button type="success" :icon="Plus" @click="openCreateDialog">添加库存</el-button>
              <el-button :icon="Refresh" @click="rebuild">重建缓存</el-button>
            </template>
          </InventoryFilterBar>

          <section v-if="!isFeishuSource && inventoryEnabled" class="section-band admin-inventory-data-panel">
            <div class="inventory-table-scroll">
              <el-table v-loading="itemsLoading" :data="items" height="100%" scrollbar-always-on stripe>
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
                <el-table-column label="操作" width="150" fixed="right">
                  <template #default="scope">
                    <el-button link type="primary" :icon="Edit" @click="openEditDialog(scope.row)">编辑</el-button>
                    <el-button link type="danger" :icon="Delete" :loading="deleting === scope.row.sku" @click="remove(scope.row)">删除</el-button>
                  </template>
                </el-table-column>
              </el-table>
            </div>
            <TablePaginationBar
              v-model:page="page"
              v-model:page-size="pageSize"
              :total="total"
              @size-change="handlePageSizeChange"
              @current-change="loadItems"
            >
              <el-tag v-if="status && !status.cache_valid" type="warning" size="small" effect="plain">
                缓存待重建
              </el-tag>
            </TablePaginationBar>
          </section>
        </template>
      </el-tab-pane>
      <el-tab-pane v-if="canHalf" name="half-headcost" label="头程减半名单">
        <AdminHalfHeadcost ref="halfHeadcostRef" />
      </el-tab-pane>
      <el-tab-pane v-if="canWeight" name="weight-headcost" label="克重计算头程">
        <AdminWeightHeadcost ref="weightHeadcostRef" />
      </el-tab-pane>
    </el-tabs>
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
            <el-table :data="filteredChanged" max-height="380" scrollbar-always-on>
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
            <el-table :data="filteredAdded" max-height="380" scrollbar-always-on>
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
            <el-table :data="filteredRemoved" max-height="380" scrollbar-always-on>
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

</style>

.field-hint {
  margin-top: 4px;
  font-size: 12px;
  line-height: 1.4;
  color: var(--el-text-color-secondary);
}
