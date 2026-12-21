<script setup lang="ts">
/**
 * 工具详情页：按 `:code` 渲染对应工具主体。
 *
 * 工具主体按 code 登记在这里，详情页共用同一条路由。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ArrowLeft } from '@element-plus/icons-vue'
import { getToolDetail } from '../api'
import type { ToolCard } from '../api'
import { notifyError } from '../feedback'
import { hasModule } from '../permissions'
import EuPricingCalculator from '../components/tools/EuPricingCalculator.vue'
import PdfTools from '../components/tools/PdfTools.vue'

const route = useRoute()
const router = useRouter()
const loading = ref(false)
const tool = ref<ToolCard | null>(null)
const meta = ref<{ version: number; customized: boolean; updated_at: string | null } | null>(null)

const code = computed(() => String(route.params.code || ''))

/** 工具 code → 主体组件。加新工具只改这里。 */
const BODIES: Record<string, unknown> = {
  'eu-pricing': EuPricingCalculator,
  'pdf-tools': PdfTools,
}
const body = computed(() => BODIES[code.value] || null)
/** 工具级细分权限：没开通就不渲染主体 */
const allowed = computed(() => !tool.value?.module || hasModule(tool.value.module))

async function load() {
  if (!code.value) return
  loading.value = true
  tool.value = null
  try {
    const data = await getToolDetail(code.value)
    tool.value = data.tool
    meta.value = data.meta
  } catch (error) {
    notifyError(error)
  } finally {
    loading.value = false
  }
}

watch(code, () => void load())
onMounted(load)
</script>

<template>
  <section v-loading="loading" class="section-band tool-detail">
    <div class="section-heading">
      <div class="tool-detail__head">
        <el-button :icon="ArrowLeft" text @click="router.push('/tools')">返回工具箱</el-button>
        <h2>{{ tool?.name || '工具' }}</h2>
        <p>{{ tool?.desc }}</p>
      </div>
      <span v-if="tool?.has_config && meta" class="tool-detail__meta">
        {{ meta.customized ? `参数已自定义（v${meta.version}）` : '使用默认参数' }}
      </span>
    </div>

    <component :is="body" v-if="body && allowed" />
    <el-empty v-else-if="!loading && !allowed" description="没有这个工具的权限，请联系管理员开通" />
    <el-empty v-else-if="!loading" description="该工具还没有做详情页" />
  </section>
</template>

<style scoped>
.tool-detail { display: flex; flex-direction: column; gap: 16px; }
.tool-detail__head { display: flex; flex-direction: column; gap: 2px; align-items: flex-start; }
.tool-detail__head h2 { margin: 4px 0 0; }
.tool-detail__meta { font-size: 12px; color: var(--text-muted); }
</style>
