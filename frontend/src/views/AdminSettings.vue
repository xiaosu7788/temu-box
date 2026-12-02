<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Delete, Plus, Refresh, Select } from '@element-plus/icons-vue'
import { errorMessage, getAdminCategories, getAdminRegions, getAdminSettings, saveAdminSettings } from '../api'
import { confirmAction, notifyError, notifySuccess } from '../feedback'
import type { ActivityIdType, AppSettings, CategorySummary, RegionSummary } from '../types'
import AdminPageHeader from '../components/AdminPageHeader.vue'

const route = useRoute()
const router = useRouter()
const loading = ref(false)
const saving = ref(false)
const loaded = ref(false)
const loadError = ref('')
/** 加载失败是因为缺配置时，给出该去哪一页补齐 */
const emptyTarget = ref<'' | 'categories' | 'regions'>('')
const regions = ref<RegionSummary[]>([])
const categories = ref<CategorySummary[]>([])
const regionCode = ref('')
const categoryCode = ref('')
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
    default_skc_rules: {
      set_keywords: [],
      set_mappings: [],
      single_rules: [{ mode: 'last_segment', delimiter: '-' }],
    },
  },
})
const baseline = ref('')
const lastScope = ref({ region: '', category: '' })
/** 保存按钮必须反映「有没有改动」：原来一直亮着，管理员不知道自己改没改过 */
const dirty = computed(() => loaded.value && JSON.stringify(settings) !== baseline.value)

const orderTypes = computed(() => Object.keys(settings.order.headcost))
const setTypes = computed(() => Object.keys(settings.activity.set_prices).sort((left, right) => Number(left) - Number(right)))
const currentCategory = computed(() => categories.value.find((item) => item.code === categoryCode.value))
const idRuleTypes: ActivityIdType[] = ['SPU', 'SKC', 'SKU']

async function load() {
  loading.value = true
  loadError.value = ''
  emptyTarget.value = ''
  loaded.value = false
  try {
    Object.assign(settings, await getAdminSettings(regionCode.value, categoryCode.value))
    baseline.value = JSON.stringify(settings)
    lastScope.value = { region: regionCode.value, category: categoryCode.value }
    loaded.value = true
  } catch (error) {
    loadError.value = errorMessage(error)
  } finally {
    loading.value = false
  }
}

