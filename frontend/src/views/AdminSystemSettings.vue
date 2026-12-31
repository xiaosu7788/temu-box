<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Brush, Delete, Plus, Refresh, Setting } from '@element-plus/icons-vue'
import { createAdminFeishuTable, deleteAdminFeishuTable, getAdminFeishuSettings, getAdminFeishuTables, getAdminSystemSettings, runAdminCleanup, runAdminPurge, saveAdminFeishuSettings, saveAdminSystemSettings, startAdminFeishuTableSync, updateAdminFeishuTable } from '../api'
import { confirmAction, notifyError, notifySuccess } from '../feedback'
import type { CleanupResult, FeishuSettingsInfo, FeishuSettingsPayload, FeishuTableSource, SystemSettings, SystemSettingsInfo, TaskPoolStats } from '../types'
import AdminPageHeader from '../components/AdminPageHeader.vue'

const router = useRouter()
const loading = ref(false)
const saving = ref(false)
const cleaning = ref(false)
const purging = ref(false)
const pools = ref<{ orders: TaskPoolStats; activities: TaskPoolStats } | null>(null)
const cleanupInfo = ref<{ interval_seconds: number; last_run_at: string | null; last_result: CleanupResult | null } | null>(null)
const feishuInfo = ref<FeishuSettingsInfo | null>(null)
const feishuSyncInfo = ref<SystemSettingsInfo['feishu_sync'] | null>(null)
const feishuTables = ref<FeishuTableSource[]>([])
const tablesLoading = ref(false)
const tableDialogVisible = ref(false)
const tableEditing = ref<FeishuTableSource | null>(null)
const tableSaving = ref(false)
const pollingTableIds = new Set<number>()
const tableScopeUpdating = reactive(new Set<number>())
let disposed = false
const tableForm = reactive({
  name: '',
  wiki_url: '',
  enabled: true,
  use_view: true,
})

const form = reactive<SystemSettings>({
  task_workers: 2,
  task_queue_limit: 50,
  activity_workers: 2,
  activity_queue_limit: 50,
  cleanup_enabled: true,
  cleanup_retention_days: 30,
  audit_retention_days: 180,
  kefu_writes_enabled: true,
  kefu_auto_retry_enabled: true,
  store_login_log_retention_days: 90,
  kefu_action_retention_days: 180,
  show_company_badge: true,
  pdf_upload_limit_mb: 50,
  pdf_output_limit_mb: 100,
  pdf_max_pages: 100,
  pdf_max_images: 30,
  pdf_max_image_pixels_millions: 40,
  pdf_max_total_image_pixels_millions: 80,
  pdf_max_docx_uncompressed_mb: 300,
  pdf_word_timeout_seconds: 120,
  pdf_image_dpi: 150,
  pdf_conversion_workers: 2,
  feishu_sync_enabled: true,
  feishu_sync_interval_hours: 24,
})

const feishuForm = reactive<FeishuSettingsPayload>({
  app_id: '',
  app_secret: '',
  user_access_token: '',
  refresh_token: '',
})

/** 设置分组：通用（任务/清理）、店铺（写操作/日志审计）与飞书凭证 */
const activeTab = ref<'general' | 'store' | 'feishu'>('general')

const baseline = ref('')
const feishuBaseline = ref('')
const systemDirty = computed(() => !!baseline.value && JSON.stringify(form) !== baseline.value)
const feishuDirty = computed(() => !!feishuBaseline.value && JSON.stringify(feishuForm) !== feishuBaseline.value)
const dirty = computed(() => activeTab.value === 'feishu' ? (feishuDirty.value || systemDirty.value) : systemDirty.value)

async function reload() {
  if (dirty.value && !await confirmAction('当前设置有未保存的修改，刷新后会丢失。确定刷新吗？', '未保存的修改')) return
  await load()
}

async function load() {
  loading.value = true
  try {
    const info = await getAdminSystemSettings()
    Object.assign(form, info.settings)
    baseline.value = JSON.stringify(form)
    pools.value = info.pools
    cleanupInfo.value = info.cleanup
    feishuSyncInfo.value = info.feishu_sync ?? null
    const feishu = await getAdminFeishuSettings()
    feishuInfo.value = feishu
    feishuForm.app_id = feishu.app_id || ''
    feishuForm.app_secret = ''
    feishuForm.user_access_token = ''
    feishuForm.refresh_token = ''
    feishuBaseline.value = JSON.stringify(feishuForm)
    await loadFeishuTables()
  } catch (error) {
    notifyError(error)
  } finally {
    loading.value = false
  }
}

