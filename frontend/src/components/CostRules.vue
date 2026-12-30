<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { ArrowDown, ArrowUp, InfoFilled, Refresh, SetUp } from '@element-plus/icons-vue'
import { errorMessage, getSettings } from '../api'
import type { AppSettings } from '../types'

const props = defineProps<{ mode: 'order' | 'activity'; regionCode: string }>()
const settings = ref<AppSettings | null>(null)
const loading = ref(false)
const loadError = ref('')

// 读取并持久化用户的折叠状态；默认【收起】——首页优先露出操作区，规则按需展开
const STORAGE_KEY = 'temubox:cost_rules_collapsed'
const storedCollapsed = localStorage.getItem(STORAGE_KEY)
const collapsed = ref<boolean>(storedCollapsed === null ? true : storedCollapsed === 'true')

function toggleCollapse() {
  collapsed.value = !collapsed.value
  localStorage.setItem(STORAGE_KEY, String(collapsed.value))
}

const orderHeadcosts = computed(() => Object.entries(settings.value?.order.headcost || {}))
const activitySetPrices = computed(() => Object.entries(settings.value?.activity.set_prices || {})
  .sort(([left], [right]) => Number(left) - Number(right)))
const activityTiers = computed(() => [...(settings.value?.activity.single_tiers || [])]
  .sort((left, right) => left.min_price - right.min_price))
const isInventoryCost = computed(() => settings.value?.activity.pricing_mode === 'inventory_cost')
const costProfitRange = computed(() => {
  const min = Number(settings.value?.activity.cost_profit_percent_min || 0)
  const max = settings.value?.activity.cost_profit_percent_max
  if (max === null || max === undefined || Number(max) === min) return `${min.toFixed(2)}%`
  return `${min.toFixed(2)}% ~ ${Number(max).toFixed(2)}%`
})

function money(value: number | undefined) {
  return `¥${Number(value || 0).toFixed(2)}`
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    settings.value = await getSettings(props.regionCode)
  } catch (error) {
    loadError.value = errorMessage(error)
  } finally {
    loading.value = false
  }
}

watch(() => props.regionCode, (region) => { if (region) void load() })
onMounted(() => { if (props.regionCode) void load() })
</script>

