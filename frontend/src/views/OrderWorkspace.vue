<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { CopyDocument, Download, RefreshRight } from '@element-plus/icons-vue'
import type { UploadFile, UploadFiles, UploadUserFile } from 'element-plus'
import { createTask, downloadUrl, getTask } from '../api'
import { confirmAction, notifyError, notifySuccess } from '../feedback'
import type { TaskItem } from '../types'
import CostRules from '../components/CostRules.vue'
import FileUploadCard from '../components/FileUploadCard.vue'
import CopyableText from '../components/CopyableText.vue'
import { regionOptionsLoaded, selectedRegionCode as regionCode } from '../regionState'

const router = useRouter()
const salesFiles = ref<UploadUserFile[]>([])
const deliveryFiles = ref<UploadUserFile[]>([])
const task = ref<TaskItem | null>(null)
const submitting = ref(false)
const logOpen = ref<string[]>([])
const logBody = ref<HTMLElement | null>(null)
let pollTimer: number | undefined

const canSubmit = computed(() => salesFiles.value.length === 1 && deliveryFiles.value.length === 1)
const isActive = computed(() => task.value && ['preparing', 'queued', 'running'].includes(task.value.status))

function salesChanged(_file: UploadFile, files: UploadFiles) {
  salesFiles.value = files.slice(-1)
}

function deliveryChanged(_file: UploadFile, files: UploadFiles) {
  deliveryFiles.value = files.slice(-1)
}

function rawFile(files: UploadUserFile[]): File | null {
  return files[0]?.raw || null
}

async function copyAllLogs() {
  if (!task.value?.logs?.length) return
  const text = task.value.logs.join('\n')
  await navigator.clipboard.writeText(text)
  notifySuccess('已复制全部任务日志')
}

async function submit() {
  const sales = rawFile(salesFiles.value)
  const delivery = rawFile(deliveryFiles.value)
  if (!sales || !delivery) return
  const ok = await confirmAction(
    `即将开始计算：\n\n公司成本档案 · ${regionCode.value || '默认区域'}\n销售订单：${sales.name}\n派送订单：${delivery.name}\n\n计算在后台执行，完成后可下载结果。`,
    '确认开始计算',
  )
  if (!ok) return
  submitting.value = true
  const form = new FormData()
  form.append('sales', sales)
  form.append('delivery', delivery)
  try {
    task.value = await createTask(form, regionCode.value)
    startPolling()
  } catch (error) {
    notifyError(error)
  } finally {
    submitting.value = false
  }
}

function startPolling() {
  if (pollTimer) window.clearInterval(pollTimer)
  pollTimer = window.setInterval(refreshTask, 1200)
  refreshTask()
}

async function refreshTask() {
  if (!task.value) return
  try {
    task.value = await getTask(task.value.id)
    if (!isActive.value && pollTimer) {
      window.clearInterval(pollTimer)
      pollTimer = undefined
    }
  } catch (error) {
    notifyError(error)
  }
}

function reset() {
  salesFiles.value = []
  deliveryFiles.value = []
  task.value = null
}

// 任务在后台跑完就跳到「处理记录」——用户最关心的不是日志，而是结果在哪下载
watch(
  () => task.value?.status,
  (status, previous) => {
    if (status === 'completed' && previous && previous !== status) {
      notifySuccess('计算完成，结果已保存到「处理记录」')
    }
  },
)

// 日志新增时自动滚到底，不用手动拖
watch(
  () => task.value?.logs?.length,
  async () => {
    if (!logOpen.value.includes('logs')) return
    await nextTick()
    if (logBody.value) logBody.value.scrollTop = logBody.value.scrollHeight
  },
)

onBeforeUnmount(() => pollTimer && window.clearInterval(pollTimer))
</script>