async function loadFeishuTables() {
  tablesLoading.value = true
  try {
    const tables = await getAdminFeishuTables()
    if (disposed) return
    feishuTables.value = tables
    for (const table of tables) {
      if (table.syncing) void pollTableSync(table.id, table.last_synced_at || '')
    }
  } catch (error) {
    notifyError(error)
  } finally {
    tablesLoading.value = false
  }
}

async function pollTableSync(tableId: number, previousSyncedAt: string) {
  if (pollingTableIds.has(tableId) || disposed) return
  pollingTableIds.add(tableId)
  let delay = 500
  try {
    while (!disposed) {
      await new Promise((resolve) => window.setTimeout(resolve, delay))
      if (disposed) return
      const tables = await getAdminFeishuTables()
      if (disposed) return
      feishuTables.value = tables
      const current = tables.find((table) => table.id === tableId)
      if (!current) return
      if (current.syncing) {
        delay = Math.min(2000, Math.round(delay * 1.6))
        continue
      }
      if (current.last_synced_at && current.last_synced_at !== previousSyncedAt) {
        notifySuccess(`已同步「${current.name}」`)
      } else if (current.last_error) {
        notifyError(new Error(current.last_error))
      } else {
        notifyError('同步未完成，请重试')
      }
      return
    }
  } catch (error) {
    notifyError(error)
  } finally {
    pollingTableIds.delete(tableId)
  }
}

function openCreateTable() {
  tableEditing.value = null
  tableForm.name = ''
  tableForm.wiki_url = ''
  tableForm.enabled = true
  tableForm.use_view = true
  tableDialogVisible.value = true
}

function openEditTable(table: FeishuTableSource) {
  tableEditing.value = table
  tableForm.name = table.name
  tableForm.wiki_url = table.wiki_url
  tableForm.enabled = table.enabled
  tableForm.use_view = table.use_view
  tableDialogVisible.value = true
}

async function saveTable() {
  const name = tableForm.name.trim()
  const wikiUrl = tableForm.wiki_url.trim()
  if (!name || !wikiUrl) {
    notifyError('请填写数据表名称和 Wiki 链接')
    return
  }
  let syncTarget: FeishuTableSource | null = null
  tableSaving.value = true
  try {
    const editing = tableEditing.value
    const urlChanged = Boolean(editing && editing.wiki_url.trim() !== wikiUrl)
    const scopeChanged = Boolean(editing && editing.use_view !== tableForm.use_view)
    const saved = editing
      ? await updateAdminFeishuTable(editing.id, {
          name,
          wiki_url: wikiUrl,
          enabled: editing.is_primary ? undefined : tableForm.enabled,
          use_view: tableForm.use_view,
        })
      : await createAdminFeishuTable({
          name,
          wiki_url: wikiUrl,
          enabled: tableForm.enabled,
          use_view: tableForm.use_view,
        })
    tableDialogVisible.value = false
    await loadFeishuTables()
    notifySuccess('数据表已保存')
    if (saved.enabled && (!editing || urlChanged || scopeChanged)) syncTarget = saved
  } catch (error) {
    notifyError(error)
  } finally {
    tableSaving.value = false
  }
  if (!syncTarget) return
  const target = feishuTables.value.find((table) => table.id === syncTarget.id) || syncTarget
  void syncTable(target)
}

async function toggleTableEnabled(table: FeishuTableSource, value: string | number | boolean) {
  try {
    await updateAdminFeishuTable(table.id, {
      name: table.name,
      wiki_url: table.wiki_url,
      enabled: Boolean(value),
      use_view: table.use_view,
    })
    await loadFeishuTables()
  } catch (error) {
    notifyError(error)
  }
}

async function toggleTableView(table: FeishuTableSource, value: string | number | boolean) {
  if (tableScopeUpdating.has(table.id)) return
  tableScopeUpdating.add(table.id)
  try {
    const saved = await updateAdminFeishuTable(table.id, {
      name: table.name,
      wiki_url: table.wiki_url,
      enabled: table.is_primary ? undefined : table.enabled,
      use_view: Boolean(value),
    })
    const index = feishuTables.value.findIndex((item) => item.id === table.id)
    if (index >= 0) feishuTables.value[index] = saved
    if (saved.enabled) await syncTable(saved)
  } catch (error) {
    notifyError(error)
  } finally {
    tableScopeUpdating.delete(table.id)
  }
}

