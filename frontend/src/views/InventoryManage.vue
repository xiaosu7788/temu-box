<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getFeishuTables, getInventory, getInventoryItems, getMe } from '../api'
import type { InventoryItemFilters } from '../api'
import { notifyError } from '../feedback'
import type { FeishuTableSource, InventoryStatus, SkuResult } from '../types'
import { hasModule } from '../permissions'
import HalfHeadcost from './HalfHeadcost.vue'
import WeightHeadcost from './WeightHeadcost.vue'
import CopyableText from '../components/CopyableText.vue'
import FeishuTableWorkspace from '../components/FeishuTableWorkspace.vue'
import InventoryFilterBar from '../components/InventoryFilterBar.vue'
import InventoryStartupSkeleton from '../components/InventoryStartupSkeleton.vue'
import TablePaginationBar from '../components/ui/TablePaginationBar.vue'

const route = useRoute()
const router = useRouter()

type InventoryTab = 'inventory' | 'half-headcost' | 'weight-headcost'

const status = ref<InventoryStatus | null>(null)
/** 头程名单拆成了独立权限：没授权时既不显示标签页，也不发起请求 */
const canHeadcost = computed(() => status.value?.headcost_enabled === true)
const canHalf = computed(() => canHeadcost.value && hasModule('inventory_half'))
const canWeight = computed(() => canHeadcost.value && hasModule('inventory_weight'))

function allowedTabs(): InventoryTab[] {
  const tabs: InventoryTab[] = ['inventory']
  if (canHalf.value) tabs.push('half-headcost')
  if (canWeight.value) tabs.push('weight-headcost')
  return tabs
}

function normalizeTab(value: unknown): InventoryTab {
  const tabs = allowedTabs()
  if (value === 'weight-headcost' && tabs.includes('weight-headcost')) return value
  if (value === 'half-headcost' && tabs.includes('half-headcost')) return value
  return 'inventory'
}

