<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { CircleCheck, CircleClose, Clock, Delete, Document, Download, Refresh, User as UserIcon } from '@element-plus/icons-vue'
import { adminActivityDownloadUrl, adminDownloadUrl, deleteAdminActivityTask, deleteAdminTask, getAdminActivityTasks, getAdminTasks } from '../api'
import { confirmAction, notifyError, notifySuccess } from '../feedback'
import type { ActivityTaskItem, TaskItem } from '../types'
import AdminPageHeader from '../components/AdminPageHeader.vue'

const orderTasks = ref<TaskItem[]>([])
const activityTasks = ref<ActivityTaskItem[]>([])
const loading = ref(false)
const deleting = ref<string | null>(null)

async function load() {
  loading.value = true
  try {
    ;[orderTasks.value, activityTasks.value] = await Promise.all([getAdminTasks(), getAdminActivityTasks()])
  } catch (error) {
    notifyError(error)
  } finally {
    loading.value = false
  }
}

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

type TaskLike = { status: string }
const statusQuickFilter = ref<'all' | 'active' | 'completed' | 'failed'>('all')

function matchesQuick(status: string) {
  if (statusQuickFilter.value === 'active') return ['preparing', 'queued', 'running'].includes(status)
  if (statusQuickFilter.value === 'completed') return status === 'completed'
  if (statusQuickFilter.value === 'failed') return status === 'failed'
  return true
}

/** 两类任务共享同一个状态维度，指标卡统计的是两类任务的总和 */
const taskStats = computed(() => {
  const all: TaskLike[] = [...orderTasks.value, ...activityTasks.value]
  return {
    total: all.length,
    active: all.filter((t) => ['preparing', 'queued', 'running'].includes(t.status)).length,
    completed: all.filter((t) => t.status === 'completed').length,
    failed: all.filter((t) => t.status === 'failed').length,
  }
})

const shownOrderTasks = computed(() => orderTasks.value.filter((t) => matchesQuick(t.status)))
const shownActivityTasks = computed(() => activityTasks.value.filter((t) => matchesQuick(t.status)))

function applyQuick(key: typeof statusQuickFilter.value) {
  statusQuickFilter.value = statusQuickFilter.value === key ? 'all' : key
}

async function removeOrderTask(task: TaskItem) {
  if (['preparing', 'queued', 'running'].includes(task.status)) return
  const key = `order:${task.id}`
  try {
    if (!await confirmAction(`删除用户 ${task.owner_username || task.owner_name || '-'} 的订单计算任务？删除后无法恢复。`, '管理员删除任务')) return
    deleting.value = key
    await deleteAdminTask(task.id)
    orderTasks.value = orderTasks.value.filter((item) => item.id !== task.id)
    notifySuccess('订单计算任务已删除')
  } catch (error) {
    notifyError(error)
  } finally {
    deleting.value = null
  }
}

async function removeActivityTask(task: ActivityTaskItem) {
  if (['queued', 'running'].includes(task.status)) return
  const key = `activity:${task.id}`
  try {
    if (!await confirmAction(`删除用户 ${task.owner_username || task.owner_name || '-'} 的批量报活动任务？删除后无法恢复。`, '管理员删除任务')) return
    deleting.value = key
    await deleteAdminActivityTask(task.id)
    activityTasks.value = activityTasks.value.filter((item) => item.id !== task.id)
    notifySuccess('批量报活动任务已删除')
  } catch (error) {
    notifyError(error)
  } finally {
    deleting.value = null
  }
}

onMounted(load)
</script>

