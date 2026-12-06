<script setup lang="ts">
/**
 * 泛欧定价计算器。
 *
 * 算法在服务端（backend/app/services/pricing.py），这里只负责输入重量和展示结果——
 * 这样参数改动、算法修正都只有一处，也方便写单测。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { Refresh } from '@element-plus/icons-vue'
import { calcEuPricing } from '../../api'
import type { EuPricingResult } from '../../api'
import { notifyError } from '../../feedback'

const weight = ref<number>(4)
const loading = ref(false)
const result = ref<EuPricingResult | null>(null)
let timer: ReturnType<typeof setTimeout> | null = null

const COLOR_LABEL: Record<string, string> = {
  green: '全重量段',
  yellow: '≥10kg 可发',
  red: '禁发',
}

const servableRows = computed(() => (result.value?.rows || []).filter((row) => !row.not_served))
const skippedRows = computed(() => (result.value?.rows || []).filter((row) => row.not_served))

function fmt(value: number | null | undefined, digits = 2) {
  if (value === null || value === undefined) return '-'
  return value.toFixed(digits)
}

async function load() {
  const value = Number(weight.value)
  if (!Number.isFinite(value) || value <= 0) {
    result.value = null
    return
  }
  loading.value = true
  try {
    result.value = await calcEuPricing(value)
  } catch (error) {
    notifyError(error)
  } finally {
    loading.value = false
  }
}

/** 输入时防抖，避免每敲一个数字都打一次接口 */
watch(weight, () => {
  if (timer) clearTimeout(timer)
  timer = setTimeout(() => void load(), 250)
})

onMounted(load)
</script>

<template>
  <div class="eu-pricing">
    <div class="eu-input">
      <label for="eu-weight">实重（KG）</label>
      <el-input-number
        id="eu-weight"
        v-model="weight"
        :min="0.1"
        :max="1000"
        :step="0.5"
        :precision="2"
        controls-position="right"
      />
      <el-button :icon="Refresh" :loading="loading" @click="load">重新计算</el-button>
      <span class="eu-input__hint">按实重算，不与体积重取大；续重按整公斤向上取整</span>
    </div>

    <div v-if="result" v-loading="loading" class="eu-body">
      <!-- 关键输入一目了然，方便核对结果 -->
      <div class="eu-summary">
        <div class="eu-summary__item">
          <span class="eu-summary__label">德国物流成本</span>
          <strong>{{ fmt(result.german_cost.total) }} EUR</strong>
          <span class="eu-summary__hint">
            DHL {{ fmt(result.german_cost.dhl) }} + 入库 {{ fmt(result.german_cost.inbound) }} + 出库 {{ fmt(result.german_cost.outbound) }}
          </span>
        </div>
        <div class="eu-summary__item">
          <span class="eu-summary__label">价差减掉的德国运费</span>
          <strong>{{ fmt(result.german_reference, 4) }} EUR</strong>
          <span class="eu-summary__hint">
            {{ result.rates.german_ref_rule === 'ceil' ? '取下限档位（向上取档）' : '取上限档位（不大于重量的最大档）' }}
          </span>
        </div>
        <div class="eu-summary__item">
          <span class="eu-summary__label">计费公斤</span>
          <strong>{{ result.billable_kg }} KG</strong>
          <span class="eu-summary__hint">价差不含操作费（两边同仓，互相抵消）</span>
        </div>
        <div class="eu-summary__item">
          <span class="eu-summary__label">当前费率</span>
          <strong>{{ (result.rates.profit_rate * 100).toFixed(0) }}% / {{ (result.rates.commission_rate * 100).toFixed(0) }}% / {{ (result.rates.tax_rate * 100).toFixed(0) }}%</strong>
          <span class="eu-summary__hint">价差利润率 / 佣金率 / 税率</span>
        </div>
      </div>

      <div class="eu-table-wrap">
        <table class="eu-table">
          <thead>
            <tr>
              <th rowspan="2">档位</th>
              <th rowspan="2">覆盖国家</th>
              <th colspan="3">目的国运费 (EUR)</th>
              <th colspan="2">价差</th>
              <th colspan="3">半托管加价</th>
              <th colspan="2">自营加价</th>
              <th rowspan="2">本土店半托<br />(EUR)</th>
            </tr>
            <tr>
              <th>起步</th>
              <th>每kg</th>
              <th>运费</th>
              <th>EUR</th>
              <th class="eu-rmb-head">RMB</th>
              <th>EUR</th>
              <th>USD</th>
              <th class="eu-rmb-head">RMB</th>
              <th>EUR</th>
              <th>USD</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in servableRows" :key="row.key" :class="{ 'eu-baseline': row.baseline }">
              <td class="eu-tier">{{ row.label }}</td>
              <td class="eu-countries">
                <span v-for="name in row.countries" :key="name" class="eu-country">{{ name }}</span>
                <span v-if="row.baseline" class="eu-baseline-tag">基准</span>
              </td>
              <td>{{ fmt(row.basic) }}</td>
              <td>{{ row.per_kg === null ? '档位计费' : fmt(row.per_kg, 4) }}</td>
              <td>{{ fmt(row.dest_cost) }}</td>
              <td>{{ fmt(row.spread_eur, 3) }}</td>
              <td class="eu-rmb">{{ fmt(row.spread_rmb) }}</td>
              <td>{{ fmt(row.half_eur) }}</td>
              <td>{{ fmt(row.half_usd) }}</td>
              <td class="eu-rmb">{{ fmt(row.half_rmb) }}</td>
              <td>{{ fmt(row.self_eur) }}</td>
              <td>{{ fmt(row.self_usd) }}</td>
              <td>{{ fmt(row.local_half_eur) }}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <p v-if="skippedRows.length" class="eu-skip">
        {{ skippedRows.map((row) => row.label + '：' + row.countries.join('、')).join('；') }} —— 不去，不参与计算。
      </p>

      <div class="eu-legend">
        <span><i class="dot green" />全重量段可参照本表</span>
        <span><i class="dot yellow" />实重 ≥ 10kg 才可参照</span>
        <span><i class="dot red" />禁发 / 不适用</span>
      </div>

      <div v-if="result.notes.length" class="eu-notes">
        <h4>使用说明</h4>
        <ol>
          <li v-for="(note, index) in result.notes" :key="index">{{ note }}</li>
        </ol>
      </div>

      <p class="eu-version">
        参数版本：{{ result.config_version ? `自定义 v${result.config_version}` : '默认值' }}
      </p>
    </div>
  </div>