const activeTab = ref<InventoryTab>(normalizeTab(route.query.tab))
const items = ref<SkuResult[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(10)
const loading = ref(false)
const itemsLoading = ref(false)
const isAdmin = ref(false)

const inventoryEnabled = computed(() => status.value?.inventory_enabled !== false)
const isFeishuSource = computed(() => status.value?.source_type === 'feishu')
const feishuTables = ref<FeishuTableSource[]>([])
const selectedTableId = ref<number | null>(null)
const tablesLoaded = ref(false)
const statusLoaded = ref(false)
const statusError = ref('')
const startupData = ref<{ items: SkuResult[]; total: number } | null>(null)
const selectedTable = computed(() => feishuTables.value.find((table) => table.id === selectedTableId.value) ?? null)
const isPrimaryTable = computed(() => !selectedTable.value || selectedTable.value.is_primary)
const showTabHeader = computed(() => allowedTabs().length > 1)
const hasRequestedTable = computed(() => Number(route.query.table || 0) > 0)
const showStartupSkeleton = computed(
  () => !statusLoaded.value || (isFeishuSource.value && hasRequestedTable.value && !tablesLoaded.value),
)

// query 为唯一搜索框：同时匹配 SKU 与类型
const filters = ref<InventoryItemFilters>({ query: '' })

async function refresh() {
  try {
    status.value = await getInventory()
    statusError.value = ''
  } catch (error) {
    statusError.value = error instanceof Error ? error.message : '库存状态加载失败'
    notifyError(error)
  }
}

async function refreshAll() {
  loading.value = true
  try {
    await refresh()
    statusLoaded.value = true
    await loadTables()
    if (isFeishuSource.value) return
    if (inventoryEnabled.value && status.value?.exists) {
      await loadItems()
    }
  } finally {
    loading.value = false
  }
}

function applyFeishuTables(tables: FeishuTableSource[]) {
  feishuTables.value = tables
  const requested = Number(route.query.table || 0)
  const requestedTable = requested ? tables.find((table) => table.id === requested) : null
  const current = tables.find((table) => table.id === selectedTableId.value)
  const primary = tables.find((table) => table.is_primary) || tables[0] || null
  selectedTableId.value = requestedTable?.id ?? current?.id ?? primary?.id ?? null
}

async function loadTables() {
  if (!isFeishuSource.value || !inventoryEnabled.value) {
    feishuTables.value = []
    selectedTableId.value = null
    tablesLoaded.value = true
    return
  }
  try {
    const tables = await getFeishuTables()
    applyFeishuTables(tables)
  } catch (error) {
    notifyError(error)
  } finally {
    tablesLoaded.value = true
  }
}

async function loadItems() {
  itemsLoading.value = true
  try {
    const data = await getInventoryItems(filters.value, page.value, pageSize.value)
    items.value = data.items
    total.value = data.total
    if (isFeishuSource.value && status.value && !status.value.exists) await refresh()
  } catch (error) {
    notifyError(error)
  } finally {
    itemsLoading.value = false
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

function changeTab(value: string | number | boolean) {
  const tab = normalizeTab(value)
  activeTab.value = tab
  syncRouteQuery()
}

function syncRouteQuery() {
  const query: Record<string, string> = {}
  if (activeTab.value !== 'inventory') query.tab = activeTab.value
  if (activeTab.value === 'inventory' && selectedTable.value && !selectedTable.value.is_primary) {
    query.table = String(selectedTable.value.id)
  }
  router.replace({ query })
}

function handleTableChange() {
  syncRouteQuery()
}

watch(() => route.query.tab, (value) => {
  activeTab.value = normalizeTab(value)
})

watch(() => route.query.table, (value) => {
  const requested = Number(value || 0)
  if (requested && feishuTables.value.some((table) => table.id === requested)) {
    selectedTableId.value = requested
    return
  }
  if (!requested) {
    const primary = feishuTables.value.find((table) => table.is_primary) || feishuTables.value[0]
    if (primary && selectedTableId.value !== primary.id) {
      selectedTableId.value = primary.id
    }
  }
})

onMounted(async () => {
  void getMe()
    .then((user) => {
      isAdmin.value = user.role === 'admin'
    })
    .catch(notifyError)

  const requestedTableId = Number(route.query.table || 0)
  const tablesPromise = getFeishuTables()
    .then((tables) => ({ tables, error: null as unknown }))
    .catch((error: unknown) => ({ tables: null, error }))
  const itemsPromise = requestedTableId
    ? Promise.resolve(null)
    : getInventoryItems(filters.value, page.value, pageSize.value)
      .then((data) => ({ data, error: null as unknown }))
      .catch((error: unknown) => ({ data: null, error }))

  const [, itemsResult] = await Promise.all([refresh(), itemsPromise])
  statusLoaded.value = true
  activeTab.value = normalizeTab(route.query.tab)

  if (!status.value) {
    void tablesPromise
    tablesLoaded.value = true
    return
  }
  if (!isFeishuSource.value) {
    void tablesPromise
    tablesLoaded.value = true
    if (inventoryEnabled.value && status.value.exists) {
      const prefetched = itemsResult && 'data' in itemsResult ? itemsResult.data : null
      if (prefetched) {
        items.value = prefetched.items
        total.value = prefetched.total
      } else {
        await loadItems()
      }
    }
    return
  }

  if (requestedTableId) {
    const tableResult = await tablesPromise
    if (tableResult.error) notifyError(tableResult.error)
    else if (tableResult.tables) applyFeishuTables(tableResult.tables)
    tablesLoaded.value = true
    return
  }

  const prefetched = itemsResult && 'data' in itemsResult ? itemsResult.data : null
  if (prefetched && typeof prefetched === 'object' && 'items' in prefetched) {
    startupData.value = { items: prefetched.items, total: prefetched.total }
  }
  void tablesPromise.then((tableResult) => {
    if (tableResult.error) notifyError(tableResult.error)
    else if (tableResult.tables) applyFeishuTables(tableResult.tables)
    tablesLoaded.value = true
  })
})
</script>

<template>
  <section class="inventory-module inventory-module--fixed">
    <el-tabs
      v-model="activeTab"
      class="inventory-tabs inventory-tabs--fixed"
      :class="{ 'inventory-tabs--single': !showTabHeader }"
      @tab-change="changeTab"
    >
      <el-tab-pane name="inventory">
        <template #label>
          <span>库存数据</span>
        </template>
        <div v-if="status && !inventoryEnabled" class="inventory-missing">
          <el-alert type="info" :closable="false" show-icon title="公司库存逻辑尚未启用" description="该公司尚未接入库存处理流程，库存页面暂不可用。" />
        </div>
        <div v-else-if="status && isPrimaryTable && !status.exists" class="inventory-missing">
          <el-alert
            :type="isFeishuSource ? (status.configured ? 'info' : 'error') : 'warning'"
            :closable="false"
            show-icon
            :title="isFeishuSource ? (status.configured ? '飞书库存尚未同步' : '飞书库存尚未配置') : '库存表尚未上传'"
            :description="isFeishuSource ? (status.configured ? '正在读取飞书数据；如未显示，请刷新页面或联系管理员同步。' : (status.message || '请联系管理员配置飞书 Wiki 链接和用户访问凭证。')) : '请联系管理员在后台上传库存统计表后再查看。'"
          />
        </div>
        <InventoryStartupSkeleton v-if="showStartupSkeleton" />
        <div v-else-if="!status" class="inventory-missing">
          <el-alert type="error" :closable="false" show-icon title="库存状态加载失败" :description="statusError || '请稍后重试。'" />
        </div>
        <FeishuTableWorkspace
          v-else-if="isFeishuSource"
          v-model:selected-table-id="selectedTableId"
          :tables="feishuTables"
          :primary-status="status"
          :initial-primary-data="startupData"
          mode="user"
          @table-change="handleTableChange"
        />
        <template v-else>
          <InventoryFilterBar
            v-model="filters"
            :is-feishu-source="false"
            :loading="loading"
            :items-loading="itemsLoading"
            @search="searchItems"
            @refresh="refreshAll"
          />

          <section class="section-band inventory-data-panel">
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
              </el-table>
            </div>
            <TablePaginationBar
              v-model:page="page"
              v-model:page-size="pageSize"
              :total="total"
              @size-change="handlePageSizeChange"
              @current-change="loadItems"
            />
          </section>
        </template>
      </el-tab-pane>
      <el-tab-pane v-if="canHalf" name="half-headcost" label="头程减半名单">
        <div v-if="!isAdmin" class="permission-hint">
          <el-alert type="info" :closable="false" title="头程减半名单为只读展示，如需导入、添加或修改请联系管理员" />
        </div>
        <HalfHeadcost />
      </el-tab-pane>
      <el-tab-pane v-if="canWeight" name="weight-headcost" label="克重计算头程">
        <div v-if="!isAdmin" class="permission-hint">
          <el-alert type="info" :closable="false" title="克重计算头程为只读展示，如需导入、添加或修改请联系管理员" />
        </div>
        <WeightHeadcost />
      </el-tab-pane>
    </el-tabs>
  </section>
</template>

<style scoped>
.inventory-module {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}

.inventory-tabs :deep(.el-tabs__header) {
  /* 原来是 0 + 底边框，导致切换器紧贴下方内容；分段控件也不需要底边框 */
  margin-bottom: 8px;
  border-bottom: 0;
}

.inventory-tabs :deep(.el-tabs__nav-wrap) {
  overflow: visible;
}

/* 工具条（.inventory-toolbar）样式在全局 styles.css，后台库存页共用 */
.inventory-missing {
  flex: 0 0 auto;
}

.inventory-data-panel {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  padding: 10px 14px 6px;
}

.inventory-data-panel .section-heading {
  align-items: center;
  padding-bottom: 6px;
  margin-bottom: 0;
}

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

.inventory-search-row {
  flex: 0 0 auto;
  margin-bottom: 12px;
}

.inventory-search-row .el-input {
  width: min(420px, 100%);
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