async function syncTable(table: FeishuTableSource) {
  if (table.syncing) return
  const previousSyncedAt = table.last_synced_at || ''
  try {
    const result = await startAdminFeishuTableSync(table.id)
    const index = feishuTables.value.findIndex((item) => item.id === table.id)
    if (index >= 0) feishuTables.value[index] = result.table
    if (result.table.syncing) {
      void pollTableSync(table.id, previousSyncedAt)
    } else if (result.table.last_synced_at && result.table.last_synced_at !== previousSyncedAt) {
      notifySuccess(`已同步「${result.table.name}」`)
    } else if (result.table.last_error) {
      notifyError(new Error(result.table.last_error))
    } else {
      void pollTableSync(table.id, previousSyncedAt)
    }
  } catch (error) {
    notifyError(error)
  }
}

async function removeTable(table: FeishuTableSource) {
  if (!await confirmAction(`删除数据表「${table.name}」及其本地快照？`, '删除飞书数据表')) return
  try {
    await deleteAdminFeishuTable(table.id)
    notifySuccess('数据表已删除')
    await loadFeishuTables()
  } catch (error) {
    notifyError(error)
  }
}

function viewTable(table: FeishuTableSource) {
  void router.push({
    path: '/inventory',
    query: table.is_primary ? {} : { table: String(table.id) },
  })
}

async function save() {
  saving.value = true
  try {
    if (activeTab.value === 'feishu') {
      let credentialChanged = false
      let settingsChanged = false
      if (feishuDirty.value) {
        const result = await saveAdminFeishuSettings({ ...feishuForm })
        feishuInfo.value = result
        feishuForm.app_id = result.app_id || ''
        feishuForm.app_secret = ''
        feishuForm.user_access_token = ''
        feishuForm.refresh_token = ''
        feishuBaseline.value = JSON.stringify(feishuForm)
        credentialChanged = true
      }
      if (systemDirty.value) {
        await persistSystemSettings()
        settingsChanged = true
      }
      if (credentialChanged) {
        notifySuccess('飞书凭证已保存，库存缓存已清理，刷新库存页会重新同步')
      } else if (settingsChanged) {
        notifySuccess('飞书定时同步设置已保存')
      }
      return
    }
    await persistSystemSettings()
    notifySuccess('系统设置已保存，并发与队列限制已实时生效')
  } catch (error) {
    notifyError(error)
  } finally {
    saving.value = false
  }
}

async function persistSystemSettings() {
  const result = await saveAdminSystemSettings({ ...form })
  pools.value = result.pools
  if (result.feishu_sync) feishuSyncInfo.value = result.feishu_sync
  baseline.value = JSON.stringify(form)
}

function sourceLabel(source?: string) {
  if (source === 'database') return '后台已保存'
  if (source === 'environment') return '环境变量'
  if (source === 'token_file') return 'OAuth token 文件'
  return '未配置'
}

function startFeishuOAuth() {
  if (!feishuInfo.value?.app_id || !feishuInfo.value.app_secret_configured) {
    notifyError('请先配置 App ID 和 App Secret，再发起飞书授权')
    return
  }
  const opened = window.open('/api/admin/feishu-oauth/start', '_blank')
  if (!opened) notifyError('浏览器拦截了授权窗口，请允许弹窗后重试')
}

function handleFeishuOAuthMessage(event: MessageEvent) {
  if (event.data === 'feishu-oauth-success') {
    notifySuccess('飞书授权成功，凭证已保存')
    void load()
  }
}

async function cleanupNow() {
  if (!await confirmAction('立即执行一次清理？将删除超过保留期限的任务文件、审计日志和已启用的生成结果图片。', '手动清理')) return
  cleaning.value = true
  try {
    const result = await runAdminCleanup()
    const deletedImages = Number(result.image_assets?.deleted_assets || 0)
    if (result.skipped) {
      notifySuccess(deletedImages
        ? `生图图片清理完成：删除 ${deletedImages} 张；其他自动清理当前已关闭`
        : '自动清理当前已关闭，未执行清理')
    } else {
      notifySuccess(`清理完成：删除 ${result.removed_task_dirs} 个订单任务、${result.removed_activity_dirs} 个活动任务、${result.pruned_audit_logs} 条过期审计日志、${deletedImages} 张生成图片`)
    }
    await load()
  } catch (error) {
    notifyError(error)
  } finally {
    cleaning.value = false
  }
}

