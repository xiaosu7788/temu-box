<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { CircleCheck, CircleClose, Clock, Delete, Document, Download, Refresh } from '@element-plus/icons-vue'
import { activityDownloadUrl, deleteActivityTask, deleteTask, downloadUrl, getMyActivityTasks, getTasks } from '../api'
import { confirmAction, notifyError, notifySuccess } from '../feedback'
import type { ActivityTaskItem, TaskItem } from '../types'
import CopyableText from '../components/CopyableText.vue'

const tasks = ref<TaskItem[]>([])
const activityTasks = ref<ActivityTaskItem[]>([])
const loading = ref(false)
const deleting = ref<string | null>(null)

interface HistoryItem {
  id: string
  kind: 'order' | 'activity'
  taskType: '订单计算' | '批量报活动'
  title: string
  createdAt: string
  status: string
  regionName: string
  progress: number
  summary: string
  downloadReady: boolean
}

const historyItems = computed<HistoryItem[]>(() => [
  ...tasks.value.map((task) => ({
    id: task.id,
    kind: 'order' as const,
    taskType: '订单计算' as const,
    title: '订单成本计算',
    createdAt: task.created_at,
    status: task.status,
    regionName: task.region_name || task.region_code || '美国区',
    progress: task.progress,
    summary: task.stats.total === undefined
      ? (task.message || '-')
      : `匹配 ${task.stats.matched ?? 0} / ${task.stats.total}`,
    downloadReady: task.download_ready,
  })),
  ...activityTasks.value.map((task) => ({
    id: task.id,
    kind: 'activity' as const,
    taskType: '批量报活动' as const,
    title: task.filename,
    createdAt: task.created_at || '',
    status: task.status,
    regionName: task.region_name || task.region_code || '美国区',
    progress: task.progress,
    summary: task.stats?.processed_rows === undefined
      ? (task.message || '-')
      : `处理 ${task.stats.processed_rows} 行，删除 ${task.stats.removed_rows ?? 0} 行`,
    downloadReady: task.download_ready,
  })),
].sort((left, right) => (Date.parse(right.createdAt) || 0) - (Date.parse(left.createdAt) || 0)))

function statusText(status: string) {
  return { preparing: '准备中', queued: '排队中', running: '处理中', completed: '已完成', failed: '失败' }[status] || status
}

function statusType(status: string) {
  if (status === 'completed') return 'success'
  if (status === 'failed') return 'danger'
  if (status === 'queued') return 'info'
  if (status === 'preparing') return 'warning'
  return 'primary'
}

