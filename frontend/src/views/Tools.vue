<script setup lang="ts">
/**
 * 工具箱：卡片墙 + 分类 + 搜索。
 *
 * 工具目录来自后端 `GET /api/tools`（静态目录 + 该公司参数版本），
 * 点卡片进 `/tools/:code` 详情页。以后加工具只改后端目录，这里不用动。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Box, Coin, Document, Grid, Money, Odometer, Refresh, Search, Setting, Star } from '@element-plus/icons-vue'
import { getTools } from '../api'
import type { ToolCard } from '../api'
import { notifyError } from '../feedback'
import { hasModule } from '../permissions'

const router = useRouter()
const loading = ref(false)
const tools = ref<ToolCard[]>([])
const categories = ref<string[]>([])
const activeCategory = ref('全部')
const keyword = ref('')

/** 后端只给图标名，这里做一层白名单映射，避免动态 import 整个图标库 */
const ICONS: Record<string, unknown> = { Money, Coin, Grid, Box, Setting, Document, Odometer, Star }

/** 只保留被开通的工具（工具级细分权限） */
const visibleTools = computed(() => tools.value.filter((tool) => !tool.module || hasModule(tool.module)))

const tabs = computed(() => {
  const items = [{ key: '全部', label: '全部', count: visibleTools.value.length }]
  for (const name of categories.value) {
    const count = visibleTools.value.filter((tool) => tool.category === name).length
    if (count) items.push({ key: name, label: name, count })
  }
  return items
})

const filtered = computed(() => {
  const text = keyword.value.trim().toLowerCase()
  return visibleTools.value.filter((tool) => {
    if (activeCategory.value !== '全部' && tool.category !== activeCategory.value) return false
    if (!text) return true
    const haystack = `${tool.name} ${tool.desc} ${tool.keywords || ''}`.toLowerCase()
    return haystack.includes(text)
  })
})

function iconOf(tool: ToolCard) {
  return ICONS[tool.icon] || Grid
}

function open(tool: ToolCard) {
  router.push(tool.path || `/tools/${tool.code}`)
}

function clearFilters() {
  keyword.value = ''
  activeCategory.value = '全部'
}

async function load() {
  loading.value = true
  try {
    const data = await getTools()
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
  <section class="section-band tools-page">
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
        <el-input
          v-model="keyword"
          :prefix-icon="Search"
          clearable
          placeholder="搜索工具…"
          class="tools-search"
        />
        <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
      </div>
    </div>

    <div v-loading="loading" class="tools-grid">
      <button
        v-for="tool in filtered"
        :key="tool.code"
        type="button"
        class="tool-card"
        @click="open(tool)"
      >
        <span class="tool-card__icon">
          <el-icon :size="22"><component :is="iconOf(tool)" /></el-icon>
        </span>
        <span class="tool-card__name">{{ tool.name }}</span>
        <span class="tool-card__desc">{{ tool.desc }}</span>
        <span v-if="tool.config_customized" class="tool-card__badge">已自定义参数 v{{ tool.config_version }}</span>
      </button>
      <el-empty v-if="!loading && !filtered.length" class="tools-empty" description="没有匹配的工具">
        <el-button v-if="keyword || activeCategory !== '全部'" @click="clearFilters">清除筛选</el-button>
      </el-empty>
    </div>
  </section>
</template>

<style scoped>
.tools-page { display: flex; flex-direction: column; gap: 16px; }

.tools-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.tools-tabs { display: flex; gap: 6px; flex-wrap: wrap; }
.tools-tab {
  display: inline-flex; align-items: center; gap: 6px;
  min-height: 32px; padding: 5px 12px;
  color: var(--tb-color-text, #344054); background: var(--tb-color-surface, #fff);
  border: 1px solid var(--tb-color-border, #e4e7ec); border-radius: var(--tb-radius-sm, 8px);
  font-size: 13px; font-weight: 500; cursor: pointer;
  transition: color var(--tb-motion-fast, 120ms) ease, border-color var(--tb-motion-fast, 120ms) ease, background-color var(--tb-motion-fast, 120ms) ease, box-shadow var(--tb-motion-fast, 120ms) ease;
}
.tools-tab:hover { color: var(--tb-color-primary, #2563eb); border-color: #c7d7f5; background: var(--tb-color-primary-softer, #f5f8ff); }
.tools-tab.on {
  color: var(--tb-color-primary, #2563eb); background: var(--tb-color-primary-soft, #eef4ff);
  border-color: rgba(37, 99, 235, .28); font-weight: 600;
  box-shadow: inset 0 0 0 1px rgba(37, 99, 235, .05);
}
.tools-tab:focus-visible { outline: 2px solid rgba(37, 99, 235, .3); outline-offset: 1px; }
.tools-tab__count { color: var(--tb-color-text-muted, #667085); font-size: 11px; font-weight: 500; font-variant-numeric: tabular-nums; }
.tools-tab.on .tools-tab__count { color: var(--tb-color-primary, #2563eb); }
.tools-toolbar__actions { display: flex; align-items: center; gap: 8px; margin-left: auto; min-width: 0; }
.tools-search { width: 240px; }

.tools-grid {
  display: grid; gap: 14px; grid-template-columns: repeat(auto-fill, minmax(250px, 1fr));
  min-height: 120px;
}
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
.tool-card:focus-visible { outline: 2px solid rgba(37, 99, 235, .32); outline-offset: 2px; }
.tool-card:active { transform: translateY(0); }
.tool-card__icon {
  display: inline-flex; align-items: center; justify-content: center;
  width: 42px; height: 42px; margin-bottom: 4px; color: var(--tb-color-primary, #2563eb);
  background: var(--tb-color-primary-soft, #eef4ff); border-radius: 11px;
  transition: transform var(--tb-motion-base, 180ms) var(--tb-ease-out, ease), background-color var(--tb-motion-fast, 120ms) ease;
}
.tool-card:hover .tool-card__icon { background: #e1ecff; transform: scale(1.04); }
.tool-card__name { font-size: 15px; font-weight: 600; color: var(--tb-color-text-strong, #101828); }
.tool-card__desc { font-size: 12px; line-height: 1.6; color: var(--tb-color-text-muted, #667085); }
.tool-card__badge {
  margin-top: 6px; padding: 2px 8px; color: #8a4b00; background: var(--tb-color-warning-soft, #fbf1e6);
  border: 1px solid rgba(217, 119, 6, .22); border-radius: var(--tb-radius-pill, 999px); font-size: 11px;
  font-weight: 500;
}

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
