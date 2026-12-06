<script setup lang="ts">
/**
 * 工具管理：编辑工具参数。
 *
 * 参数按公司隔离存在 `tool_configs`；这里用结构化表单编辑，不做 JSON 文本框——
 * 手写 JSON 太容易把 32 个国家的结构写坏。
 * 后端会做完整校验（范围、必填、档位结构），保存失败会返回具体原因。
 */
import { computed, onMounted, ref } from 'vue'
import { Delete, Plus, Refresh, Select } from '@element-plus/icons-vue'
import { getAdminTool, getAdminTools, previewAdminTool, resetAdminTool, updateAdminTool } from '../api'
import type { EuPricingResult, ToolCard } from '../api'
import { confirmAction, notifyError, notifySuccess } from '../feedback'
import AdminPageHeader from '../components/AdminPageHeader.vue'

type Color = 'green' | 'yellow' | 'red'

interface PriceCardRow {
  kg: number
  rate: number
}
interface FeeRow {
  kg: number
  fee: number
}
interface Country {
  name: string
  color: Color
}
interface Tier {
  key: string
  label: string
  basic: number | null
  per_kg: number | null
  not_served: boolean
  countries: Country[]
}
interface EuConfig {
  discount: number
  profit_rate: number
  commission_rate: number
  tax_rate: number
  fx: { cost_eur_rmb: number; cost_usd_rmb: number; price_eur_rmb: number; price_eur_usd: number }
  german_ref_rule: 'floor' | 'ceil'
  german_price_card: PriceCardRow[]
  german_inbound: FeeRow[]
  german_outbound: FeeRow[]
  tiers: Tier[]
  notes: string[]
}

const loading = ref(false)
const saving = ref(false)
const tools = ref<ToolCard[]>([])
const code = ref('')
const tool = ref<ToolCard | null>(null)
const meta = ref<{ version: number; customized: boolean; updated_at: string | null } | null>(null)
const draft = ref<EuConfig | null>(null)
const baseline = ref('')
const notesText = ref('')

// 预览
const previewWeight = ref(4)
const previewLoading = ref(false)
const preview = ref<EuPricingResult | null>(null)

const COLOR_OPTIONS: Array<{ value: Color; label: string }> = [
  { value: 'green', label: '全重量段' },
  { value: 'yellow', label: '≥10kg' },
  { value: 'red', label: '禁发' },
]

const configurable = computed(() => tools.value.filter((item) => item.has_config))
const dirty = computed(() => !!draft.value && JSON.stringify(draft.value) !== baseline.value)

function setDraft(config: EuConfig) {
  draft.value = JSON.parse(JSON.stringify(config))
  baseline.value = JSON.stringify(config)
  notesText.value = (config.notes || []).join('\n')
}

async function loadTool(toolCode: string) {
  loading.value = true
  try {
    const data = await getAdminTool(toolCode)
    code.value = toolCode
    tool.value = data.tool
    meta.value = data.meta
    setDraft(data.config as unknown as EuConfig)
  } catch (error) {
    notifyError(error)
  } finally {
    loading.value = false
  }
}

async function load() {
  loading.value = true
  try {
    const data = await getAdminTools()
    tools.value = data.items
    const first = data.items.find((item) => item.has_config)
    if (first) await loadTool(first.code)
  } catch (error) {
    notifyError(error)
  } finally {
    loading.value = false
  }
}

function currentConfig(): EuConfig | null {
  if (!draft.value) return null
  return { ...draft.value, notes: notesText.value.split('\n').map((line) => line.trim()).filter(Boolean) }
}

async function save() {
  const config = currentConfig()
  if (!config) return
  saving.value = true
  try {
    await updateAdminTool(code.value, config as unknown as Record<string, unknown>)
    notifySuccess('工具参数已保存')
    await loadTool(code.value)
    await refreshList()
  } catch (error) {
    notifyError(error)
  } finally {
    saving.value = false
  }
}

async function refreshList() {
  try {
    tools.value = (await getAdminTools()).items
  } catch {
    /* 列表刷新失败不影响编辑 */
  }
}

async function revert() {
  if (!await confirmAction('恢复默认参数会丢弃当前所有自定义设置，确定吗？', '恢复默认参数')) return
  saving.value = true
  try {
    const result = await resetAdminTool(code.value)
    notifySuccess(result.message)
    await loadTool(code.value)
    await refreshList()
  } catch (error) {
    notifyError(error)
  } finally {
    saving.value = false
  }
}