<template>
  <div class="admin-page admin-tasks-page">
    <section class="section-band">
      <AdminPageHeader>
        <template #actions>
          <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
        </template>
      </AdminPageHeader>

      <div class="admin-stat-grid">
        <button type="button" class="admin-stat-card" :class="{ active: statusQuickFilter === 'all' }" :aria-pressed="statusQuickFilter === 'all'" @click="applyQuick('all')">
          <span class="admin-stat-card__icon is-blue"><el-icon><Document /></el-icon></span>
          <span class="admin-stat-card__body"><strong class="admin-stat-card__value">{{ taskStats.total }}</strong><span class="admin-stat-card__label">全部任务</span></span>
        </button>
        <button type="button" class="admin-stat-card" :class="{ active: statusQuickFilter === 'active' }" :aria-pressed="statusQuickFilter === 'active'" @click="applyQuick('active')">
          <span class="admin-stat-card__icon is-orange"><el-icon><Clock /></el-icon></span>
          <span class="admin-stat-card__body"><strong class="admin-stat-card__value">{{ taskStats.active }}</strong><span class="admin-stat-card__label">进行中</span></span>
        </button>
        <button type="button" class="admin-stat-card" :class="{ active: statusQuickFilter === 'completed' }" :aria-pressed="statusQuickFilter === 'completed'" @click="applyQuick('completed')">
          <span class="admin-stat-card__icon is-green"><el-icon><CircleCheck /></el-icon></span>
          <span class="admin-stat-card__body"><strong class="admin-stat-card__value">{{ taskStats.completed }}</strong><span class="admin-stat-card__label">已完成</span></span>
        </button>
        <button type="button" class="admin-stat-card" :class="{ active: statusQuickFilter === 'failed' }" :aria-pressed="statusQuickFilter === 'failed'" @click="applyQuick('failed')">
          <span class="admin-stat-card__icon is-red"><el-icon><CircleClose /></el-icon></span>
          <span class="admin-stat-card__body"><strong class="admin-stat-card__value">{{ taskStats.failed }}</strong><span class="admin-stat-card__label">失败</span></span>
        </button>
      </div>

      <el-tabs>
        <el-tab-pane label="订单计算任务">
          <el-table v-loading="loading" :data="shownOrderTasks" row-key="id" stripe scrollbar-always-on>
            <el-table-column label="用户" min-width="180">
              <template #default="scope">
                <div class="task-owner">
                  <span class="task-owner__avatar">{{ [...(scope.row.owner_name || scope.row.owner_username || '?')][0]?.toUpperCase() }}</span>
                  <span class="task-owner__copy"><strong>{{ scope.row.owner_name || '—' }}</strong><small>{{ scope.row.owner_username || '—' }}</small></span>
                </div>
              </template>
            </el-table-column>
            <el-table-column prop="created_at" label="创建时间" width="180" />
            <el-table-column prop="region_name" label="区域" width="110" />
            <el-table-column label="任务编号" min-width="190"><template #default="scope"><span class="mono">{{ scope.row.id }}</span></template></el-table-column>
            <el-table-column label="状态" width="100"><template #default="scope"><el-tag :type="statusType(scope.row.status)">{{ statusText(scope.row.status) }}</el-tag></template></el-table-column>
            <el-table-column label="进度" width="150"><template #default="scope"><el-progress :percentage="scope.row.progress" :stroke-width="8" /></template></el-table-column>
            <el-table-column label="结果" width="90"><template #default="scope"><el-button v-if="scope.row.download_ready" type="success" link :icon="Download" tag="a" :href="adminDownloadUrl(scope.row.id)">下载</el-button><span v-else>-</span></template></el-table-column>
            <el-table-column label="操作" width="110" fixed="right"><template #default="scope"><el-button v-if="!['preparing', 'queued', 'running'].includes(scope.row.status)" link type="danger" :icon="Delete" :loading="deleting === `order:${scope.row.id}`" @click="removeOrderTask(scope.row)">删除</el-button><span v-else class="table-muted">处理中</span></template></el-table-column>
            <template #empty>
              <el-empty :image-size="68" :description="statusQuickFilter === 'all' ? '暂无订单计算任务' : '当前筛选下没有订单计算任务'" />
            </template>
          </el-table>
        </el-tab-pane>
        <el-tab-pane label="批量报名活动任务">
          <el-table v-loading="loading" :data="shownActivityTasks" row-key="id" stripe scrollbar-always-on>
            <el-table-column label="用户" min-width="180">
              <template #default="scope">
                <div class="task-owner">
                  <span class="task-owner__avatar">{{ [...(scope.row.owner_name || scope.row.owner_username || '?')][0]?.toUpperCase() }}</span>
                  <span class="task-owner__copy"><strong>{{ scope.row.owner_name || '—' }}</strong><small>{{ scope.row.owner_username || '—' }}</small></span>
                </div>
              </template>
            </el-table-column>
            <el-table-column prop="created_at" label="创建时间" width="180" />
            <el-table-column prop="region_name" label="区域" width="110" />
            <el-table-column prop="filename" label="文件名" min-width="190" />
            <el-table-column label="状态" width="100"><template #default="scope"><el-tag :type="statusType(scope.row.status)">{{ statusText(scope.row.status) }}</el-tag></template></el-table-column>
            <el-table-column label="进度" width="150"><template #default="scope"><el-progress :percentage="scope.row.progress" :stroke-width="8" /></template></el-table-column>
            <el-table-column label="结果" width="90"><template #default="scope"><el-button v-if="scope.row.download_ready" type="success" link :icon="Download" tag="a" :href="adminActivityDownloadUrl(scope.row.id)">下载</el-button><span v-else>-</span></template></el-table-column>
            <el-table-column label="操作" width="110" fixed="right"><template #default="scope"><el-button v-if="!['queued', 'running'].includes(scope.row.status)" link type="danger" :icon="Delete" :loading="deleting === `activity:${scope.row.id}`" @click="removeActivityTask(scope.row)">删除</el-button><span v-else class="table-muted">处理中</span></template></el-table-column>
            <template #empty>
              <el-empty :image-size="68" :description="statusQuickFilter === 'all' ? '暂无报名活动任务' : '当前筛选下没有报名活动任务'" />
            </template>
          </el-table>
        </el-tab-pane>
      </el-tabs>
    </section>
  </div>
</template>

<style scoped>
.task-owner { display: flex; align-items: center; gap: 10px; min-width: 0; }
.task-owner__avatar { width: 32px; height: 32px; display: grid; place-items: center; flex: 0 0 32px; color: var(--tb-color-primary, #2563eb); background: var(--tb-color-primary-soft, #eef4ff); border-radius: 50%; font-size: 13px; font-weight: 600; }
.task-owner__copy { min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.task-owner__copy strong { color: var(--tb-color-text-strong, #101828); font-size: 13px; font-weight: 600; }
.task-owner__copy small { color: var(--tb-color-text-muted, #667085); font-size: 12px; }
</style>