<template>
  <el-alert
    v-if="regionOptionsLoaded && !regionCode"
    type="warning"
    :closable="false"
    show-icon
    title="当前公司没有可用于订单计算的区域"
    description="请管理员先在「区域设置」中创建区域、指定主区域并启用订单计算。"
    style="margin-bottom: 12px"
  />
  <CostRules mode="order" :region-code="regionCode" />

  <section class="section-band">
    <div class="section-heading">
      <div>
        <h2>创建计算任务</h2>
        <p>服务器库存表将自动参与匹配</p>
      </div>
      <el-button :icon="RefreshRight" @click="reset">重置</el-button>
    </div>

    <!-- 步骤引导：让「还差什么才能开始」一眼可见 -->
    <ol class="order-steps">
      <li class="order-step" :class="{ done: salesFiles.length > 0 }">
        <span class="order-step__index">{{ salesFiles.length ? '✓' : '1' }}</span>
        <span class="order-step__copy"><strong>上传销售订单</strong><small>Temu 导出的销售订单表</small></span>
      </li>
      <li class="order-step__line" aria-hidden="true" />
      <li class="order-step" :class="{ done: deliveryFiles.length > 0 }">
        <span class="order-step__index">{{ deliveryFiles.length ? '✓' : '2' }}</span>
        <span class="order-step__copy"><strong>上传派送订单</strong><small>物流或平台导出的派送表</small></span>
      </li>
      <li class="order-step__line" aria-hidden="true" />
      <li class="order-step" :class="{ done: task && task.status === 'completed' }">
        <span class="order-step__index">3</span>
        <span class="order-step__copy"><strong>开始计算</strong><small>后台排队执行</small></span>
      </li>
    </ol>

    <div class="upload-grid upload-grid--pair">
      <FileUploadCard
        v-model="salesFiles"
        step="01"
        title="销售订单"
        subtitle="由 Temu 平台导出的销售订单表"
        compact
        :disabled="submitting || !!isActive"
        @change="salesChanged"
      />
      <FileUploadCard
        v-model="deliveryFiles"
        step="02"
        title="派送订单"
        subtitle="由物流或 Temu 平台导出的派送订单表"
        compact
        :disabled="submitting || !!isActive"
        @change="deliveryChanged"
      />
    </div>

    <div class="action-row order-submit-row">
      <span v-if="!canSubmit" class="order-submit-hint">两个文件都上传后可开始计算</span>
      <span v-else-if="regionOptionsLoaded && !regionCode" class="order-submit-hint">请先在顶部选择业务区域</span>
      <span v-else class="order-submit-hint is-ready">已就绪，可以开始计算</span>
      <el-button type="primary" size="large" :disabled="!canSubmit || !!isActive || !regionCode" :loading="submitting" @click="submit">
        开始计算
      </el-button>
    </div>
  </section>

  <section v-if="task" class="section-band task-panel">
    <div class="section-heading">
      <div>
        <h2>任务进度</h2>
        <p>
          <el-tag size="small" effect="plain">{{ task.region_name }}</el-tag>
          <CopyableText :text="task.id" tooltip="点击复制任务ID" />
        </p>
      </div>
      <el-tag :type="task.status === 'completed' ? 'success' : task.status === 'failed' ? 'danger' : 'primary'">
        {{ task.message }}
      </el-tag>
    </div>
    <el-progress :percentage="task.progress" :status="task.status === 'failed' ? 'exception' : task.status === 'completed' ? 'success' : undefined" />

    <div v-if="task.stats.total !== undefined" class="metric-strip">
      <div><span>订单行</span><strong>{{ task.stats.total }}</strong></div>
      <div><span>已匹配</span><strong>{{ task.stats.matched }}</strong></div>
      <div><span>未匹配</span><strong>{{ task.stats.unmatched }}</strong></div>
      <div><span>缺价格 SKU</span><strong>{{ task.stats.missing_skus?.length || 0 }}</strong></div>
    </div>

    <el-collapse v-model="logOpen" class="task-log-collapse">
      <el-collapse-item name="logs">
        <template #title>
          <div class="task-log-title">
            <span class="task-log-label">执行日志</span>
            <span v-if="isActive" class="task-log-live">实时更新中</span>
            <span v-else class="task-log-count">{{ task.logs?.length || 0 }} 条</span>
          </div>
        </template>
        <div class="task-log-tools">
          <el-button text size="small" :icon="CopyDocument" @click="copyAllLogs">复制全部</el-button>
        </div>
        <div ref="logBody" class="task-log-body" aria-live="polite">
          <div v-for="(line, index) in task.logs" :key="`${index}-${line}`" class="task-log-row">
            <span class="task-log-index">{{ String(index + 1).padStart(2, '0') }}</span>
            <span>{{ line }}</span>
          </div>
          <div v-if="!task.logs?.length" class="task-log-empty">暂无日志</div>
        </div>
      </el-collapse-item>
    </el-collapse>

    <div v-if="task.download_ready" class="task-result-actions">
      <el-button type="success" :icon="Download" tag="a" :href="downloadUrl(task.id)">下载汇总表</el-button>
      <el-button plain @click="router.push('/tasks')">查看全部处理记录</el-button>
    </div>
  </section>