async function purgeNow() {
  if (!await confirmAction('此操作将立即清空全部历史任务记录、活动记录和审计日志（排队/运行中的任务除外），且不受保留期限制，删除后无法恢复。确定继续？', '清空全部历史数据')) return
  purging.value = true
  try {
    const result = await runAdminPurge()
    notifySuccess(`已清空：${result.removed_task_dirs} 个订单任务、${result.removed_activity_dirs} 个活动任务、${result.pruned_audit_logs} 条审计日志`)
    await load()
  } catch (error) {
    notifyError(error)
  } finally {
    purging.value = false
  }
}

function poolLine(stats: TaskPoolStats | undefined) {
  if (!stats) return '-'
  return `并发 ${stats.workers} · 队列上限 ${stats.queue_limit} · 排队+运行中 ${stats.queued} · 执行中 ${stats.active}`
}

onMounted(() => {
  window.addEventListener('message', handleFeishuOAuthMessage)
  void load()
})

onBeforeUnmount(() => {
  disposed = true
  window.removeEventListener('message', handleFeishuOAuthMessage)
})
</script>

<template>
  <div class="admin-page admin-system-page">
    <section class="section-band">
      <AdminPageHeader>
        <template #actions>
          <el-button :icon="Refresh" :loading="loading" @click="reload">刷新</el-button>
          <el-button :icon="Brush" :loading="cleaning" @click="cleanupNow">立即清理</el-button>
          <el-button type="danger" plain :icon="Delete" :loading="purging" @click="purgeNow">清空全部</el-button>
          <el-tag v-if="dirty" type="warning" size="small" effect="plain">有未保存修改</el-tag>
          <el-button type="primary" :icon="Setting" :loading="saving" :disabled="!dirty" @click="save">
            {{ activeTab === 'feishu' ? '保存飞书凭证' : '保存设置' }}
          </el-button>
        </template>
      </AdminPageHeader>

      <el-tabs v-model="activeTab" class="system-tabs">
        <el-tab-pane label="通用设置" name="general">
          <el-form v-loading="loading" label-width="160px" class="system-form">
            <h3>后台任务并发与队列</h3>
            <el-form-item label="订单任务并发数">
              <el-input-number v-model="form.task_workers" :min="1" :max="16" />
              <span class="form-hint">同时处理的订单计算任务数</span>
            </el-form-item>
            <el-form-item label="订单任务队列上限">
              <el-input-number v-model="form.task_queue_limit" :min="1" :max="1000" />
              <span class="form-hint">排队+运行中的任务总数上限，超出后拒绝新任务</span>
            </el-form-item>
            <el-form-item label="活动任务并发数">
              <el-input-number v-model="form.activity_workers" :min="1" :max="16" />
              <span class="form-hint">同时处理的批量报名活动任务数</span>
            </el-form-item>
            <el-form-item label="活动任务队列上限">
              <el-input-number v-model="form.activity_queue_limit" :min="1" :max="1000" />
              <span class="form-hint">排队+运行中的活动任务总数上限</span>
            </el-form-item>
            <p class="pool-status">当前订单任务池：{{ poolLine(pools?.orders) }}</p>
            <p class="pool-status">当前活动任务池：{{ poolLine(pools?.activities) }}</p>

            <h3>界面显示</h3>
            <el-form-item label="显示所属公司">
              <el-switch v-model="form.show_company_badge" active-text="显示" inactive-text="隐藏" />
              <span class="form-hint">用户端顶栏是否显示账号所属的公司名。关闭后普通用户看不到公司标签，管理员切换公司不受影响</span>
            </el-form-item>

            <h3>自动清理</h3>
            <el-form-item label="启用自动清理">
              <el-switch v-model="form.cleanup_enabled" />
              <span class="form-hint">定期删除超过保留期限的任务文件、任务记录与审计日志</span>
            </el-form-item>
            <el-form-item label="文件保留天数">
              <el-input-number v-model="form.cleanup_retention_days" :min="1" :max="3650" />
              <span class="form-hint">订单任务和活动任务的文件与记录保留天数</span>
            </el-form-item>
            <el-form-item label="审计日志保留天数">
              <el-input-number v-model="form.audit_retention_days" :min="7" :max="3650" />
              <span class="form-hint">超过保留期限的审计日志将被删除</span>
            </el-form-item>
            <p class="pool-status" v-if="cleanupInfo">
              检查周期：每 {{ Math.round(cleanupInfo.interval_seconds / 3600) }} 小时 ·
              上次执行：{{ cleanupInfo.last_run_at || '尚未执行' }}
            </p>
          </el-form>
        </el-tab-pane>

        <el-tab-pane label="店铺设置" name="store">
          <el-form v-loading="loading" label-width="160px" class="system-form">
            <h3>客服写操作</h3>
            <el-form-item label="写操作总开关">
              <el-switch v-model="form.kefu_writes_enabled" active-text="允许提交" inactive-text="只读（熔断）" />
              <span class="form-hint">关闭后所有用户的店铺客服只能预览，不能提交下架 / 发布 / 价格刷新</span>
            </el-form-item>
            <el-form-item label="失败自动重试">
              <el-switch v-model="form.kefu_auto_retry_enabled" active-text="开启" inactive-text="关闭" />
              <span class="form-hint">平台「系统忙碌」按 2/7/15 分钟退避重试，最多 3 次；关闭后只能手动重试</span>
            </el-form-item>

            <h3>日志与审计清理</h3>
            <el-form-item label="登录日志保留">
              <el-input-number v-model="form.store_login_log_retention_days" :min="7" :max="3650" />
              <span class="form-hint">超过天数的店铺登录 / 失效 / 冷却事件会被自动删除</span>
            </el-form-item>
            <el-form-item label="客服审计保留">
              <el-input-number v-model="form.kefu_action_retention_days" :min="7" :max="3650" />
              <span class="form-hint">超过天数的客服写操作记录（含回执）会被自动删除</span>
            </el-form-item>
            <p class="pool-status">
              这两项跟随「通用设置 → 启用自动清理」的开关与检查周期执行；
              <span v-if="cleanupInfo">上次执行：{{ cleanupInfo.last_run_at || '尚未执行' }}</span>
            </p>
          </el-form>
        </el-tab-pane>

        <el-tab-pane label="飞书设置" name="feishu">
          <el-form v-loading="loading" label-width="180px" class="system-form">
            <el-alert
              v-if="feishuInfo?.error"
              type="error"
              :closable="false"
              show-icon
              title="飞书凭证读取异常"
              :description="feishuInfo.error"
            />
            <el-alert
              v-else-if="feishuInfo && !feishuInfo.credential_key_available"
              type="warning"
              :closable="false"
              show-icon
              title="当前未配置 CREDENTIAL_KEY，无法在后台保存飞书密钥"
              description="请先在服务器环境变量中配置 CREDENTIAL_KEY，或继续使用环境变量提供飞书凭证。"
            />
            <h3>飞书库存凭证</h3>
            <el-form-item label="App ID">
              <el-input v-model="feishuForm.app_id" maxlength="128" placeholder="请输入飞书应用 App ID" />
              <span class="form-hint">{{ sourceLabel(feishuInfo?.app_id_source) }}</span>
            </el-form-item>
            <el-form-item label="App Secret">
              <el-input
                v-model="feishuForm.app_secret"
                type="password"
                show-password
                maxlength="2048"
                :placeholder="feishuInfo?.app_secret_configured ? '已配置，留空保持不变' : '请输入 App Secret'"
              />
              <span class="form-hint">{{ sourceLabel(feishuInfo?.app_secret_source) }}</span>
            </el-form-item>
            <el-form-item label="user_access_token">
              <el-input
                v-model="feishuForm.user_access_token"
                type="password"
                show-password
                maxlength="4096"
                :placeholder="feishuInfo?.user_access_token_configured ? '已配置，留空保持不变' : '请输入 user_access_token'"
              />
              <span class="form-hint">{{ sourceLabel(feishuInfo?.user_access_token_source) }}</span>
            </el-form-item>
            <el-form-item label="refresh_token">
              <el-input
                v-model="feishuForm.refresh_token"
                type="password"
                show-password
                maxlength="4096"
                :placeholder="feishuInfo?.refresh_token_configured ? '已配置，留空保持不变' : '请输入 refresh_token'"
              />
              <span class="form-hint">{{ sourceLabel(feishuInfo?.refresh_token_source) }}</span>
            </el-form-item>
            <h3>飞书数据表</h3>
            <div class="feishu-tables-section">
              <div class="feishu-tables-toolbar">
                <el-button type="primary" :icon="Plus" @click="openCreateTable">新增数据表</el-button>
                <el-button :icon="Refresh" :loading="tablesLoading" @click="loadFeishuTables">刷新</el-button>
              </div>
              <el-table v-loading="tablesLoading" :data="feishuTables" row-key="id" class="feishu-tables-table" scrollbar-always-on>
                <el-table-column label="名称" min-width="210">
                  <template #default="{ row }">
                    <div class="feishu-table-name">
                      <span class="feishu-table-name__text">{{ row.name }}</span>
                      <el-tag v-if="row.is_primary" size="small" effect="plain">主表</el-tag>
                      <el-tooltip v-if="row.last_error" :content="row.last_error" placement="top">
                        <el-tag type="danger" size="small" effect="plain">同步失败</el-tag>
                      </el-tooltip>
                    </div>
                  </template>
                </el-table-column>
                <el-table-column label="Wiki" width="110">
                  <template #default="{ row }">
                    <a class="feishu-table-link" :href="row.wiki_url" target="_blank" rel="noopener noreferrer">打开链接</a>
                  </template>
                </el-table-column>
                <el-table-column label="记录数" width="90" align="right">
                  <template #default="{ row }">{{ row.record_count }}</template>
                </el-table-column>
                <el-table-column label="最近同步" width="210">
                  <template #default="{ row }">
                    <span v-if="row.syncing" class="sync-in-progress">
                      <span class="sync-in-progress__dot" />
                      <span>同步中</span>
                      <span v-if="row.sync_records" class="sync-progress-text">
                        {{ row.sync_pages || 1 }} 页 · {{ row.sync_records.toLocaleString() }} 条
                      </span>
                    </span>
                    <span v-else>{{ row.synced_at || '-' }}</span>
                  </template>
                </el-table-column>
                <el-table-column label="按视图" width="86" align="center">
                  <template #default="{ row }">
                    <el-switch
                      :model-value="row.use_view"
                      :loading="tableScopeUpdating.has(row.id)"
                      :disabled="row.is_primary || row.syncing"
                      @change="toggleTableView(row, $event)"
                    />
                  </template>
                </el-table-column>
                <el-table-column label="启用" width="80" align="center">
                  <template #default="{ row }">
                    <el-switch
                      :model-value="row.enabled"
                      :disabled="row.is_primary"
                      @change="toggleTableEnabled(row, $event)"
                    />
                  </template>
                </el-table-column>
                <el-table-column label="操作" width="230" fixed="right">
                  <template #default="{ row }">
                    <el-button link type="primary" :disabled="!row.enabled || row.syncing" @click="syncTable(row)">
                      {{ row.syncing ? '同步中' : '同步' }}
                    </el-button>
                    <el-button link type="primary" :disabled="!row.enabled" @click="viewTable(row)">查看</el-button>
                    <el-button link type="primary" @click="openEditTable(row)">编辑</el-button>
                    <el-button v-if="!row.is_primary" link type="danger" @click="removeTable(row)">删除</el-button>
                  </template>
                </el-table-column>
              </el-table>
            </div>
            <h3>用户授权</h3>
            <el-form-item label="飞书用户授权">
              <el-button type="primary" @click="startFeishuOAuth">跳转飞书授权</el-button>
              <span class="form-hint">App ID / App Secret 不会自动完成用户授权，授权成功后会自动保存凭证</span>
            </el-form-item>
            <p class="pool-status">
              回调地址（需添加到飞书开发者后台「安全设置 → 重定向 URL」）：
              <code>{{ feishuInfo?.oauth_redirect_uri || '加载中...' }}</code>
            </p>
            <h3>定时同步</h3>
            <el-form-item label="启用定时同步">
              <el-switch v-model="form.feishu_sync_enabled" active-text="开启" inactive-text="关闭" />
              <span class="form-hint">关闭后库存页仍读取数据库快照，但不会自动请求飞书更新</span>
            </el-form-item>
            <el-form-item label="同步间隔（小时）">
              <el-input-number v-model="form.feishu_sync_interval_hours" :min="1" :max="168" />
              <span class="form-hint">默认 24 小时同步一次；修改后下一轮调度生效</span>
            </el-form-item>
            <p class="pool-status">
              最近一次定时同步：{{ feishuSyncInfo?.last_run_at || '尚未执行' }}
              <span v-if="feishuSyncInfo?.last_error" class="form-error">失败信息：{{ feishuSyncInfo.last_error }}</span>
            </p>
            <p class="pool-status">列顺序和列宽请在「后台管理 → 库存管理」直接拖拽表头调整；用户端只读展示。</p>
            <p class="pool-status">
              密钥会使用 CREDENTIAL_KEY 加密保存，页面不会回显明文；留空表示保持已保存的值。保存后立即生效，无需重启后端。
            </p>
            <p class="pool-status">
              user_access_token 过期后会自动使用 refresh_token 刷新；刷新后的新凭证也会写回后台配置。
            </p>
            <p class="pool-status">
              修改 App ID / App Secret 时，请确保下面的 token 属于同一个飞书应用，否则刷新会失败。
            </p>
            <p v-if="feishuInfo?.updated_at" class="pool-status">最近更新时间：{{ feishuInfo.updated_at }}</p>
          </el-form>
          <el-dialog
            v-model="tableDialogVisible"
            :title="tableEditing ? '编辑飞书数据表' : '新增飞书数据表'"
            width="520px"
            append-to-body
          >
            <el-form label-position="top" @submit.prevent>
              <el-form-item label="数据表名称">
                <el-input v-model="tableForm.name" maxlength="255" placeholder="例如：供应商管理" @keyup.enter="saveTable" />
              </el-form-item>
              <el-form-item label="Wiki 链接">
                <el-input v-model="tableForm.wiki_url" maxlength="2048" placeholder="https://.../wiki/..." @keyup.enter="saveTable" />
              </el-form-item>
              <el-form-item v-if="!tableEditing?.is_primary" label="启用">
                <el-switch v-model="tableForm.enabled" />
              </el-form-item>
              <el-form-item label="同步范围">
                <el-switch
                  v-model="tableForm.use_view"
                  active-text="按链接视图"
                  inactive-text="整张表"
                />
              </el-form-item>
            </el-form>
            <template #footer>
              <el-button @click="tableDialogVisible = false">取消</el-button>
              <el-button type="primary" :loading="tableSaving" @click="saveTable">保存</el-button>
            </template>
          </el-dialog>
        </el-tab-pane>
      </el-tabs>
    </section>
  </div>
