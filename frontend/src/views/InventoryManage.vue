<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Filter, Refresh, Search } from '@element-plus/icons-vue'
import { getInventory, getInventoryItems, getMe } from '../api'
import type { InventoryItemFilters } from '../api'
import { notifyError } from '../feedback'
import type { InventoryStatus, SkuResult } from '../types'
import { hasModule } from '../permissions'
import HalfHeadcost from './HalfHeadcost.vue'
import WeightHeadcost from './WeightHeadcost.vue'
import CopyableText from '../components/CopyableText.vue'
import FeishuInventoryTable from '../components/FeishuInventoryTable.vue'
import FeishuInventoryDetailDrawer from '../components/FeishuInventoryDetailDrawer.vue'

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
const pageSize = ref(30)
const loading = ref(false)
const itemsLoading = ref(false)
const isAdmin = ref(false)

const inventoryEnabled = computed(() => status.value?.inventory_enabled !== false)
const isFeishuSource = computed(() => status.value?.source_type === 'feishu')
const feishuColumns = computed(() => status.value?.columns ?? [])
const feishuColumnWidths = computed(() => status.value?.column_widths ?? {})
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

async function refresh() {
  try {
    status.value = await getInventory()
  } catch (error) {
    notifyError(error)
  }
}

async function loadItems() {
  itemsLoading.value = true
  try {
    const data = await getInventoryItems(filters.value, page.value, pageSize.value)
    items.value = data.items
    total.value = data.total
    const sheets = data.items.map((i) => i.source_sheet).filter((s): s is string => Boolean(s))
    knownSheets.value = [...new Set([...knownSheets.value, ...sheets])].sort()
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

function clearSearch() {
  filters.value = { query: '' }
  advancedForm.value = { sourceSheet: '', priceMin: null, priceMax: null, rowMin: null, rowMax: null }
  searchItems()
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

function changeTab(value: string | number | boolean) {
  const tab = normalizeTab(value)
  activeTab.value = tab
  router.replace({ query: tab === 'inventory' ? {} : { tab } })
}

function openDetail(item: SkuResult) {
  detailItem.value = item
  detailVisible.value = true
}

watch(() => route.query.tab, (value) => {
  activeTab.value = normalizeTab(value)
})

onMounted(async () => {
  try {
    const user = await getMe()
    isAdmin.value = user.role === 'admin'
  } catch (error) {
    notifyError(error)
  }
  await refresh()
  activeTab.value = normalizeTab(route.query.tab)
  if (inventoryEnabled.value && (status.value?.exists || (isFeishuSource.value && status.value?.configured))) await loadItems()
})
</script>

<template>
  <section class="inventory-module inventory-module--fixed">
    <el-tabs v-model="activeTab" class="inventory-tabs inventory-tabs--fixed" @tab-change="changeTab">
      <el-tab-pane name="inventory" :label="inventoryTabLabel">
        <!-- 页面级库存操作 -->
        <div v-if="status && !inventoryEnabled" class="inventory-missing">
          <el-alert type="info" :closable="false" show-icon title="公司库存逻辑尚未启用" description="该公司尚未接入库存处理流程，库存页面暂不可用。" />
        </div>
        <div v-else-if="status && !status.exists" class="inventory-missing">
          <el-alert
            :type="isFeishuSource ? (status.configured ? 'info' : 'error') : 'warning'"
            :closable="false"
            show-icon
            :title="isFeishuSource ? (status.configured ? '飞书库存尚未同步' : '飞书库存尚未配置') : '库存表尚未上传'"
            :description="isFeishuSource ? (status.configured ? '正在读取飞书数据；如未显示，请刷新页面或联系管理员同步。' : (status.message || '请联系管理员配置飞书 Wiki 链接和用户访问凭证。')) : '请联系管理员在后台上传库存统计表后再查看。'"
          />
        </div>

        <div class="inventory-toolbar">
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
            <el-button :icon="Refresh" :loading="loading" @click="refresh">刷新</el-button>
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

        <section class="section-band inventory-data-panel">
          <div class="inventory-table-scroll">
            <FeishuInventoryTable
              v-if="isFeishuSource"
              :items="items"
              :columns="feishuColumns"
              :loading="itemsLoading"
              :column-widths="feishuColumnWidths"
              @detail="openDetail"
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
            </el-table>
          </div>
          <div class="inventory-pagination-bar">
            <span class="inventory-total">共 {{ total }} 条</span>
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
    <FeishuInventoryDetailDrawer
      v-model="detailVisible"
      :item="detailItem"
      :columns="feishuColumns"
    />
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
