<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Delete, Plus, Refresh, Select } from '@element-plus/icons-vue'
import { errorMessage, getAdminRegions, getAdminSettings, saveAdminSettings } from '../api'
import { confirmAction, notifyError, notifySuccess } from '../feedback'
import type { ActivityIdType, AppSettings, RegionSummary } from '../types'
import AdminPageHeader from '../components/AdminPageHeader.vue'

const router = useRouter()
const loading = ref(false)
const saving = ref(false)
const loaded = ref(false)
const loadError = ref('')
/** 加载失败是因为缺配置时，给出该去哪一页补齐 */
const emptyTarget = ref<'' | 'regions'>('')
const regions = ref<RegionSummary[]>([])
const regionCode = ref('')
const selectedRegion = computed(() => regions.value.find((item) => item.code === regionCode.value) || null)
const regionSupports = (module: 'orders' | 'activities') => !selectedRegion.value?.enabled_modules || selectedRegion.value.enabled_modules.includes(module)
const settings = reactive<AppSettings>({
  order: {
    headcost: { '单品': 5, '4件套': 5, '5件套': 5, '6件套': 5, '8件套': 10, '10件套': 10, '12件套': 15 },
    operation_fee: 7,
    extra_item_fee: 2,
    tail_fee: 0,
    shipping_subsidy: 0,
  },
  activity: {
    headcost: 5,
    operation_fee: 7,
    uplift_limit: 1,
    set_prices: { '4': 42, '5': 45, '6': 48, '8': 71, '10': 75, '12': 92 },
    single_tiers: [{ min_price: 0, profit: 0 }],
    id_profit_rules: [],
    cost_profit_percent_min: 30,
    cost_profit_percent_max: null,
    pricing_mode: 'standard',
    default_skc_rules: {
      set_keywords: [],
      set_mappings: [],
      single_rules: [{ mode: 'last_segment', delimiter: '-' }],
    },
  },
})
const baseline = ref('')
const lastScope = ref({ region: '' })
/** 保存按钮必须反映「有没有改动」：原来一直亮着，管理员不知道自己改没改过 */
const dirty = computed(() => loaded.value && JSON.stringify(settings) !== baseline.value)
const costProfitValid = computed(() => settings.activity.pricing_mode !== 'inventory_cost' || (
  Number.isFinite(settings.activity.cost_profit_percent_min)
  && settings.activity.cost_profit_percent_min >= 0
  && (
    settings.activity.cost_profit_percent_max === null
    || (
      Number.isFinite(settings.activity.cost_profit_percent_max)
      && settings.activity.cost_profit_percent_max >= settings.activity.cost_profit_percent_min
    )
  )
))

const orderTypes = computed(() => Object.keys(settings.order.headcost))
const setTypes = computed(() => Object.keys(settings.activity.set_prices).sort((left, right) => Number(left) - Number(right)))
const idRuleTypes: ActivityIdType[] = ['SPU', 'SKC', 'SKU']

async function load() {
  loading.value = true
  loadError.value = ''
  emptyTarget.value = ''
  loaded.value = false
  try {
    Object.assign(settings, await getAdminSettings(regionCode.value))
    if (settings.activity.pricing_mode === 'inventory_cost') {
      settings.activity.id_profit_rules = settings.activity.id_profit_rules.map((rule) => ({
        ...rule,
        id_type: 'SKU',
      }))
    }
    baseline.value = JSON.stringify(settings)
    lastScope.value = { region: regionCode.value }
    loaded.value = true
  } catch (error) {
    loadError.value = errorMessage(error)
  } finally {
    loading.value = false
  }
}

async function save() {
  if (!costProfitValid.value) {
    notifyError('最高利润率不能小于最低利润率')
    return
  }
  saving.value = true
  try {
    Object.assign(settings, await saveAdminSettings(settings, regionCode.value))
    baseline.value = JSON.stringify(settings)
    notifySuccess('成本参数已保存')
  } catch (error) {
    notifyError(error)
  } finally {
    saving.value = false
  }
}

function addTier() {
  settings.activity.single_tiers.push({ min_price: 0, profit: 0 })
}

function removeTier(index: number) {
  if (settings.activity.single_tiers.length > 1) settings.activity.single_tiers.splice(index, 1)
}

function addIdProfitRule() {
  settings.activity.id_profit_rules.push({
    id_type: 'SKU',
    id: '',
    profit: settings.activity.pricing_mode === 'inventory_cost' ? settings.activity.cost_profit_percent_min : 0,
  })
}

