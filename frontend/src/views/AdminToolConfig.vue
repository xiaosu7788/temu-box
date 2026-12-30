<script setup lang="ts">
/**
 * 工具参数编辑页（`/admin/tools/:code`）。
 *
 * 参数按公司隔离存在 `tool_configs`；用结构化表单编辑，不做 JSON 文本框——
 * 手写 JSON 太容易把 32 个国家的结构写坏。
 * 后端会做完整校验（范围、必填、档位结构），保存失败会返回具体原因。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ArrowLeft, Delete, Plus, Refresh, Select } from '@element-plus/icons-vue'
import { getAdminPdfToolSettings, getAdminTool, previewAdminTool, resetAdminTool, saveAdminPdfToolSettings, updateAdminTool } from '../api'
import type { EuPricingResult, PdfToolSettings, ToolCard } from '../api'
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

const route = useRoute()
const router = useRouter()

const loading = ref(false)
const saving = ref(false)
const tool = ref<ToolCard | null>(null)
const meta = ref<{ version: number; customized: boolean; updated_at: string | null } | null>(null)
const draft = ref<EuConfig | null>(null)
const systemSettings = ref<PdfToolSettings | null>(null)
const baseline = ref('')
const systemBaseline = ref('')
const notesText = ref('')

const previewWeight = ref(4)
const previewLoading = ref(false)
const preview = ref<EuPricingResult | null>(null)

const COLOR_OPTIONS: Array<{ value: Color; label: string }> = [
  { value: 'green', label: '全重量段' },
  { value: 'yellow', label: '≥10kg' },
  { value: 'red', label: '禁发' },
]

const PDF_DEFAULTS = {
  pdf_upload_limit_mb: 50,
  pdf_output_limit_mb: 100,
  pdf_max_pages: 100,
  pdf_max_images: 30,
  pdf_max_image_pixels_millions: 40,
  pdf_max_total_image_pixels_millions: 80,
  pdf_max_docx_uncompressed_mb: 300,
  pdf_word_timeout_seconds: 120,
  pdf_image_dpi: 150,
  pdf_conversion_workers: 2,
}

const code = computed(() => String(route.params.code || ''))
const dirty = computed(() => code.value === 'pdf-tools'
  ? !!systemSettings.value && JSON.stringify(systemSettings.value) !== systemBaseline.value
  : !!draft.value && JSON.stringify(draft.value) !== baseline.value)

function setDraft(config: EuConfig) {
  draft.value = JSON.parse(JSON.stringify(config))
  baseline.value = JSON.stringify(config)
  notesText.value = (config.notes || []).join('\n')
}

async function load() {
  if (!code.value) return
  loading.value = true
  try {
    const data = await getAdminTool(code.value)
    tool.value = data.tool
    meta.value = data.meta
    if (code.value === 'pdf-tools') {
      draft.value = null
      systemSettings.value = await getAdminPdfToolSettings()
      systemBaseline.value = JSON.stringify(systemSettings.value)
    } else {
      systemSettings.value = null
      setDraft(data.config as unknown as EuConfig)
    }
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
  if (code.value === 'pdf-tools' && systemSettings.value) {
    saving.value = true
    try {
      systemSettings.value = await saveAdminPdfToolSettings({ ...systemSettings.value })
      systemBaseline.value = JSON.stringify(systemSettings.value)
      notifySuccess('PDF 工具全局运行限制已保存并实时生效')
    } catch (error) {
      notifyError(error)
    } finally {
      saving.value = false
    }
    return
  }
  const config = currentConfig()
  if (!config) return
  saving.value = true
  try {
    await updateAdminTool(code.value, config as unknown as Record<string, unknown>)
    notifySuccess('工具参数已保存')
    await load()
  } catch (error) {
    notifyError(error)
  } finally {
    saving.value = false
  }
}

async function revert() {
  if (code.value === 'pdf-tools' && systemSettings.value) {
    if (!await confirmAction('恢复 PDF 工具默认限制？该设置对所有公司立即生效。', '恢复默认限制')) return
    saving.value = true
    try {
      systemSettings.value = await saveAdminPdfToolSettings({ ...systemSettings.value, ...PDF_DEFAULTS })
      systemBaseline.value = JSON.stringify(systemSettings.value)
      notifySuccess('PDF 工具已恢复默认限制')
    } catch (error) {
      notifyError(error)
    } finally {
      saving.value = false
    }
    return
  }
  if (!await confirmAction('恢复默认参数会丢弃当前所有自定义设置，确定吗？', '恢复默认参数')) return
  saving.value = true
  try {
    const result = await resetAdminTool(code.value)
    notifySuccess(result.message)
    await load()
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

watch(code, () => void load())
onMounted(load)
</script>

<template>
  <div class="admin-page">
    <AdminPageHeader>
      <template #actions>
        <el-tag v-if="tool?.has_config && meta" size="small" :type="meta.customized ? 'warning' : 'info'" effect="plain">
          {{ meta.customized ? `自定义 v${meta.version}` : '默认参数' }}
        </el-tag>
        <el-button :icon="ArrowLeft" @click="router.push('/admin/tools')">返回工具列表</el-button>
        <el-button v-if="tool?.has_config || code === 'pdf-tools'" :icon="Refresh" :loading="saving" @click="revert">恢复默认</el-button>
        <el-button type="primary" :icon="Select" :loading="saving" :disabled="!dirty" @click="save">保存参数</el-button>
      </template>
    </AdminPageHeader>

    <div v-if="systemSettings && code === 'pdf-tools'" v-loading="loading" class="tool-config">
      <el-alert
        type="info"
        :closable="false"
        show-icon
        title="并发数是每个后端进程的上限。增加并发会提高转换期间的内存占用。"
      />

      <section class="config-block">
        <h3>文件转换限制</h3>
        <div class="config-grid">
          <label class="config-field">
            <span>单文件上传上限（MB）</span>
            <el-input-number v-model="systemSettings.pdf_upload_limit_mb" :min="1" :max="200" />
            <small>也用于所有图片合计的上传大小限制</small>
          </label>
          <label class="config-field">
            <span>输出文件上限（MB）</span>
            <el-input-number v-model="systemSettings.pdf_output_limit_mb" :min="1" :max="400" />
          </label>
          <label class="config-field">
            <span>PDF 转 Word 页数上限</span>
            <el-input-number v-model="systemSettings.pdf_max_pages" :min="1" :max="1000" />
          </label>
          <label class="config-field">
            <span>图片数量上限</span>
            <el-input-number v-model="systemSettings.pdf_max_images" :min="1" :max="100" />
          </label>
          <label class="config-field">
            <span>单张图片像素上限（百万像素）</span>
            <el-input-number v-model="systemSettings.pdf_max_image_pixels_millions" :min="1" :max="200" />
          </label>
          <label class="config-field">
            <span>图片总像素上限（百万像素）</span>
            <el-input-number v-model="systemSettings.pdf_max_total_image_pixels_millions" :min="1" :max="500" />
          </label>
          <label class="config-field">
            <span>Word 文档解压后上限（MB）</span>
            <el-input-number v-model="systemSettings.pdf_max_docx_uncompressed_mb" :min="1" :max="2000" />
          </label>
          <label class="config-field">
            <span>Word 转 PDF 超时（秒）</span>
            <el-input-number v-model="systemSettings.pdf_word_timeout_seconds" :min="10" :max="600" />
          </label>
        </div>
      </section>

      <section class="config-block">
        <h3>图片 PDF 与并发</h3>
        <div class="config-grid">
          <label class="config-field">
            <span>图片 PDF 页面 DPI</span>
            <el-input-number v-model="systemSettings.pdf_image_dpi" :min="72" :max="600" />
            <small>保留原图像素，DPI 会影响打印尺寸，不会生成原图没有的细节</small>
          </label>
          <label class="config-field">
            <span>同时转换任务数</span>
            <el-input-number v-model="systemSettings.pdf_conversion_workers" :min="1" :max="4" />
            <small>当前进程上限为 4。多进程部署时各进程分别执行此上限</small>
          </label>
        </div>
      </section>
    </div>

    <div v-else-if="draft" v-loading="loading" class="tool-config">
      <el-alert v-if="tool && !tool.has_config" type="info" :closable="false" show-icon title="该工具没有可调整的参数" />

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
                <div v-for="(country, index) in tier.countries" :key="index" class="country-row">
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
                <tr><th>档位</th><th>价差 EUR</th><th class="rmb">价差 RMB</th><th>半托 EUR</th><th class="rmb">半托 RMB</th><th>自营 EUR</th><th>本土店 EUR</th></tr>
              </thead>
              <tbody>
                <tr v-for="row in preview.rows" :key="row.key">
                  <td>{{ row.label }}</td>
                  <td>{{ row.not_served ? '—' : fmt(row.spread_eur, 3) }}</td>
                  <td class="rmb">{{ row.not_served ? '—' : fmt(row.spread_rmb) }}</td>
                  <td>{{ row.not_served ? '—' : fmt(row.half_eur) }}</td>
                  <td class="rmb">{{ row.not_served ? '—' : fmt(row.half_rmb) }}</td>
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

    <el-empty v-else-if="!loading" description="工具不存在" />
  </div>
</template>

<style scoped>
.tool-config { display: flex; flex-direction: column; gap: 16px; }

.config-block {
  padding: 16px; background: var(--tb-color-surface, #fff); border: 1px solid var(--tb-color-border, #e4e7ec); border-radius: var(--tb-radius-lg, 12px);
  box-shadow: var(--tb-shadow-xs, 0 1px 2px rgba(16, 24, 40, .05));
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
.tier-card { padding: 12px; background: var(--tb-color-surface-subtle, #f8fafc); border: 1px solid var(--tb-color-border, #e4e7ec); border-radius: var(--tb-radius-md, 10px); display: flex; flex-direction: column; gap: 10px; }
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
.preview-table th, .preview-table td { padding: 6px 8px; border: 1px solid var(--border); text-align: right; }
.preview-table th:first-child, .preview-table td:first-child { text-align: left; }
.preview-table thead th { color: var(--tb-color-text-muted, #667085); background: var(--tb-color-surface-subtle, #f8fafc); text-align: center; }
.preview-table thead th:first-child { text-align: left; }
.preview-table .rmb { color: var(--tb-color-primary, #2563eb); font-weight: 600; background: var(--tb-color-primary-softer, #f5f8ff); }
</style>