</template>

<style scoped>
.system-form h3 {
  margin: 26px 0 16px;
  padding-bottom: 10px;
  color: var(--tb-color-text-strong, #101828);
  font-size: 15px;
  border-bottom: 1px solid var(--tb-color-border-subtle, #edf0f4);
}
.system-form h3:first-child {
  margin-top: 6px;
}
.form-hint {
  margin-left: 12px;
  color: var(--tb-color-text-placeholder, #98a2b3);
  font-size: 12px;
}
.pool-status {
  margin: 4px 0 12px;
  color: var(--tb-color-text-muted, #667085);
  font-size: 13px;
}
.form-error {
  margin-left: 12px;
  color: var(--tb-color-danger, #d92d20);
}
.feishu-tables-section {
  margin-bottom: 8px;
}
.feishu-tables-toolbar {
  display: flex;
  gap: 8px;
  margin-bottom: 10px;
}
.feishu-tables-table {
  width: 100%;
}
.feishu-table-name {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.feishu-table-name__text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.feishu-table-link {
  color: var(--tb-color-primary, #2563eb);
  font-weight: 500;
  text-decoration: none;
}
.feishu-table-link:hover {
  color: var(--tb-color-primary-hover, #1d4ed8);
  text-decoration: underline;
  text-underline-offset: 2px;
}
.sync-in-progress {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--tb-color-primary, #2563eb);
  font-size: 13px;
}
.sync-in-progress__dot {
  width: 6px;
  height: 6px;
  background: currentColor;
  border-radius: 50%;
  animation: sync-pulse 1.2s ease-in-out infinite;
}
.sync-progress-text {
  margin-left: 2px;
  color: var(--tb-color-text-muted, #667085);
  font-size: 12px;
}
@keyframes sync-pulse {
  0%,
  100% {
    opacity: .35;
    transform: scale(.85);
  }
  50% {
    opacity: 1;
    transform: scale(1);
  }
}
</style>