</template>

<style scoped>
/* 只有两个文件时用两列，别留一个空列把卡片挤窄 */
.upload-grid--pair { grid-template-columns: repeat(2, minmax(0, 1fr)); min-width: 0; gap: 14px; }
.order-steps {
  display: flex; align-items: center; gap: 12px; margin: 0 0 16px; padding: 13px 16px; list-style: none;
  background: var(--tb-color-surface-subtle, #f8fafc);
  border: 1px solid var(--tb-color-border, #e4e7ec);
  border-radius: var(--tb-radius-lg, 12px);
}
.order-step { display: flex; align-items: center; gap: 10px; min-width: 0; }
.order-step__index {
  width: 28px; height: 28px; display: grid; place-items: center; flex: 0 0 28px;
  color: var(--tb-color-text-muted, #667085); background: var(--tb-color-surface, #fff);
  border: 1px solid var(--tb-color-border-strong, #d0d5dd);
  border-radius: 50%; font-size: 12px; font-weight: 600;
  transition: color var(--tb-motion-base, 180ms) ease, background-color var(--tb-motion-base, 180ms) ease, border-color var(--tb-motion-base, 180ms) ease, box-shadow var(--tb-motion-base, 180ms) ease;
}
.order-step.done .order-step__index {
  color: #fff; background: var(--tb-color-success, #16855b); border-color: var(--tb-color-success, #16855b);
  box-shadow: 0 0 0 3px rgba(22, 133, 91, .12);
}
.order-step__copy { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.order-step__copy strong { font-size: 13px; color: var(--tb-color-text, #344054); font-weight: 600; }
.order-step.done .order-step__copy strong { color: var(--tb-color-text-strong, #101828); }
.order-step__copy small { font-size: 12px; color: var(--tb-color-text-placeholder, #98a2b3); white-space: nowrap; }
.order-step__line { flex: 1 1 auto; min-width: 18px; height: 1px; background: linear-gradient(90deg, var(--tb-color-border, #e4e7ec), var(--tb-color-border-subtle, #edf0f4)); }

.order-submit-row { align-items: center; justify-content: flex-end; gap: 12px; padding-top: 14px; border-top: 1px solid var(--tb-color-border-subtle, #edf0f4); }
.order-submit-hint { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: var(--tb-color-text-placeholder, #98a2b3); }
.order-submit-hint::before { width: 6px; height: 6px; content: ""; background: currentColor; border-radius: 50%; opacity: .7; }
.order-submit-hint.is-ready { color: var(--tb-color-success, #16855b); }

@media (max-width: 720px) {
  .order-steps { flex-direction: column; align-items: stretch; gap: 8px; }
  .order-step__line { width: 1px; height: 10px; min-width: 0; margin-left: 13px; flex: 0 0 10px; }
  .order-submit-row { flex-direction: column-reverse; align-items: stretch; }
  .order-submit-hint { justify-content: center; }
}

.task-log-collapse { margin-top: 18px; }
.task-log-title { display: flex; align-items: center; gap: 10px; }
.task-log-label { font-size: 13px; font-weight: 600; color: var(--text-regular); }
.task-log-live { font-size: 12px; color: var(--success); }
.task-log-count { font-size: 12px; color: var(--text-placeholder); }
.task-log-tools { display: flex; justify-content: flex-end; margin-bottom: 6px; }
.task-log-body {
  max-height: 220px; overflow-y: auto; padding: 12px 14px;
  background: #0f172a; border: 1px solid rgba(148, 163, 184, .18);
  border-radius: var(--tb-radius-md, 10px);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, .04);
  font: 12px/1.8 var(--tb-font-mono, Consolas, monospace);
}
.task-log-row { display: flex; gap: 10px; color: #d7dde7; }
.task-log-index { flex: 0 0 20px; color: #667085; user-select: none; }
.task-log-empty { color: #667085; }
.task-result-actions { margin-top: 18px; display: flex; flex-wrap: wrap; gap: 10px; }
</style>