async function save() {
  saving.value = true
  try {
    Object.assign(settings, await saveAdminSettings(settings, regionCode.value, categoryCode.value))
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
  settings.activity.id_profit_rules.push({ id_type: 'SKU', id: '', profit: 0 })
}

function removeIdProfitRule(index: number) {
  settings.activity.id_profit_rules.splice(index, 1)
}

/** 切换区域/品类会重新拉参数，未保存的改动要确认，避免静默丢失 */
async function onScopeChange() {
  const next = { region: regionCode.value, category: categoryCode.value }
  if (dirty.value && !await confirmAction('当前参数有未保存的修改，切换区域或品类后会丢失。确定切换吗？', '未保存的修改')) {
    regionCode.value = lastScope.value.region
    categoryCode.value = lastScope.value.category
    return
  }
  lastScope.value = next
  await load()
}

async function bootstrap() {
  loadError.value = ''
  emptyTarget.value = ''
  try {
    const [regionItems, categoryPage] = await Promise.all([getAdminRegions(), getAdminCategories()])
    regions.value = regionItems
    categories.value = categoryPage.items
    const requestedRegion = String(route.query.region || '')
    regionCode.value = regions.value.some((item) => item.code === requestedRegion) ? requestedRegion : (regions.value.find((item) => item.is_default) || regions.value[0])?.code || ''
    const requestedCategory = String(route.query.category || '')
    categoryCode.value = categories.value.some((item) => item.code === requestedCategory) ? requestedCategory : (categories.value.find((item) => item.is_default) || categories.value[0])?.code || ''
    // 成本参数按「区域 × 品类」存：缺任何一个都没法加载。
    // 之前这里是静默跳过，页面就永远停在骨架屏上（切到还没配置的新公司时必然撞上）。
    if (!categories.value.length) {
      loadError.value = '这家公司还没有品类。成本参数按品类维护，请先在「品类管理」新建一个品类。'
      emptyTarget.value = 'categories'
      return
    }
    if (!regions.value.length) {
      loadError.value = '这家公司还没有区域。成本参数按区域 × 品类维护，请先在「区域设置」新建一个区域。'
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
          <el-select v-model="categoryCode" class="admin-region-select" placeholder="选择品类" @change="onScopeChange">
            <el-option v-for="category in categories" :key="category.code" :label="category.name" :value="category.code">
              <span>{{ category.name }}</span><small style="float: right; color: var(--el-text-color-secondary); font-size: 12px;">{{ category.template_label }}</small>
            </el-option>
          </el-select>
          <el-button :icon="Refresh" :loading="loading" @click="onScopeChange">刷新</el-button>
          <el-tag v-if="dirty" type="warning" size="small" effect="plain">有未保存修改</el-tag>
          <el-button type="primary" :icon="Select" :loading="saving" :disabled="!loaded || !dirty" @click="save">保存全部参数</el-button>
        </template>
      </AdminPageHeader>

      <el-alert v-if="currentCategory && currentCategory.template_type !== 'set_based'" type="info" :closable="false" show-icon class="settings-template-alert" :title="`当前品类「${currentCategory.name}」为${currentCategory.template_label}，表单档位已按品类模版显示`" :description="currentCategory.template_type === 'no_set' ? '该品类仅单品档位：订单头程为统一单价，活动价只按单品底价计算。' : `自定义套装档位：${currentCategory.set_types.map((item) => `${item}件套`).join('、')}。`" />
      <el-skeleton v-if="!loaded && !loadError" :rows="8" animated />
      <div v-else-if="loadError" class="settings-load-error">
        <p>{{ loadError }}</p>
        <div class="settings-load-error__actions">
          <el-button
            v-if="emptyTarget === 'categories'"
            type="primary"
            @click="router.push('/admin/categories')"
          >去品类管理</el-button>
          <el-button
            v-else-if="emptyTarget === 'regions'"
            type="primary"
            @click="router.push('/admin/regions')"
          >去区域设置</el-button>
          <el-button :icon="Refresh" :loading="loading" @click="bootstrap()">重新加载</el-button>
        </div>
      </div>
      <el-tabs v-else type="border-card" class="settings-tabs">
        <el-tab-pane label="订单计算">
          <div class="settings-category-grid">
            <div class="settings-category"><h3>头程设置</h3><div class="settings-form-grid"><label v-for="type in orderTypes" :key="type">{{ type }}头程<el-input-number v-model="settings.order.headcost[type]" :min="0" :precision="2" controls-position="right" /></label></div></div>
            <div class="settings-category"><h3>基础费用</h3><div class="settings-form-grid"><label>操作费<el-input-number v-model="settings.order.operation_fee" :min="0" :precision="2" controls-position="right" /></label><label>续件费<el-input-number v-model="settings.order.extra_item_fee" :min="0" :precision="2" controls-position="right" /></label><label>尾程<el-input-number v-model="settings.order.tail_fee" :min="0" :precision="2" controls-position="right" /></label><label>运费补贴<el-input-number v-model="settings.order.shipping_subsidy" :min="0" :precision="2" controls-position="right" /></label></div><p class="settings-note">尾程计入成本，运费补贴从最终成本中扣减。</p></div>
          </div>
        </el-tab-pane>
        <el-tab-pane label="批量报名活动">
          <div class="settings-category-grid">
            <div class="settings-category"><h3>单品费用</h3><div class="settings-form-grid"><label>单品头程<el-input-number v-model="settings.activity.headcost" :min="0" :precision="2" controls-position="right" /></label><label>操作费<el-input-number v-model="settings.activity.operation_fee" :min="0" :precision="2" controls-position="right" /></label><label>默认浮动上限<el-input-number v-model="settings.activity.uplift_limit" :min="0" :max="1000" :precision="2" controls-position="right" /></label></div><p class="settings-note">用户未设置自定义浮动值时使用此默认值。</p></div>
            <div v-if="setTypes.length" class="settings-category"><h3>多件套活动价</h3><div class="settings-form-grid"><label v-for="type in setTypes" :key="type">{{ type }}件套活动价<el-input-number v-model="settings.activity.set_prices[type]" :min="0" :precision="2" controls-position="right" /></label></div></div>
          </div>
          <div class="settings-category settings-category--wide"><h3>单品货值利润条件</h3><p class="settings-note">按货值从低到高设置条件，计算时使用不超过当前货值的最高条件。</p><div v-for="(tier, index) in settings.activity.single_tiers" :key="index" class="tier-row"><span>货值 ≥</span><el-input-number v-model="tier.min_price" :min="0" :precision="2" controls-position="right" /><span>利润 +</span><el-input-number v-model="tier.profit" :min="0" :precision="2" controls-position="right" /><el-button circle text type="danger" :icon="Delete" @click="removeTier(index)" /><span v-if="index === settings.activity.single_tiers.length - 1" class="tier-hint">按最高匹配条件计算</span></div><el-button class="add-tier" text type="primary" :icon="Plus" @click="addTier">新增条件</el-button></div>
          <div class="settings-category settings-category--wide"><h3>指定 ID 利润条件</h3><p class="settings-note">按 SPU ID &gt; SKC ID &gt; SKU ID 匹配，同一行只应用优先级最高的一条规则；正数加价，负数减价。</p><div v-for="(rule, index) in settings.activity.id_profit_rules" :key="index" class="tier-row admin-id-profit-row"><el-select v-model="rule.id_type" class="admin-id-type"><el-option v-for="type in idRuleTypes" :key="type" :label="`${type} ID`" :value="type" /></el-select><el-input v-model="rule.id" placeholder="输入商品 ID" maxlength="120" /><span>利润调整</span><el-input-number v-model="rule.profit" :min="-100000" :max="100000" :precision="2" controls-position="right" /><el-button circle text type="danger" :icon="Delete" @click="removeIdProfitRule(index)" /></div><el-empty v-if="!settings.activity.id_profit_rules.length" :image-size="42" description="暂无指定 ID 利润条件" /><el-button class="add-tier" text type="primary" :icon="Plus" @click="addIdProfitRule">新增 ID 条件</el-button></div>
        </el-tab-pane>
      </el-tabs>
    </section>
  </div>
</template>

<style scoped>
.settings-template-alert {
  margin-bottom: 16px;
}
</style>