async function runPreview() {
  const config = currentConfig()
  if (!config) return
  previewLoading.value = true
  try {
    preview.value = await previewAdminTool(code.value, config as unknown as Record<string, unknown>, Number(previewWeight.value) || 4)
  } catch (error) {
    preview.value = null
    notifyError(error)
  } finally {
    previewLoading.value = false
  }
}

function addCardRow() {
  draft.value?.german_price_card.push({ kg: 1, rate: 0 })
}
function addFeeRow(list: 'german_inbound' | 'german_outbound') {
  draft.value?.[list].push({ kg: 1, fee: 0 })
}
function removeRow(list: 'german_price_card' | 'german_inbound' | 'german_outbound', index: number) {
  draft.value?.[list].splice(index, 1)
}
function addCountry(tier: Tier) {
  tier.countries.push({ name: '', color: 'green' })
}
function removeCountry(tier: Tier, index: number) {
  tier.countries.splice(index, 1)
}

function fmt(value: number | null | undefined, digits = 2) {
  if (value === null || value === undefined) return '-'
  return value.toFixed(digits)
}

onMounted(load)
</script>

<template>
  <div class="admin-page">
    <AdminPageHeader
      title="工具管理"
      description="工具箱里各工具的参数。按公司隔离：切到哪家公司，这里改的就是那家公司的参数。"
    >
      <template #actions>
        <el-select
          v-if="configurable.length > 1"
          :model-value="code"
          class="tool-picker"
          @change="(value: string) => loadTool(value)"
        >
          <el-option v-for="item in configurable" :key="item.code" :label="item.name" :value="item.code" />
        </el-select>
        <el-tag v-if="meta" size="small" :type="meta.customized ? 'warning' : 'info'" effect="plain">
          {{ meta.customized ? `自定义 v${meta.version}` : '默认参数' }}
        </el-tag>
        <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
        <el-button :icon="Refresh" :loading="saving" @click="revert">恢复默认</el-button>
        <el-button type="primary" :icon="Select" :loading="saving" :disabled="!dirty" @click="save">保存参数</el-button>
      </template>
    </AdminPageHeader>

    <div v-if="draft" v-loading="loading" class="tool-config">
      <el-alert
        v-if="!tool?.has_config"
        type="info"
        :closable="false"
        show-icon
        title="该工具没有可调整的参数"
      />

      <template v-else>
        <!-- 费率与汇率 -->
        <section class="config-block">
          <h3>费率与汇率</h3>
          <div class="config-grid">
            <label class="config-field">
              <span>折扣系数</span>
              <el-input-number v-model="draft.discount" :min="0.1" :max="1" :step="0.01" :precision="2" />
              <small>价卡与档位价的折扣，表里是 0.88（88 折）</small>
            </label>
            <label class="config-field">
              <span>价差利润率</span>
              <el-input-number v-model="draft.profit_rate" :min="0.18" :max="0.9" :step="0.01" :precision="2" />
              <small>下限 18%；半托管按 价差 ÷ (1 − 利润率)</small>
            </label>
            <label class="config-field">
              <span>佣金率</span>
              <el-input-number v-model="draft.commission_rate" :min="0" :max="0.6" :step="0.01" :precision="2" />
              <small>只影响自营定价，半托管与本土店不受影响</small>
            </label>
            <label class="config-field">
              <span>税率</span>
              <el-input-number v-model="draft.tax_rate" :min="0" :max="0.5" :step="0.01" :precision="2" />
              <small>自营与本土店按 (1 + 税率) 含税</small>
            </label>
            <label class="config-field">
              <span>德国基准取档</span>
              <el-select v-model="draft.german_ref_rule">
                <el-option label="floor：取不大于重量的最大档（表里原行为）" value="floor" />
                <el-option label="ceil：取不小于重量的最小档" value="ceil" />
              </el-select>
              <small>原表 4kg 取 3kg 档；改成 ceil 会少算约 0.23 EUR 价差</small>
            </label>
            <label class="config-field">
              <span>成本汇率 EUR→RMB</span>
              <el-input-number v-model="draft.fx.cost_eur_rmb" :min="0.01" :step="0.01" :precision="4" />
            </label>
            <label class="config-field">
              <span>成本汇率 USD→RMB</span>
              <el-input-number v-model="draft.fx.cost_usd_rmb" :min="0.01" :step="0.01" :precision="4" />
            </label>
            <label class="config-field">
              <span>定价汇率 EUR→RMB</span>
              <el-input-number v-model="draft.fx.price_eur_rmb" :min="0.01" :step="0.01" :precision="4" />
            </label>
            <label class="config-field">
              <span>定价汇率 EUR→USD</span>
              <el-input-number v-model="draft.fx.price_eur_usd" :min="0.01" :step="0.01" :precision="4" />
            </label>
          </div>
        </section>

        <!-- 德国价卡 -->
        <section class="config-block">
          <div class="config-block__head">
            <h3>德国 DHL 本地价卡（折前）</h3>
            <el-button size="small" :icon="Plus" @click="addCardRow">添加档位</el-button>
          </div>
          <div class="row-table">
            <div class="row-table__head"><span>重量 kg</span><span>价格 EUR</span><span /></div>
            <div v-for="(row, index) in draft.german_price_card" :key="index" class="row-table__row">
              <el-input-number v-model="row.kg" :min="0.1" :max="1000" :step="0.5" :precision="2" />
              <el-input-number v-model="row.rate" :min="0" :step="0.01" :precision="2" />
              <el-button :icon="Delete" text type="danger" @click="removeRow('german_price_card', index)" />
            </div>
          </div>
        </section>

        <!-- 操作费 -->
        <section class="config-block">
          <div class="config-block__head">
            <h3>德国谷仓操作费（折后，不参与折扣）</h3>
          </div>
          <div class="fee-columns">
            <div>
              <div class="fee-title">
                入库
                <el-button size="small" :icon="Plus" @click="addFeeRow('german_inbound')">添加</el-button>
              </div>
              <div class="row-table">
                <div class="row-table__head"><span>重量 kg</span><span>费用 EUR</span><span /></div>
                <div v-for="(row, index) in draft.german_inbound" :key="index" class="row-table__row">
                  <el-input-number v-model="row.kg" :min="0.1" :max="1000" :step="0.5" :precision="2" />
                  <el-input-number v-model="row.fee" :min="0" :step="0.01" :precision="3" />
                  <el-button :icon="Delete" text type="danger" @click="removeRow('german_inbound', index)" />
                </div>
              </div>
            </div>
            <div>
              <div class="fee-title">
                出库
                <el-button size="small" :icon="Plus" @click="addFeeRow('german_outbound')">添加</el-button>
              </div>
              <div class="row-table">
                <div class="row-table__head"><span>重量 kg</span><span>费用 EUR</span><span /></div>
                <div v-for="(row, index) in draft.german_outbound" :key="index" class="row-table__row">
                  <el-input-number v-model="row.kg" :min="0.1" :max="1000" :step="0.5" :precision="2" />
                  <el-input-number v-model="row.fee" :min="0" :step="0.01" :precision="3" />
                  <el-button :icon="Delete" text type="danger" @click="removeRow('german_outbound', index)" />
                </div>
              </div>
            </div>
          </div>
        </section>

        <!-- 档位 -->
        <section class="config-block">
          <h3>档位与覆盖国家</h3>
          <div class="tier-list">
            <div v-for="tier in draft.tiers" :key="tier.key" class="tier-card">
              <div class="tier-card__head">
                <strong>{{ tier.label }}</strong>
                <el-checkbox v-model="tier.not_served" size="small">不去（不参与计算）</el-checkbox>
              </div>
              <div class="tier-card__nums">
                <label>
                  <span>起步价 EUR（折前）</span>
                  <el-input-number v-model="tier.basic" :min="0" :step="0.1" :precision="2" :disabled="tier.not_served" />
                </label>
                <label>
                  <span>每公斤 EUR（折前）</span>
                  <el-input-number v-model="tier.per_kg" :min="0" :step="0.01" :precision="3" :disabled="tier.not_served" />
                </label>
              </div>
              <div class="tier-card__countries">
                <div class="country-row" v-for="(country, index) in tier.countries" :key="index">
                  <el-input v-model="country.name" placeholder="国家/地区名" />
                  <el-select v-model="country.color" class="country-color">
                    <el-option v-for="item in COLOR_OPTIONS" :key="item.value" :label="item.label" :value="item.value" />
                  </el-select>
                  <el-button :icon="Delete" text type="danger" @click="removeCountry(tier, index)" />
                </div>
                <el-button size="small" :icon="Plus" @click="addCountry(tier)">添加国家</el-button>
              </div>
            </div>
          </div>
        </section>

        <!-- 说明 -->
        <section class="config-block">
          <h3>使用说明（每行一条，会显示在计算器底部）</h3>
          <el-input v-model="notesText" type="textarea" :rows="4" />
        </section>

        <!-- 预览 -->
        <section class="config-block">
          <div class="config-block__head">
            <h3>草稿预览（不保存也能看效果）</h3>
            <div class="preview-actions">
              <el-input-number v-model="previewWeight" :min="0.1" :max="1000" :step="0.5" :precision="2" size="small" />
              <span class="preview-unit">KG</span>
              <el-button size="small" :loading="previewLoading" @click="runPreview">试算</el-button>
            </div>
          </div>
          <div v-if="preview" class="preview-table">
            <div class="preview-summary">
              德国成本 {{ fmt(preview.german_cost.total) }} EUR · 德国基准 {{ fmt(preview.german_reference, 4) }} EUR · 计费 {{ preview.billable_kg }} KG
            </div>
            <table>
              <thead>
                <tr><th>档位</th><th>价差 EUR</th><th>半托 EUR</th><th>自营 EUR</th><th>本土店 EUR</th></tr>
              </thead>
              <tbody>
                <tr v-for="row in preview.rows" :key="row.key">
                  <td>{{ row.label }}</td>
                  <td>{{ row.not_served ? '—' : fmt(row.spread_eur, 3) }}</td>
                  <td>{{ row.not_served ? '—' : fmt(row.half_eur) }}</td>
                  <td>{{ row.not_served ? '—' : fmt(row.self_eur) }}</td>
                  <td>{{ row.not_served ? '—' : fmt(row.local_half_eur) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p v-else class="preview-hint">点「试算」用当前草稿算一遍，不会保存。</p>
        </section>
      </template>
    </div>

    <el-empty v-else-if="!loading" description="没有可配置的工具" />
  </div>
</template>

<style scoped>
.tool-picker { width: 180px; }
.tool-config { display: flex; flex-direction: column; gap: 16px; }

.config-block {
  padding: 16px; background: #fff; border: 1px solid var(--border); border-radius: 12px;
  display: flex; flex-direction: column; gap: 12px;
}
.config-block h3 { margin: 0; font-size: 14px; color: var(--text-strong); }
.config-block__head { display: flex; align-items: center; justify-content: space-between; gap: 12px; }

.config-grid { display: grid; gap: 14px; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); }
.config-field { display: flex; flex-direction: column; gap: 4px; }
.config-field > span { font-size: 12px; color: var(--text-regular); font-weight: 600; }
.config-field small { font-size: 11px; color: var(--text-muted); line-height: 1.5; }

.row-table { display: flex; flex-direction: column; gap: 6px; }
.row-table__head, .row-table__row {
  display: grid; grid-template-columns: 140px 140px 40px; align-items: center; gap: 8px;
}
.row-table__head span { font-size: 11px; color: var(--text-muted); }

.fee-columns { display: grid; gap: 20px; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); }
.fee-title { display: flex; align-items: center; justify-content: space-between; margin-bottom: 6px; font-size: 12px; font-weight: 600; color: var(--text-regular); }

