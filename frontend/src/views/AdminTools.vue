<script setup lang="ts">
/**
 * 工具管理（列表页）：与用户端一样先展示工具卡片，点卡片再进参数页。
 *
 * 这样以后工具变多时，列表页只负责「有哪些工具、哪个能配参数」，
 * 参数编辑放在 `/admin/tools/:code`，职责分明。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Box, Coin, Document, Grid, Money, Odometer, Refresh, Search, Setting, Star } from '@element-plus/icons-vue'
import { getAdminTools } from '../api'
import type { ToolCard } from '../api'
import { notifyError } from '../feedback'
import AdminPageHeader from '../components/AdminPageHeader.vue'

const router = useRouter()
const loading = ref(false)
const tools = ref<ToolCard[]>([])
const categories = ref<string[]>([])
const activeCategory = ref('全部')
const keyword = ref('')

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
    <AdminPageHeader
      title="工具管理"
      description="工具箱里各工具的参数。点卡片进去编辑；参数按公司隔离，切到哪家公司改的就是那家。"
    >
      <template #actions>
        <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
      </template>
    </AdminPageHeader>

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
      <el-input v-model="keyword" :prefix-icon="Search" clearable placeholder="搜索工具…" class="tools-search" />
    </div>

    <div v-loading="loading" class="tools-grid">
      <button v-for="tool in filtered" :key="tool.code" type="button" class="tool-card" @click="open(tool)">
        <span class="tool-card__icon">
          <el-icon :size="22"><component :is="iconOf(tool)" /></el-icon>
        </span>
        <span class="tool-card__name">{{ tool.name }}</span>
        <span class="tool-card__desc">{{ tool.desc }}</span>
        <span class="tool-card__foot">
          <span v-if="tool.has_config" class="tool-card__badge" :class="{ custom: tool.config_customized }">
            {{ tool.config_customized ? `已自定义 v${tool.config_version}` : '默认参数' }}
          </span>
          <span v-else class="tool-card__badge">无参数</span>
          <span class="tool-card__action">{{ tool.has_config ? '配置参数 →' : '查看 →' }}</span>
        </span>
      </button>
      <el-empty v-if="!loading && !filtered.length" description="没有匹配的工具" />
    </div>
  </div>
</template>

<style scoped>
.tools-toolbar { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 14px; }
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

.tools-grid { display: grid; gap: 14px; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); }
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
.tool-card__foot { display: flex; align-items: center; justify-content: space-between; width: 100%; margin-top: 8px; }
.tool-card__badge {
  padding: 1px 7px; color: var(--text-muted); background: #f2f4f8;
  border: 1px solid var(--border); border-radius: 999px; font-size: 11px;
}
.tool-card__badge.custom { color: #8a4b00; background: #fff7e6; border-color: #f5c77e; }
.tool-card__action { font-size: 12px; color: var(--primary); }
</style>