<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { Delete, Edit, Plus, Refresh, Search, Setting, VideoPlay } from '@element-plus/icons-vue'
import { createAdminImageChannel, deleteAdminImageChannel, getAdminImageAssets, getAdminImageAttempts, getAdminImageJobs, getAdminImageSummary, toggleAdminImageChannel, updateAdminImageChannel } from '../api'
import type { ImageChannel, ImageJob, ImageJobAttempt } from '../api'
import { confirmAction, notifyError, notifySuccess } from '../feedback'

type AdminTab = 'overview' | 'jobs' | 'attempts' | 'channels' | 'storage'
const activeTab = ref<AdminTab>('overview')
const loading = ref(false)
const summary = ref<{ total: number; counts: Record<string, number>; channels: ImageChannel[]; availability: Record<string, unknown> } | null>(null)
const jobs = ref<ImageJob[]>([])
const attempts = ref<ImageJobAttempt[]>([])
const attemptsTotal = ref(0)
const assets = ref<Array<{ id: string; job_id: string; owner_id: number; storage_key: string; mime: string; bytes: number; width: number | null; height: number | null; exists: boolean; created_at: string | null }>>([])
const assetSummary = ref({ total: 0, total_bytes: 0 })
const query = ref('')
const status = ref('')
const channelDialog = ref(false)
const editing = ref<ImageChannel | null>(null)
const saving = ref(false)
const form = reactive({ name: '', provider: 'fake' as 'fake' | 'openai-compatible', base_url: '', model: 'temu-box-demo', api_key: '', enabled: true, priority: 100 })

async function loadSummary() {
  loading.value = true
  try { summary.value = await getAdminImageSummary() } catch (error) { notifyError(error) } finally { loading.value = false }
}

async function loadJobs() {
  loading.value = true
  try { jobs.value = (await getAdminImageJobs({ query: query.value, status: status.value, limit: 200 })).items } catch (error) { notifyError(error) } finally { loading.value = false }
}

async function loadAttempts() {
  loading.value = true
  try {
    const data = await getAdminImageAttempts({ query: query.value, status: status.value, limit: 200 })
    attempts.value = data.items
    attemptsTotal.value = data.total
  } catch (error) { notifyError(error) } finally { loading.value = false }
}

async function loadAssets() {
  loading.value = true
  try { const data = await getAdminImageAssets(); assets.value = data.items; assetSummary.value = { total: data.total, total_bytes: data.total_bytes } } catch (error) { notifyError(error) } finally { loading.value = false }
}

function openCreate() {
  editing.value = null
  Object.assign(form, { name: '', provider: 'fake', base_url: '', model: 'temu-box-demo', api_key: '', enabled: true, priority: 100 })
  channelDialog.value = true
}

function openEdit(channel: ImageChannel) {
  editing.value = channel
  Object.assign(form, { name: channel.name, provider: channel.provider, base_url: channel.base_url, model: channel.model, api_key: '', enabled: channel.enabled, priority: channel.priority })
  channelDialog.value = true
}

async function saveChannel() {
  saving.value = true
  try {
    const payload = { ...form, ...(form.api_key ? { api_key: form.api_key } : {}) }
    if (editing.value) await updateAdminImageChannel(editing.value.id, payload)
    else await createAdminImageChannel(payload)
    channelDialog.value = false
    notifySuccess('生图渠道已保存')
    await loadSummary()
  } catch (error) { notifyError(error) } finally { saving.value = false }
}

async function toggle(channel: ImageChannel) {
  try { await toggleAdminImageChannel(channel.id, !channel.enabled); await loadSummary(); notifySuccess(channel.enabled ? '渠道已停用' : '渠道已启用') } catch (error) { notifyError(error) }
}

async function remove(channel: ImageChannel) {
  if (!await confirmAction(`删除生图渠道「${channel.name}」？`, '确认删除')) return
  try { await deleteAdminImageChannel(channel.id); await loadSummary(); notifySuccess('渠道已删除') } catch (error) { notifyError(error) }
}

function statusLabel(value: string) { return ({ queued: '排队中', running: '生成中', succeeded: '成功', failed: '失败', cancelled: '已取消' } as Record<string, string>)[value] || value }
function refreshActiveTab() {
  if (activeTab.value === 'jobs') return loadJobs()
  if (activeTab.value === 'attempts') return loadAttempts()
  if (activeTab.value === 'storage') return loadAssets()
  return loadSummary()
}

onMounted(() => { void loadSummary() })
</script>