.tier-list { display: flex; flex-direction: column; gap: 12px; }
.tier-card { padding: 12px; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 10px; display: flex; flex-direction: column; gap: 10px; }
.tier-card__head { display: flex; align-items: center; gap: 12px; }
.tier-card__nums { display: flex; gap: 16px; flex-wrap: wrap; }
.tier-card__nums label { display: flex; flex-direction: column; gap: 3px; font-size: 11px; color: var(--text-muted); }
.tier-card__countries { display: flex; flex-direction: column; gap: 6px; align-items: flex-start; }
.country-row { display: grid; grid-template-columns: 200px 140px 40px; gap: 8px; align-items: center; }
.country-color { width: 100%; }

.preview-actions { display: flex; align-items: center; gap: 6px; }
.preview-unit { font-size: 12px; color: var(--text-muted); }
.preview-hint { margin: 0; font-size: 12px; color: var(--text-muted); }
.preview-table { display: flex; flex-direction: column; gap: 8px; }
.preview-summary { font-size: 12px; color: var(--text-muted); }
.preview-table table { width: 100%; border-collapse: collapse; font-size: 12px; }
.preview-table th, .preview-table td { padding: 6px 8px; border-bottom: 1px solid var(--border); text-align: right; }
.preview-table th:first-child, .preview-table td:first-child { text-align: left; }
.preview-table thead th { color: var(--text-muted); background: #fafbfd; }
</style>