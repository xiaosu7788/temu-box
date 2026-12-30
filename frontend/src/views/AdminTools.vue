<script setup lang="ts">
/**
 * 工具管理（列表页）：展示工具卡片，可直接编辑公司自定义标题，点卡片进入参数页。
 *
 * 列表页负责「有哪些工具、标题是什么、哪个能配参数」，
 * 参数编辑放在 `/admin/tools/:code`，职责分明。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Box, Coin, Document, EditPen, Grid, Money, Odometer, Refresh, Search, Setting, Star } from '@element-plus/icons-vue'
import { getAdminTools, resetAdminToolTitle, updateAdminToolTitle } from '../api'
import type { ToolCard } from '../api'
import { confirmAction, notifyError, notifySuccess } from '../feedback'

const router = useRouter()
const loading = ref(false)
const tools = ref<ToolCard[]>([])
const categories = ref<string[]>([])
const activeCategory = ref('全部')
const keyword = ref('')
const titleDialogVisible = ref(false)
const titleEditingTool = ref<ToolCard | null>(null)
const titleDraft = ref('')
const titleSaving = ref(false)
const titleResetting = ref(false)

const ICONS: Record<string, unknown> = { Money, Coin, Grid, Box, Setting, Document, Odometer, Star }

const tabs = computed(() => {
  const items = [{ key: '全部', label: '全部', count: tools.value.length }]
  for (const name of categories.value) {
    const count = tools.value.filter((tool) => tool.category === name).length
    if (count) items.push({ key: name, label: name, count })
  }
  return items
})

const filtered = computed(() => {
  const text = keyword.value.trim().toLowerCase()
  return tools.value.filter((tool) => {
    if (activeCategory.value !== '全部' && tool.category !== activeCategory.value) return false
    if (!text) return true
    return `${tool.name} ${tool.desc} ${tool.keywords || ''}`.toLowerCase().includes(text)
  })
})

function iconOf(tool: ToolCard) {
  return ICONS[tool.icon] || Grid
}

function open(tool: ToolCard) {
  router.push(`/admin/tools/${tool.code}`)
}

function clearFilters() {
  keyword.value = ''
  activeCategory.value = '全部'
}

function replaceTool(updated: ToolCard) {
  tools.value = tools.value.map((tool) => tool.code === updated.code ? updated : tool)
}

function openTitleEditor(tool: ToolCard) {
  titleEditingTool.value = tool
  titleDraft.value = tool.name
  titleDialogVisible.value = true
}

async function saveToolTitle() {
  const tool = titleEditingTool.value
  const name = titleDraft.value.trim()
  if (!tool || !name || titleSaving.value) return
  titleSaving.value = true
  try {
    const result = await updateAdminToolTitle(tool.code, name)
    replaceTool(result.tool)
    titleEditingTool.value = result.tool
    titleDialogVisible.value = false
    notifySuccess('工具标题已保存，该公司用户端会同步显示')
  } catch (error) {
    notifyError(error)
  } finally {
    titleSaving.value = false
  }
}

async function resetToolTitle() {
  const tool = titleEditingTool.value
  if (!tool || titleResetting.value) return
  if (!await confirmAction(`恢复「${tool.default_name || tool.name}」为默认标题？`, '恢复默认标题')) return
  titleResetting.value = true
  try {
    const result = await resetAdminToolTitle(tool.code)
    replaceTool(result.tool)
    titleEditingTool.value = result.tool
    titleDialogVisible.value = false
    notifySuccess('已恢复默认标题，用户端会同步更新')
  } catch (error) {
    notifyError(error)
  } finally {
    titleResetting.value = false
  }
}

async function load() {
  loading.value = true
  try {
    const data = await getAdminTools()
    tools.value = data.items
    categories.value = [...new Set(data.items.map((tool) => tool.category))].sort()
  } catch (error) {
    notifyError(error)
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="admin-page">
    <div class="tools-toolbar">
      <div class="tools-tabs">
        <button
          v-for="tab in tabs"
          :key="tab.key"
          type="button"
          class="tools-tab"
          :class="{ on: activeCategory === tab.key }"
          :aria-pressed="activeCategory === tab.key"
          @click="activeCategory = tab.key"
        >
          {{ tab.label }}
          <span class="tools-tab__count">{{ tab.count }}</span>
        </button>
      </div>
      <div class="tools-toolbar__actions">
        <el-input v-model="keyword" :prefix-icon="Search" clearable placeholder="搜索工具…" class="tools-search" />
        <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
      </div>
    </div>

    <div v-loading="loading" class="tools-grid">
      <article
        v-for="tool in filtered"
        :key="tool.code"
        class="tool-card"
        role="button"
        tabindex="0"
        @click="open(tool)"
        @keydown.enter="open(tool)"
        @keydown.space.prevent="open(tool)"
      >
        <div class="tool-card__header">
          <span class="tool-card__icon">
            <el-icon :size="22"><component :is="iconOf(tool)" /></el-icon>
          </span>
          <el-button link size="small" :icon="EditPen" aria-label="编辑工具标题" @click.stop="openTitleEditor(tool)" @keydown.stop>编辑</el-button>
        </div>
        <span class="tool-card__title-row">
          <span class="tool-card__name">{{ tool.name }}</span>
          <small v-if="tool.title_customized" class="tool-card__title-custom">已自定义</small>
        </span>
        <span class="tool-card__desc">{{ tool.desc }}</span>
        <span class="tool-card__foot">
          <span v-if="tool.has_config" class="tool-card__badge" :class="{ custom: tool.config_customized }">
            {{ tool.config_customized ? `已自定义 v${tool.config_version}` : '默认参数' }}
          </span>
          <span v-else class="tool-card__badge">{{ tool.has_runtime_settings ? '全局设置' : '无参数' }}</span>
          <span class="tool-card__action">{{ tool.has_config || tool.has_runtime_settings ? '配置参数 →' : '查看 →' }}</span>
        </span>
      </article>
      <el-empty v-if="!loading && !filtered.length" class="tools-empty" description="没有匹配的工具">
        <el-button v-if="keyword || activeCategory !== '全部'" @click="clearFilters">清除筛选</el-button>
      </el-empty>
    </div>

    <el-dialog v-model="titleDialogVisible" title="编辑工具标题" width="min(480px, 94vw)" :close-on-click-modal="false">
      <el-form label-position="top" @submit.prevent="saveToolTitle">
        <el-form-item label="工具卡片标题">
          <el-input v-model="titleDraft" maxlength="40" show-word-limit clearable placeholder="请输入工具标题" @keyup.enter="saveToolTitle" />
        </el-form-item>
      </el-form>
      <p class="title-edit-help">保存后，该公司所有用户看到的工具卡片和工具详情标题都会同步更新。默认标题：{{ titleEditingTool?.default_name || titleEditingTool?.name }}</p>
      <template #footer>
        <el-button v-if="titleEditingTool?.title_customized" type="warning" plain :loading="titleResetting" :disabled="titleSaving" @click="resetToolTitle">恢复默认标题</el-button>
        <el-button @click="titleDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="titleSaving" :disabled="!titleDraft.trim() || titleResetting" @click="saveToolTitle">保存标题</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.tools-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; margin-bottom: 14px; }
.tools-tabs { display: flex; gap: 6px; flex-wrap: wrap; }
.tools-tab {
  display: inline-flex; align-items: center; gap: 6px;
  min-height: 32px; padding: 5px 12px; color: var(--tb-color-text, #344054); background: var(--tb-color-surface, #fff);
  border: 1px solid var(--tb-color-border, #e4e7ec); border-radius: var(--tb-radius-sm, 8px);
  font-size: 13px; font-weight: 500; cursor: pointer;
  transition: color var(--tb-motion-fast, 120ms) ease, border-color var(--tb-motion-fast, 120ms) ease, background-color var(--tb-motion-fast, 120ms) ease, box-shadow var(--tb-motion-fast, 120ms) ease;
}
.tools-tab:hover { color: var(--tb-color-primary, #2563eb); border-color: #c7d7f5; background: var(--tb-color-primary-softer, #f5f8ff); }
.tools-tab.on { color: var(--tb-color-primary, #2563eb); background: var(--tb-color-primary-soft, #eef4ff); border-color: rgba(37, 99, 235, .28); font-weight: 600; }
.tools-tab:focus-visible { outline: 2px solid rgba(37, 99, 235, .3); outline-offset: 1px; }
.tools-tab__count { color: var(--tb-color-text-muted, #667085); font-size: 11px; font-weight: 500; font-variant-numeric: tabular-nums; }
.tools-tab.on .tools-tab__count { color: var(--tb-color-primary, #2563eb); }
.tools-toolbar__actions { display: flex; align-items: center; gap: 8px; margin-left: auto; min-width: 0; }
.tools-search { width: 240px; }

.tools-grid { display: grid; gap: 14px; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); }
.tools-empty { grid-column: 1 / -1; }
.tool-card {
  display: flex; flex-direction: column; align-items: flex-start; gap: 6px;
  padding: 18px; text-align: left; background: var(--tb-color-surface, #fff);
  border: 1px solid var(--tb-color-border, #e4e7ec); border-radius: var(--tb-radius-lg, 12px);
  box-shadow: var(--tb-shadow-xs, 0 1px 2px rgba(16, 24, 40, .05));
  cursor: pointer;
  transition: border-color var(--tb-motion-fast, 120ms) ease, box-shadow var(--tb-motion-base, 180ms) ease, transform var(--tb-motion-base, 180ms) var(--tb-ease-out, ease);
}
.tool-card:hover { border-color: rgba(37, 99, 235, .28); box-shadow: var(--tb-shadow-md, 0 8px 24px rgba(16, 24, 40, .08)); transform: translateY(-2px); }
.tool-card:focus-visible { outline: 2px solid color-mix(in srgb, var(--primary) 45%, transparent); outline-offset: 2px; }
.tool-card__header { display: flex; align-items: flex-start; justify-content: space-between; width: 100%; }
.tool-card__header .el-button { color: var(--text-muted); }
.tool-card__icon {
  display: inline-flex; align-items: center; justify-content: center;
  width: 42px; height: 42px; color: var(--tb-color-primary, #2563eb);
  background: var(--tb-color-primary-soft, #eef4ff); border-radius: 11px;
  transition: transform var(--tb-motion-base, 180ms) var(--tb-ease-out, ease), background-color var(--tb-motion-fast, 120ms) ease;
}
.tool-card:hover .tool-card__icon { background: #e1ecff; transform: scale(1.04); }
.tool-card__title-row { display: flex; align-items: center; gap: 7px; min-width: 0; }
.tool-card__name { font-size: 15px; font-weight: 600; color: var(--tb-color-text-strong, #101828); }
.tool-card__title-custom { padding: 2px 7px; color: #8a4b00; background: var(--tb-color-warning-soft, #fbf1e6); border: 1px solid rgba(217, 119, 6, .22); border-radius: var(--tb-radius-pill, 999px); font-size: 10px; font-weight: 500; }
.tool-card__desc { font-size: 12px; line-height: 1.6; color: var(--tb-color-text-muted, #667085); }
.tool-card__foot { display: flex; align-items: center; justify-content: space-between; width: 100%; margin-top: 8px; }
.tool-card__badge {
  padding: 2px 8px; color: var(--tb-color-text-muted, #667085); background: var(--tb-color-surface-subtle, #f8fafc);
  border: 1px solid var(--tb-color-border, #e4e7ec); border-radius: var(--tb-radius-pill, 999px); font-size: 11px;
}
.tool-card__badge.custom { color: #8a4b00; background: var(--tb-color-warning-soft, #fbf1e6); border-color: rgba(217, 119, 6, .22); }
.tool-card__action { font-size: 12px; font-weight: 500; color: var(--tb-color-primary, #2563eb); }
.title-edit-help { margin: 2px 0 0; padding: 10px 12px; color: var(--text-muted); background: var(--surface-subtle); border-radius: 8px; font-size: 12px; line-height: 1.6; }

@media (max-width: 720px) {
  .tools-toolbar { align-items: stretch; flex-direction: column; }
  .tools-toolbar__actions { width: 100%; margin-left: 0; }
  .tools-search { flex: 1; width: auto; }
}

@media (prefers-reduced-motion: reduce) {
  .tool-card,
  .tool-card__icon,
  .tools-tab { transition: none !important; }
}
</style>