<template>
  <div class="admin-image-page">
    <div class="admin-image-head"><div><div class="admin-image-eyebrow"><el-icon><Setting /></el-icon> 资源与集成</div><h1>生图运维</h1><p>统一管理生图任务、渠道配置、模型健康和结果链路。</p></div><div class="admin-image-head-actions"><el-button :icon="Refresh" :loading="loading" @click="refreshActiveTab">刷新</el-button><el-button type="primary" :icon="Plus" @click="openCreate">新增渠道</el-button></div></div>
    <el-tabs v-model="activeTab" class="admin-image-tabs" @tab-change="(tab: string) => tab === 'jobs' ? loadJobs() : tab === 'attempts' ? loadAttempts() : tab === 'storage' ? loadAssets() : undefined">
      <el-tab-pane name="overview" label="运行概览" />
      <el-tab-pane name="jobs" label="任务记录" />
      <el-tab-pane name="attempts" label="调用记录" />
      <el-tab-pane name="channels" label="模型渠道" />
      <el-tab-pane name="storage" label="存储与备份" />
    </el-tabs>

    <template v-if="activeTab === 'overview'">
      <div class="image-stat-grid"><div class="image-stat-card"><span>任务总数</span><strong>{{ summary?.total || 0 }}</strong></div><div class="image-stat-card is-blue"><span>排队 / 运行</span><strong>{{ (summary?.counts.queued || 0) + (summary?.counts.running || 0) }}</strong></div><div class="image-stat-card is-green"><span>成功</span><strong>{{ summary?.counts.succeeded || 0 }}</strong></div><div class="image-stat-card is-red"><span>失败</span><strong>{{ summary?.counts.failed || 0 }}</strong></div></div>
      <div class="admin-image-overview-grid"><section class="admin-image-card"><div class="admin-image-card-head"><div><h2>渠道健康</h2><p>当前可用的生图渠道与优先级。</p></div><el-button link type="primary" @click="activeTab = 'channels'">管理渠道</el-button></div><div v-if="summary?.channels.length" class="channel-list"><div v-for="channel in summary.channels" :key="channel.id" class="channel-row"><span class="channel-dot" :class="{ off: !channel.enabled, warn: channel.health_status === 'cooling' }" /><div class="channel-main"><strong>{{ channel.name }}</strong><span>{{ channel.provider }} · {{ channel.model }}</span></div><el-tag size="small" :type="channel.enabled ? 'success' : 'info'">{{ channel.enabled ? '启用' : '停用' }}</el-tag><span class="channel-priority">P{{ channel.priority }}</span></div></div><el-empty v-else description="尚未配置生图渠道" /></section><section class="admin-image-card"><div class="admin-image-card-head"><div><h2>运维说明</h2><p>任务、渠道和存储状态集中查看。</p></div></div><ul class="image-ops-list"><li><el-icon><VideoPlay /></el-icon><span>任务状态由数据库持久化，Worker 执行上游调用并转存结果。</span></li><li><el-icon><Setting /></el-icon><span>渠道密钥使用 CREDENTIAL_KEY 加密保存，列表只展示配置状态。</span></li><li><el-icon><Refresh /></el-icon><span>调用记录按 attempt 保留每次上游执行状态和错误信息。</span></li></ul></section></div>
    </template>

    <template v-else-if="activeTab === 'jobs'">
      <section class="admin-image-card"><div class="admin-image-filter"><el-input v-model="query" :prefix-icon="Search" clearable placeholder="搜索任务 ID / 提示词 / 模型" @keyup.enter="loadJobs" /><el-select v-model="status" clearable placeholder="状态" @change="loadJobs"><el-option v-for="item in ['queued', 'running', 'succeeded', 'failed', 'cancelled']" :key="item" :label="statusLabel(item)" :value="item" /></el-select><el-button type="primary" @click="loadJobs">查询</el-button></div><el-table :data="jobs" v-loading="loading" stripe><el-table-column prop="id" label="任务 ID" min-width="190" /><el-table-column prop="prompt" label="提示词" min-width="260" show-overflow-tooltip /><el-table-column label="状态" width="100"><template #default="scope"><el-tag size="small" :type="scope.row.status === 'succeeded' ? 'success' : scope.row.status === 'failed' ? 'danger' : 'warning'">{{ statusLabel(scope.row.status) }}</el-tag></template></el-table-column><el-table-column prop="model" label="模型" min-width="140" /><el-table-column prop="requested_images" label="张数" width="70" /><el-table-column prop="created_at" label="创建时间" width="180" /><el-table-column label="结果" width="80"><template #default="scope">{{ scope.row.assets.length }} 张</template></el-table-column></el-table></section>
    </template>

    <template v-else-if="activeTab === 'attempts'">
      <section class="admin-image-card"><div class="admin-image-filter"><el-input v-model="query" :prefix-icon="Search" clearable placeholder="搜索任务、提示词、用户或 Worker" @keyup.enter="loadAttempts" /><el-select v-model="status" clearable placeholder="调用状态" @change="loadAttempts"><el-option v-for="item in ['running', 'succeeded', 'failed', 'cancelled']" :key="item" :label="statusLabel(item)" :value="item" /></el-select><el-button type="primary" @click="loadAttempts">查询</el-button></div><el-table :data="attempts" v-loading="loading" stripe><el-table-column prop="created_at" label="开始时间" width="180" /><el-table-column label="用户" width="150"><template #default="scope">{{ scope.row.username || `用户 ${scope.row.owner_id}` }}</template></el-table-column><el-table-column prop="job_id" label="任务 ID" min-width="180" /><el-table-column label="执行次数" width="100"><template #default="scope">第 {{ scope.row.attempt_no }} 次</template></el-table-column><el-table-column label="状态" width="100"><template #default="scope"><el-tag size="small" :type="scope.row.status === 'succeeded' ? 'success' : scope.row.status === 'failed' ? 'danger' : 'warning'">{{ statusLabel(scope.row.status) }}</el-tag></template></el-table-column><el-table-column prop="provider" label="供应商" width="150" /><el-table-column prop="model" label="模型" min-width="150" /><el-table-column prop="worker_id" label="Worker" min-width="140" show-overflow-tooltip /><el-table-column prop="provider_task_id" label="上游任务 ID" min-width="150" show-overflow-tooltip /><el-table-column prop="error_message" label="错误信息" min-width="220" show-overflow-tooltip /></el-table><p class="attempt-total">共 {{ attemptsTotal }} 条调用记录，当前显示 {{ attempts.length }} 条（最多 200 条）</p></section>
    </template>

    <template v-else-if="activeTab === 'channels'">
      <section class="admin-image-card"><div class="admin-image-card-head"><div><h2>模型渠道</h2><p>优先级越小越优先。fake 渠道用于本地验收，OpenAI-compatible 渠道用于接入外部服务。</p></div><el-button type="primary" :icon="Plus" @click="openCreate">新增渠道</el-button></div><el-table :data="summary?.channels || []" v-loading="loading" stripe><el-table-column prop="name" label="渠道名称" min-width="180" /><el-table-column prop="provider" label="类型" width="170" /><el-table-column prop="model" label="默认模型" min-width="180" /><el-table-column prop="priority" label="优先级" width="90" /><el-table-column label="密钥" width="100"><template #default="scope"><el-tag size="small" :type="scope.row.has_api_key ? 'success' : 'info'">{{ scope.row.has_api_key ? '已配置' : '未配置' }}</el-tag></template></el-table-column><el-table-column label="状态" width="100"><template #default="scope"><el-switch :model-value="scope.row.enabled" @change="toggle(scope.row)" /></template></el-table-column><el-table-column label="操作" width="150" align="right"><template #default="scope"><el-button link type="primary" :icon="Edit" @click="openEdit(scope.row)">编辑</el-button><el-button link type="danger" :icon="Delete" @click="remove(scope.row)">删除</el-button></template></el-table-column></el-table></section>
    </template>

    <template v-else>
      <div class="image-stat-grid"><div class="image-stat-card"><span>结果对象</span><strong>{{ assetSummary.total }}</strong></div><div class="image-stat-card is-blue"><span>占用空间</span><strong>{{ (assetSummary.total_bytes / 1024 / 1024).toFixed(1) }} MB</strong></div></div>
      <section class="admin-image-card"><div class="admin-image-card-head"><div><h2>本地结果对象</h2><p>结果文件保存在服务器 `data/images/results`，这里用于盘点文件是否存在。</p></div><el-button :icon="Refresh" :loading="loading" @click="loadAssets">重新盘点</el-button></div><el-table :data="assets" v-loading="loading" stripe><el-table-column prop="id" label="对象 ID" min-width="190" /><el-table-column prop="job_id" label="任务 ID" min-width="190" /><el-table-column prop="mime" label="格式" width="110" /><el-table-column label="尺寸" width="130"><template #default="scope">{{ scope.row.width && scope.row.height ? `${scope.row.width}×${scope.row.height}` : '—' }}</template></el-table-column><el-table-column label="大小" width="110"><template #default="scope">{{ (scope.row.bytes / 1024).toFixed(1) }} KB</template></el-table-column><el-table-column label="文件" width="100"><template #default="scope"><el-tag size="small" :type="scope.row.exists ? 'success' : 'danger'">{{ scope.row.exists ? '存在' : '缺失' }}</el-tag></template></el-table-column><el-table-column prop="created_at" label="创建时间" width="180" /></el-table></section>
    </template>

    <el-dialog v-model="channelDialog" :title="editing ? '编辑生图渠道' : '新增生图渠道'" width="min(560px, 92vw)"><el-form label-position="top"><el-form-item label="渠道名称" required><el-input v-model="form.name" placeholder="例如：主生图渠道" /></el-form-item><el-form-item label="渠道类型"><el-select v-model="form.provider" style="width: 100%"><el-option label="本地 Fake（开发验收）" value="fake" /><el-option label="OpenAI-compatible" value="openai-compatible" /></el-select></el-form-item><el-form-item v-if="form.provider === 'openai-compatible'" label="Base URL" required><el-input v-model="form.base_url" placeholder="https://api.example.com/v1" /></el-form-item><el-form-item label="默认模型" required><el-input v-model="form.model" placeholder="模型名称" /></el-form-item><el-form-item v-if="form.provider === 'openai-compatible'" label="API Key"><el-input v-model="form.api_key" type="password" show-password placeholder="留空表示保持原密钥" /></el-form-item><el-form-item label="优先级"><el-input-number v-model="form.priority" :min="0" :max="10000" /></el-form-item><el-form-item label="启用"><el-switch v-model="form.enabled" /></el-form-item></el-form><template #footer><el-button @click="channelDialog = false">取消</el-button><el-button type="primary" :loading="saving" @click="saveChannel">保存</el-button></template></el-dialog>
  </div>