<template>
  <section class="section-band calculation-rules-band" :class="{ 'is-collapsed': collapsed }">
    <!-- 折叠状态下的紧凑条 -->
    <div v-if="collapsed && settings" class="collapsed-bar">
      <div class="collapsed-left">
        <span class="collapsed-tag">
          <el-icon><SetUp /></el-icon>
          {{ props.mode === 'order' ? '成本规则' : '活动底价规则' }}
        </span>
        <div class="collapsed-summary">
          <template v-if="props.mode === 'order'">
            <span class="formula-chip">公式: 货值+头程+操作费+续件费+尾程-补贴</span>
            <span class="metric-chip">操作费 <strong>{{ money(settings.order.operation_fee) }}</strong></span>
            <span class="metric-chip">续件费 <strong>{{ money(settings.order.extra_item_fee) }}/件</strong></span>
            <span class="metric-chip">尾程 <strong>{{ money(settings.order.tail_fee) }}</strong></span>
          </template>
          <template v-else>
            <template v-if="isInventoryCost">
              <span class="formula-chip">公式: SKU成本价 ×（1 + 利润率）</span>
              <span class="metric-chip">利润率 <strong>{{ costProfitRange }}</strong></span>
            </template>
            <template v-else>
              <span class="formula-chip">公式: 货值+头程+操作费+匹配利润</span>
              <span class="metric-chip">头程 <strong>{{ money(settings.activity.headcost) }}</strong></span>
              <span class="metric-chip">操作费 <strong>{{ money(settings.activity.operation_fee) }}</strong></span>
              <span class="metric-chip">浮动上限 <strong>{{ money(settings.activity.uplift_limit) }}</strong></span>
            </template>
          </template>
        </div>
      </div>
      <el-button text size="small" type="primary" :icon="ArrowDown" @click="toggleCollapse">
        展开完整规则
      </el-button>
    </div>

    <!-- 展开状态或者加载/错误状态 -->
    <template v-else>
      <div class="section-heading">
        <div class="title-with-badge">
          <h2>{{ props.mode === 'order' ? '当前成本计算规则' : '当前活动价计算规则' }}</h2>
        </div>
        <div class="heading-actions">
          <el-button v-if="settings" text size="small" type="primary" :icon="ArrowUp" @click="toggleCollapse">
            收起规则
          </el-button>
        </div>
      </div>

      <el-skeleton v-if="loading && !settings" :rows="3" animated />
      <div v-else-if="loadError" class="rules-load-error">
        <span>{{ loadError }}</span>
        <el-button text type="primary" :icon="Refresh" :loading="loading" @click="load">重新加载</el-button>
      </div>

      <template v-else-if="settings && props.mode === 'order'">
        <div class="rule-formula">
          <div class="formula-title">
            <el-icon><InfoFilled /></el-icon>
            <span>成本计算公式</span>
          </div>
          <strong>货值 + 头程 + 操作费 + 续件费 + 尾程 - 运费补贴</strong>
          <small>多件商品按数量累加货值和头程；续件费 = (总件数 - 1) × 续件单价；命中头程减半名单时，该 SKU 头程按 50% 计算。</small>
        </div>
        <div class="rule-groups">
          <div class="rule-group">
            <h3>订单费用标准</h3>
            <dl class="rule-values">
              <div><dt>操作费</dt><dd>{{ money(settings.order.operation_fee) }}</dd></div>
              <div><dt>续件费</dt><dd>{{ money(settings.order.extra_item_fee) }} / 件</dd></div>
              <div><dt>尾程</dt><dd>{{ money(settings.order.tail_fee) }}</dd></div>
              <div><dt>运费补贴</dt><dd>-{{ money(settings.order.shipping_subsidy) }}</dd></div>
            </dl>
          </div>
          <div class="rule-group">
            <h3>头程费用参数</h3>
            <dl class="rule-values rule-values--headcost">
              <div v-for="([type, value]) in orderHeadcosts" :key="type"><dt>{{ type }}</dt><dd>{{ money(value) }}</dd></div>
            </dl>
          </div>
        </div>
      </template>

      <template v-else-if="settings && isInventoryCost">
        <div class="rule-formula">
          <div class="formula-title">
            <el-icon><InfoFilled /></el-icon>
            <span>SKU成本活动价公式</span>
          </div>
          <strong>SKU成本价 ×（1 + 利润率）</strong>
          <small>德国、英国取「SKU基础信息表」对应成本；其他欧盟站点按德国成本加泛欧计算器“价差 RMB”计算。申报价低于最低利润价时删除整行；申报价在利润率区间内保持不变；高于最高利润价时调整到区间内。指定 SKU货号 的利润率优先于全局利润率。</small>
        </div>
        <div class="rule-groups rule-groups--activity">
          <div class="rule-group">
            <h3>利润率条件</h3>
            <dl class="rule-values">
              <div><dt>最低利润率</dt><dd>{{ Number(settings.activity.cost_profit_percent_min || 0).toFixed(2) }}%</dd></div>
              <div v-if="settings.activity.cost_profit_percent_max !== null && settings.activity.cost_profit_percent_max !== undefined">
                <dt>最高利润率</dt><dd>{{ Number(settings.activity.cost_profit_percent_max).toFixed(2) }}%</dd>
              </div>
            </dl>
          </div>
          <div class="rule-group">
            <h3>成本来源</h3>
            <dl class="rule-values">
              <div><dt>德国站</dt><dd>德国海外仓成本</dd></div>
              <div><dt>英国站</dt><dd>英国海外仓成本</dd></div>
              <div><dt>其他欧盟站点</dt><dd>德国成本 + 泛欧价差</dd></div>
            </dl>
          </div>
        </div>
      </template>

      <template v-else-if="settings">
        <div class="rule-formula">
          <div class="formula-title">
            <el-icon><InfoFilled /></el-icon>
            <span>单品活动底价公式</span>
          </div>
          <strong>货值 + 头程 + 操作费 + 匹配利润</strong>
          <small>参考价低于底价时删除该行；等于底价时保留；高于底价时，在底价以上随机浮动且不超过当前浮动上限和参考价，保留两位小数。多件套直接使用对应活动价。</small>
        </div>
        <div class="rule-groups rule-groups--activity">
          <div class="rule-group">
            <h3>单品费用</h3>
            <dl class="rule-values">
              <div><dt>头程</dt><dd>{{ money(settings.activity.headcost) }}</dd></div>
              <div><dt>操作费</dt><dd>{{ money(settings.activity.operation_fee) }}</dd></div>
              <div><dt>默认浮动上限</dt><dd>{{ money(settings.activity.uplift_limit) }}</dd></div>
            </dl>
          </div>
          <div v-if="activitySetPrices.length" class="rule-group">
            <h3>多件套活动价</h3>
            <dl class="rule-values rule-values--sets">
              <div v-for="([pieces, value]) in activitySetPrices" :key="pieces"><dt>{{ pieces }}件套</dt><dd>{{ money(value) }}</dd></div>
            </dl>
          </div>
          <div class="rule-group">
            <h3>单品利润条件</h3>
            <dl class="rule-values">
              <div v-for="tier in activityTiers" :key="`${tier.min_price}-${tier.profit}`"><dt>货值 ≥ {{ money(tier.min_price) }}</dt><dd>利润 +{{ money(tier.profit) }}</dd></div>
            </dl>
          </div>
        </div>
      </template>
    </template>
  </section>
</template>

<style scoped>
.calculation-rules-band {
  transition: border-color var(--tb-motion-base, 180ms) ease, box-shadow var(--tb-motion-base, 180ms) ease;
}

.calculation-rules-band.is-collapsed {
  padding-block: 12px;
}

.title-with-badge {
  display: flex;
  align-items: baseline;
  gap: 10px;
}

.heading-actions {
  display: flex;
  align-items: center;
}

/* 折叠条样式 */
.collapsed-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}

.collapsed-left {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
  flex: 1 1 auto;
  flex-wrap: wrap;
}

.collapsed-tag {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 8px;
  background: var(--tb-color-primary-soft, #eef4ff);
  color: var(--tb-color-primary, #2563eb);
  font-size: 12px;
  font-weight: 600;
  border: 1px solid rgba(37, 99, 235, .1);
  border-radius: 6px;
}

.collapsed-summary {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  font-size: 12px;
}

.formula-chip {
  color: var(--tb-color-text-muted, #667085);
  background: var(--tb-color-surface-subtle, #f8fafc);
  padding: 3px 8px;
  border: 1px solid var(--tb-color-border, #e4e7ec);
  border-radius: 6px;
}

.metric-chip {
  color: var(--tb-color-text, #344054);
}

.metric-chip strong {
  color: var(--tb-color-text-strong, #101828);
  font-variant-numeric: tabular-nums;
}

.formula-title {
  display: flex;
  align-items: center;
  gap: 5px;
  color: var(--tb-color-primary, #2563eb);
  font-size: 12px;
  font-weight: 600;
}
</style>