</template>

<style scoped>
.eu-pricing { display: flex; flex-direction: column; gap: 16px; }

.eu-input { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.eu-input label { font-size: 13px; color: var(--text-regular); font-weight: 600; }
.eu-input__hint { font-size: 12px; color: var(--text-muted); }

.eu-body { display: flex; flex-direction: column; gap: 14px; }

.eu-summary { display: grid; gap: 12px; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); }
.eu-summary__item {
  display: flex; flex-direction: column; gap: 3px;
  padding: 12px 14px; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 10px;
}
.eu-summary__label { font-size: 12px; color: var(--text-muted); }
.eu-summary__item strong { font-size: 17px; color: var(--text-strong); }
.eu-summary__hint { font-size: 11px; color: var(--text-muted); line-height: 1.5; }

.eu-table-wrap { overflow-x: auto; border: 1px solid var(--border); border-radius: 10px; background: #fff; }
.eu-table { width: 100%; border-collapse: separate; border-spacing: 0; font-size: 12px; min-width: 1060px; }
/* 数值区用实线表格呈现，行列对齐才好看 */
.eu-table th, .eu-table td {
  padding: 8px 10px; text-align: right; white-space: nowrap;
  border-right: 1px solid var(--border); border-bottom: 1px solid var(--border);
}
.eu-table th:last-child, .eu-table td:last-child { border-right: none; }
.eu-table tbody tr:last-child td { border-bottom: none; }
.eu-table thead th { color: var(--text-muted); font-weight: 600; background: #fafbfd; text-align: center; }
.eu-table thead tr:first-child th { border-bottom: 1px solid var(--border); }
/* 前两列是文字列，左对齐；其余（含 colspan 分组表头）居中，否则文字会贴到合并单元格右边 */
.eu-table thead tr:first-child th:nth-child(1),
.eu-table thead tr:first-child th:nth-child(2) { text-align: left; }
.eu-table tbody td:nth-child(1), .eu-table tbody td:nth-child(2) { text-align: left; }
.eu-table tbody tr:hover td { background: #f7faff; }

.eu-tier { font-weight: 600; color: var(--text-strong); }
/* RMB 列是给国内同事看的，只有这几列高亮 */
.eu-rmb { color: var(--primary); font-weight: 600; background: #f2f7ff; }
.eu-rmb-head { color: var(--primary) !important; background: #e8f1ff !important; }
.eu-table tbody tr:hover .eu-rmb { background: #e6efff; }
/* 第 0 档（德国）是基准行，弱化处理 */
.eu-baseline td { background: #fbfbfc; color: var(--text-muted); }
.eu-baseline .eu-tier, .eu-baseline .eu-rmb { color: var(--text-regular); }
.eu-baseline .eu-rmb { background: #f3f4f7; font-weight: 600; }
.eu-baseline-tag {
  margin-left: 6px; padding: 0 6px; color: var(--text-muted);
  background: #eef0f4; border-radius: 4px; font-size: 11px;
}

.eu-countries { white-space: normal; min-width: 210px; }
.eu-country { display: inline-block; margin: 1px 4px 1px 0; padding: 0 6px; color: var(--text-regular); background: #f2f4f8; border-radius: 4px; }

.eu-skip { margin: 0; font-size: 12px; color: var(--text-muted); line-height: 1.7; }
.eu-legend { display: flex; gap: 16px; flex-wrap: wrap; font-size: 12px; color: var(--text-muted); }
.eu-legend span { display: inline-flex; align-items: center; gap: 5px; }
.dot { display: inline-block; width: 9px; height: 9px; border-radius: 50%; }
.dot.green { background: #00b050; }
.dot.yellow { background: #e6a23c; }
.dot.red { background: #f56c6c; }

.eu-notes { padding: 12px 14px; background: #fafbfd; border: 1px solid var(--border); border-radius: 10px; }
.eu-notes h4 { margin: 0 0 6px; font-size: 13px; color: var(--text-strong); }
.eu-notes ol { margin: 0; padding-left: 18px; color: var(--text-muted); font-size: 12px; line-height: 1.8; }

.eu-version { margin: 0; font-size: 11px; color: var(--text-muted); }
</style>