</template>

<style scoped>
.admin-image-page { display: flex; flex-direction: column; gap: 16px; }.admin-image-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 20px; }.admin-image-eyebrow { display: flex; gap: 6px; align-items: center; color: var(--primary); font-size: 12px; font-weight: 600; }.admin-image-head h1 { margin: 6px 0 4px; font-size: 24px; }.admin-image-head p { margin: 0; color: var(--text-muted); font-size: 13px; }.admin-image-head-actions { display: flex; gap: 10px; }.admin-image-tabs { margin-bottom: -4px; }.image-stat-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; }.image-stat-card, .admin-image-card { padding: 18px; background: #fff; border: 1px solid var(--border); border-radius: 10px; box-shadow: 0 1px 3px rgba(16,24,40,.04); }.image-stat-card { display: grid; gap: 8px; }.image-stat-card span { color: var(--text-muted); font-size: 12px; }.image-stat-card strong { font-size: 26px; }.image-stat-card.is-blue strong { color: var(--primary); }.image-stat-card.is-green strong { color: var(--success); }.image-stat-card.is-red strong { color: var(--danger); }.admin-image-overview-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }.admin-image-card-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; margin-bottom: 16px; }.admin-image-card-head h2 { margin: 0; font-size: 16px; }.admin-image-card-head p { margin: 5px 0 0; color: var(--text-muted); font-size: 12px; line-height: 1.5; }.channel-list { display: grid; gap: 10px; }.channel-row { display: flex; align-items: center; gap: 10px; padding: 11px 0; border-bottom: 1px solid var(--border); }.channel-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--success); }.channel-dot.off { background: var(--text-placeholder); }.channel-dot.warn { background: #f79009; }.channel-main { min-width: 0; flex: 1; display: grid; gap: 3px; }.channel-main strong { font-size: 13px; }.channel-main span, .channel-priority { color: var(--text-muted); font-size: 11px; }.image-ops-list { display: grid; gap: 16px; margin: 22px 0 0; padding: 0; list-style: none; }.image-ops-list li { display: flex; gap: 10px; color: var(--text-regular); font-size: 13px; line-height: 1.55; }.image-ops-list .el-icon { color: var(--primary); }.admin-image-filter { display: flex; gap: 10px; margin-bottom: 16px; }.admin-image-filter .el-input { width: min(360px, 100%); }.admin-image-filter .el-select { width: 130px; }.attempt-total { margin: 12px 0 0; color: var(--text-muted); font-size: 12px; }
@media (max-width: 850px) { .image-stat-grid { grid-template-columns: repeat(2, 1fr); }.admin-image-overview-grid { grid-template-columns: 1fr; }.admin-image-head { flex-direction: column; }.admin-image-head-actions { align-self: stretch; }.admin-image-filter { flex-wrap: wrap; }.admin-image-filter .el-input { width: 100%; } }
</style>