function removeIdProfitRule(index: number) {
  settings.activity.id_profit_rules.splice(index, 1)
}

/** 切换区域会重新加载公司参数；未保存的修改需要显式确认。 */
async function onScopeChange() {
  const next = { region: regionCode.value }
  if (dirty.value && !await confirmAction('当前参数有未保存的修改，切换区域后会丢失。确定切换吗？', '未保存的修改')) {
    regionCode.value = lastScope.value.region
    return
  }
  lastScope.value = next
  await load()
}

async function bootstrap() {
  loadError.value = ''
  emptyTarget.value = ''
  try {
    regions.value = await getAdminRegions()
    regionCode.value = (regions.value.find((item) => item.is_default) || regions.value[0])?.code || ''
    if (!regions.value.length) {
      loadError.value = '这家公司还没有区域，请先在「区域设置」新增区域。'
      emptyTarget.value = 'regions'
      return
    }
    await load()
  } catch (error) {
    loadError.value = errorMessage(error)
  }
}

onMounted(bootstrap)
</script>

<template>
  <div class="admin-page admin-settings-page">
    <section class="section-band">
      <AdminPageHeader title="成本参数" description="参数保存后，后续新任务立即生效">
        <template #actions>
          <el-select v-model="regionCode" class="admin-region-select" placeholder="选择区域" @change="onScopeChange">
            <el-option v-for="region in regions" :key="region.code" :label="region.name" :value="region.code" />
          </el-select>
          <el-button :icon="Refresh" :loading="loading" @click="onScopeChange">刷新</el-button>
          <el-tag v-if="dirty" type="warning" size="small" effect="plain">有未保存修改</el-tag>
          <el-button type="primary" :icon="Select" :loading="saving" :disabled="!loaded || !dirty || !costProfitValid" @click="save">保存全部参数</el-button>
        </template>
      </AdminPageHeader>

      <el-skeleton v-if="!loaded && !loadError" :rows="8" animated />
      <div v-else-if="loadError" class="settings-load-error">
        <p>{{ loadError }}</p>
        <div class="settings-load-error__actions">
          <el-button
            v-if="emptyTarget === 'regions'"
            type="primary"
            @click="router.push('/admin/regions')"
          >去区域设置</el-button>
          <el-button :icon="Refresh" :loading="loading" @click="bootstrap()">重新加载</el-button>
        </div>
      </div>
      <el-tabs v-else type="border-card" class="settings-tabs">
        <el-tab-pane v-if="regionSupports('orders')" label="订单计算">
          <div class="settings-category-grid">
            <div class="settings-category"><h3>头程设置</h3><div class="settings-form-grid"><label v-for="type in orderTypes" :key="type">{{ type }}头程<el-input-number v-model="settings.order.headcost[type]" :min="0" :precision="2" controls-position="right" /></label></div></div>
            <div class="settings-category"><h3>基础费用</h3><div class="settings-form-grid"><label>操作费<el-input-number v-model="settings.order.operation_fee" :min="0" :precision="2" controls-position="right" /></label><label>续件费<el-input-number v-model="settings.order.extra_item_fee" :min="0" :precision="2" controls-position="right" /></label><label>尾程<el-input-number v-model="settings.order.tail_fee" :min="0" :precision="2" controls-position="right" /></label><label>运费补贴<el-input-number v-model="settings.order.shipping_subsidy" :min="0" :precision="2" controls-position="right" /></label></div><p class="settings-note">尾程计入成本，运费补贴从最终成本中扣减。</p></div>
          </div>
        </el-tab-pane>
        <el-tab-pane v-if="regionSupports('activities')" label="批量报名活动">
          <div v-if="settings.activity.pricing_mode === 'inventory_cost'" class="settings-category settings-category--wide">
            <h3>SKU成本利润率条件</h3>
            <p class="settings-note">按飞书「SKU基础信息表」成本计算活动价：德国、英国取对应海外仓成本，其他欧盟站点取德国成本加泛欧计算器价差。</p>
            <div class="tier-row">
              <span>最低利润率</span>
              <el-input-number v-model="settings.activity.cost_profit_percent_min" :min="0" :max="1000" :precision="2" controls-position="right" />
              <span>%</span>
              <span class="tier-hint">只填这一项时，按成本价 ×（1 + 最低利润率）计算</span>
            </div>
            <div class="tier-row">
              <span>最高利润率</span>
              <el-input-number
                :model-value="settings.activity.cost_profit_percent_max ?? undefined"
                :min="settings.activity.cost_profit_percent_min"
                :max="1000"
                :precision="2"
                controls-position="right"
                placeholder="留空"
                @update:model-value="(value: number | undefined) => settings.activity.cost_profit_percent_max = value ?? null"
              />
              <span>%</span>
              <span class="tier-hint">填写后，最终活动价在最低与最高利润率之间随机取值；申报价低于最低利润价的整行删除</span>
            </div>
          </div>
          <div v-if="settings.activity.pricing_mode === 'inventory_cost'" class="settings-category settings-category--wide">
            <h3>指定 SKU 利润率条件</h3>
            <p class="settings-note">按报名表里的 SKU货号 精确匹配；命中后该 SKU 使用这里指定的利润率覆盖全局利润率。</p>
            <div v-for="(rule, index) in settings.activity.id_profit_rules" :key="index" class="tier-row admin-id-profit-row admin-id-profit-row--sku">
              <span>SKU货号</span>
              <el-input v-model="rule.id" placeholder="输入 SKU货号" maxlength="120" />
              <span>利润率</span>
              <el-input-number v-model="rule.profit" :min="0" :max="1000" :precision="2" controls-position="right" />
              <span>%</span>
              <el-button circle text type="danger" :icon="Delete" @click="removeIdProfitRule(index)" />
            </div>
            <el-empty v-if="!settings.activity.id_profit_rules.length" :image-size="42" description="暂无指定 SKU 利润率条件" />
            <el-button class="add-tier" text type="primary" :icon="Plus" @click="addIdProfitRule">新增 SKU 条件</el-button>
          </div>
          <template v-else>
          <div class="settings-category-grid">
            <div class="settings-category"><h3>单品费用</h3><div class="settings-form-grid"><label>单品头程<el-input-number v-model="settings.activity.headcost" :min="0" :precision="2" controls-position="right" /></label><label>操作费<el-input-number v-model="settings.activity.operation_fee" :min="0" :precision="2" controls-position="right" /></label><label>默认浮动上限<el-input-number v-model="settings.activity.uplift_limit" :min="0" :max="1000" :precision="2" controls-position="right" /></label></div><p class="settings-note">用户未设置自定义浮动值时使用此默认值。</p></div>
            <div v-if="setTypes.length" class="settings-category"><h3>多件套活动价</h3><div class="settings-form-grid"><label v-for="type in setTypes" :key="type">{{ type }}件套活动价<el-input-number v-model="settings.activity.set_prices[type]" :min="0" :precision="2" controls-position="right" /></label></div></div>
          </div>
          <div class="settings-category settings-category--wide"><h3>单品货值利润条件</h3><p class="settings-note">按货值从低到高设置条件，计算时使用不超过当前货值的最高条件。</p><div v-for="(tier, index) in settings.activity.single_tiers" :key="index" class="tier-row"><span>货值 ≥</span><el-input-number v-model="tier.min_price" :min="0" :precision="2" controls-position="right" /><span>利润 +</span><el-input-number v-model="tier.profit" :min="0" :precision="2" controls-position="right" /><el-button circle text type="danger" :icon="Delete" @click="removeTier(index)" /><span v-if="index === settings.activity.single_tiers.length - 1" class="tier-hint">按最高匹配条件计算</span></div><el-button class="add-tier" text type="primary" :icon="Plus" @click="addTier">新增条件</el-button></div>
          <div class="settings-category settings-category--wide"><h3>指定 ID 利润条件</h3><p class="settings-note">按 SPU ID &gt; SKC ID &gt; SKU ID 匹配，同一行只应用优先级最高的一条规则；正数加价，负数减价。</p><div v-for="(rule, index) in settings.activity.id_profit_rules" :key="index" class="tier-row admin-id-profit-row"><el-select v-model="rule.id_type" class="admin-id-type"><el-option v-for="type in idRuleTypes" :key="type" :label="`${type} ID`" :value="type" /></el-select><el-input v-model="rule.id" placeholder="输入商品 ID" maxlength="120" /><span>利润调整</span><el-input-number v-model="rule.profit" :min="-100000" :max="100000" :precision="2" controls-position="right" /><el-button circle text type="danger" :icon="Delete" @click="removeIdProfitRule(index)" /></div><el-empty v-if="!settings.activity.id_profit_rules.length" :image-size="42" description="暂无指定 ID 利润条件" /><el-button class="add-tier" text type="primary" :icon="Plus" @click="addIdProfitRule">新增 ID 条件</el-button></div>
          </template>
        </el-tab-pane>
      </el-tabs>
    </section>
  </div>
</template>