function formatTime(value: string) {
  if (!value) return '-'
  const date = new Date(value)
  if (!Number.isFinite(date.getTime())) return value
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getMonth() + 1}/${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

type QuickFilter = 'all' | 'active' | 'completed' | 'failed'
const quickFilter = ref<QuickFilter>('all')
function matchesQuick(status: string) {
  if (quickFilter.value === 'active') return ['preparing', 'queued', 'running'].includes(status)
  if (quickFilter.value === 'completed') return status === 'completed'
  if (quickFilter.value === 'failed') return status === 'failed'
  return true
}
const shownItems = computed(() => historyItems.value.filter((item) => matchesQuick(item.status)))
const historyStats = computed(() => ({
  total: historyItems.value.length,
  active: historyItems.value.filter((i) => ['preparing', 'queued', 'running'].includes(i.status)).length,
  completed: historyItems.value.filter((i) => i.status === 'completed').length,
  failed: historyItems.value.filter((i) => i.status === 'failed').length,
}))
function applyQuick(key: QuickFilter) {
  quickFilter.value = quickFilter.value === key ? 'all' : key
}

async function load() {
  loading.value = true
  try {
    ;[tasks.value, activityTasks.value] = await Promise.all([getTasks(), getMyActivityTasks()])
  } catch (error) {
    notifyError(error)
  } finally {
    loading.value = false
  }
}

async function remove(task: HistoryItem) {
  if (['preparing', 'queued', 'running'].includes(task.status)) return
  const deletingKey = `${task.kind}:${task.id}`
  try {
    if (!await confirmAction(`删除这条${task.taskType}任务记录？删除后无法恢复。`, '确认删除')) return
    deleting.value = deletingKey
    if (task.kind === 'order') {
      await deleteTask(task.id)
      tasks.value = tasks.value.filter((item) => item.id !== task.id)
    } else {
      await deleteActivityTask(task.id)
      activityTasks.value = activityTasks.value.filter((item) => item.id !== task.id)
    }
    notifySuccess('任务记录已删除')
  } catch (error) {
    notifyError(error)
  } finally {
    deleting.value = null
  }
}

onMounted(load)
</script>

<template>
  <section class="section-band task-history-page">
    <div class="section-heading section-heading--actions-only">
      <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
    </div>

    <div class="admin-stat-grid history-stat-grid">
      <button type="button" class="admin-stat-card" :class="{ active: quickFilter === 'all' }" :aria-pressed="quickFilter === 'all'" @click="applyQuick('all')">
        <span class="admin-stat-card__icon is-blue"><el-icon><Document /></el-icon></span>
        <span class="admin-stat-card__body"><strong class="admin-stat-card__value">{{ historyStats.total }}</strong><span class="admin-stat-card__label">全部任务</span></span>
      </button>
      <button type="button" class="admin-stat-card" :class="{ active: quickFilter === 'active' }" :aria-pressed="quickFilter === 'active'" @click="applyQuick('active')">
        <span class="admin-stat-card__icon is-orange"><el-icon><Clock /></el-icon></span>
        <span class="admin-stat-card__body"><strong class="admin-stat-card__value">{{ historyStats.active }}</strong><span class="admin-stat-card__label">进行中</span></span>
      </button>
      <button type="button" class="admin-stat-card" :class="{ active: quickFilter === 'completed' }" :aria-pressed="quickFilter === 'completed'" @click="applyQuick('completed')">
        <span class="admin-stat-card__icon is-green"><el-icon><CircleCheck /></el-icon></span>
        <span class="admin-stat-card__body"><strong class="admin-stat-card__value">{{ historyStats.completed }}</strong><span class="admin-stat-card__label">已完成</span></span>
      </button>
      <button type="button" class="admin-stat-card" :class="{ active: quickFilter === 'failed' }" :aria-pressed="quickFilter === 'failed'" @click="applyQuick('failed')">
        <span class="admin-stat-card__icon is-red"><el-icon><CircleClose /></el-icon></span>
        <span class="admin-stat-card__body"><strong class="admin-stat-card__value">{{ historyStats.failed }}</strong><span class="admin-stat-card__label">失败</span></span>
      </button>
    </div>

    <el-table v-loading="loading" :data="shownItems" row-key="id" stripe scrollbar-always-on>
      <el-table-column label="创建时间" width="120">
        <template #default="scope"><span class="mono">{{ formatTime(scope.row.createdAt) }}</span></template>
      </el-table-column>
      <el-table-column label="任务类型" width="125">
        <template #default="scope"><el-tag :type="scope.row.kind === 'order' ? 'primary' : 'warning'" effect="plain">{{ scope.row.taskType }}</el-tag></template>
      </el-table-column>
      <el-table-column label="任务内容" min-width="260">
        <template #default="scope">
          <div class="history-task-title" :title="scope.row.title">{{ scope.row.title }}</div>
          <div class="history-task-id">
            <CopyableText :text="scope.row.id" tooltip="点击复制任务ID" />
          </div>
        </template>
      </el-table-column>
      <el-table-column prop="regionName" label="区域" width="110" />
      <el-table-column label="状态" width="100"><template #default="scope"><el-tag :type="statusType(scope.row.status)">{{ statusText(scope.row.status) }}</el-tag></template></el-table-column>
      <el-table-column label="进度" width="160"><template #default="scope"><el-progress :percentage="scope.row.progress" :stroke-width="8" /></template></el-table-column>
      <el-table-column prop="summary" label="处理情况" min-width="190" />
      <el-table-column label="结果" width="100" align="right">
        <template #default="scope">
          <el-button v-if="scope.row.downloadReady" type="success" link :icon="Download" tag="a" :href="scope.row.kind === 'order' ? downloadUrl(scope.row.id) : activityDownloadUrl(scope.row.id)">下载</el-button>
          <span v-else>-</span>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="110" fixed="right">
        <template #default="scope">
          <el-button v-if="!['preparing', 'queued', 'running'].includes(scope.row.status)" link type="danger" :icon="Delete" :loading="deleting === `${scope.row.kind}:${scope.row.id}`" @click="remove(scope.row)">删除</el-button>
          <span v-else class="table-muted">处理中</span>
        </template>
      </el-table-column>
      <template #empty>
        <el-empty :image-size="68" :description="quickFilter === 'all' ? '暂无任务记录' : '当前筛选下没有任务'">
          <el-button v-if="quickFilter === 'all'" type="primary" @click="$router.push('/orders')">创建订单计算</el-button>
          <el-button v-else @click="quickFilter = 'all'">查看全部</el-button>
        </el-empty>
      </template>
    </el-table>
  </section>
</template>

<style scoped>
.task-history-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.task-history-page .section-heading {
  margin-bottom: 0;
}

.history-stat-grid {
  margin-bottom: 0;
}

.history-task-title {
  overflow: hidden;
  color: var(--tb-color-text-strong, #101828);
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.history-task-id {
  margin-top: 4px;
}

@media (max-width: 720px) {
  .task-history-page {
    gap: 12px;
  }
}
</style>
