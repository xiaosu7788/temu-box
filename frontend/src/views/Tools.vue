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
    <div class="section-heading">
      <div>
        <h2>工具箱</h2>
        <p>常用的小工具集合；每个工具的参数由管理员在后台「工具管理」里维护</p>
      </div>
      <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
    </div>

    <div class="tools-toolbar">
      <div class="tools-tabs">
        <button
          v-for="tab in tabs"
          :key="tab.key"
          type="button"
          class="tools-tab"
          :class="{ on: activeCategory === tab.key }"
          @click="activeCategory = tab.key"
        >
          {{ tab.label }}
          <span class="tools-tab__count">{{ tab.count }}</span>
        </button>
      </div>
      <el-input
        v-model="keyword"
        :prefix-icon="Search"
        clearable
        placeholder="搜索工具…"
        class="tools-search"
      />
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
      <el-empty v-if="!loading && !filtered.length" description="没有匹配的工具" />
    </div>
  </section>
</template>

<style scoped>
.tools-page { display: flex; flex-direction: column; gap: 16px; }

.tools-toolbar { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.tools-tabs { display: flex; gap: 6px; flex-wrap: wrap; }
.tools-tab {
  display: inline-flex; align-items: center; gap: 6px;
  padding: 5px 12px; color: var(--text-regular); background: #fff;
  border: 1px solid var(--border); border-radius: 8px; font-size: 13px; cursor: pointer;
  transition: color .15s ease, border-color .15s ease, background .15s ease;
}
.tools-tab:hover { color: var(--primary); border-color: #c7d7f5; }
.tools-tab.on { color: var(--primary); background: #f2f7ff; border-color: #c7d7f5; font-weight: 600; }
.tools-tab__count { color: var(--text-muted); font-size: 12px; font-weight: 400; }
.tools-search { width: 240px; margin-left: auto; }

.tools-grid {
  display: grid; gap: 14px; grid-template-columns: repeat(auto-fill, minmax(250px, 1fr));
  min-height: 120px;
}
.tool-card {
  display: flex; flex-direction: column; align-items: flex-start; gap: 6px;
  padding: 18px; text-align: left; background: #fff;
  border: 1px solid var(--border); border-radius: 12px; cursor: pointer;
  transition: border-color .15s ease, box-shadow .15s ease, transform .15s ease;
}
.tool-card:hover { border-color: #c7d7f5; box-shadow: 0 6px 18px rgba(31, 78, 168, .08); transform: translateY(-1px); }
.tool-card__icon {
  display: inline-flex; align-items: center; justify-content: center;
  width: 40px; height: 40px; margin-bottom: 4px; color: var(--primary);
  background: #eef4ff; border-radius: 10px;
}
.tool-card__name { font-size: 15px; font-weight: 600; color: var(--text-strong); }
.tool-card__desc { font-size: 12px; line-height: 1.6; color: var(--text-muted); }
.tool-card__badge {
  margin-top: 6px; padding: 1px 7px; color: #8a4b00; background: #fff7e6;
  border: 1px solid #f5c77e; border-radius: 999px; font-size: 11px;
}
</style>