<script setup lang="ts">
/**
 * 泛欧定价计算器。
 *
 * 算法在服务端（backend/app/services/pricing.py），这里只负责输入重量和展示结果——
 * 这样参数改动、算法修正都只有一处，也方便写单测。
 */
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { ArrowDown, CopyDocument, InfoFilled, Loading, Refresh, Search } from '@element-plus/icons-vue'
import { calcEuPricing, querySkus } from '../../api'
import type { EuPricingResult } from '../../api'
import { notifyError, notifySuccess, notifyWarning } from '../../feedback'

const skuCode = ref('')
const germanCost = ref<number | null | undefined>()
const weight = ref<number>(4)
const germanPrice = ref<number | undefined>()
const skuLookingUp = ref(false)
const copyColor = ref('black')
const pricePasteDialogVisible = ref(false)
const pricePasteText = ref('')
const pastedPriceHeaders = ref<string[]>([])
const pastedPriceRows = ref<string[][]>([])
const countrySearch = ref('')
const priceStrip = ref<HTMLElement | null>(null)
const countryCardRefs = new Map<string, HTMLElement>()
const countrySearchMessage = ref('')
let countrySearchTimer: ReturnType<typeof setTimeout> | null = null
/** 自动计算价和人工覆盖分开存：调重量/德国价时只刷新自动价，手工改价保留到用户点「恢复自动」。 */
const autoCountryPrices = reactive<Record<string, number | undefined>>({})
const manualCountryPrices = reactive<Record<string, number>>({})
const loading = ref(false)
const result = ref<EuPricingResult | null>(null)
let timer: ReturnType<typeof setTimeout> | null = null
let skuLookupTimer: ReturnType<typeof setTimeout> | null = null
let skuLookupRequestId = 0

const GERMANY_COST_FIELD = '成本核算-德国-海外仓履约（自动）'
const INNER_WEIGHT_FIELD = '内箱规格-重量KG'
const OUTER_WEIGHT_FIELD = '外箱重量KG'
const PACK_QUANTITY_FIELD = '装箱数量*'
const GERMANY_PRICE_DIVISOR = 0.7 * 0.7

/** 展示顺序按运营要求固定；各国价差从同档位读取，所以同档国家自动同价。 */
const COUNTRY_PRICE_ROWS = [
  { country: '德国', tier: 'T0' },
  { country: '法国', tier: 'T2' },
  { country: '意大利', tier: 'T2' },
  { country: '西班牙', tier: 'T2' },
  { country: '波兰', tier: 'T1' },
  { country: '捷克共和国', tier: 'T1' },
  { country: '葡萄牙', tier: 'T3' },
  { country: '匈牙利', tier: 'T1' },
  { country: '瑞典', tier: 'T4' },
  { country: '荷兰', tier: 'T1' },
  { country: '比利时', tier: 'T1' },
  { country: '丹麦', tier: 'T4' },
  { country: '罗马尼亚', tier: 'T2' },
  { country: '奥地利', tier: 'T1' },
  { country: '斯洛伐克', tier: 'T1' },
  { country: '爱尔兰', tier: 'T5' },
  { country: '克罗地亚', tier: 'T5' },
  { country: '保加利亚', tier: 'T3' },
  { country: '希腊', tier: 'T6' },
  { country: '芬兰', tier: 'T4' },
  { country: '拉脱维亚', tier: 'T2' },
  { country: '立陶宛', tier: 'T2' },
  { country: '斯洛文尼亚', tier: 'T1' },
  { country: '爱沙尼亚', tier: 'T4' },
  { country: '卢森堡', tier: 'T1' },
] as const

const countrySearchTarget = ref('')

function setCountryCardRef(country: string, element: unknown) {
  if (element instanceof HTMLElement) countryCardRefs.set(country, element)
  else countryCardRefs.delete(country)
}

function findCountry(query: string) {
  const normalized = query.trim().toLocaleLowerCase()
  if (!normalized) return null
  const aliases: Record<string, string[]> = {
    '捷克共和国': ['捷克'],
    '罗马尼亚': ['罗马利亚'],
  }
  return COUNTRY_PRICE_ROWS.find(({ country }) => {
    const name = country.toLocaleLowerCase()
    return name === normalized || name.includes(normalized) || (aliases[country] || []).some((alias) => alias.includes(normalized))
  })?.country ?? null
}

function scrollToCountry(country: string) {
  const strip = priceStrip.value
  const card = countryCardRefs.get(country)
  if (!strip || !card) return
  const stripLeft = strip.getBoundingClientRect().left
  const cardLeft = card.getBoundingClientRect().left
  const paddingLeft = Number.parseFloat(getComputedStyle(strip).paddingLeft) || 0
  const targetLeft = Math.max(0, strip.scrollLeft + cardLeft - stripLeft - paddingLeft)
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  strip.scrollTo({ left: targetLeft, behavior: reducedMotion ? 'auto' : 'smooth' })
  countrySearchTarget.value = country
}

watch(countrySearch, (query) => {
  if (countrySearchTimer) clearTimeout(countrySearchTimer)
  countrySearchMessage.value = ''
  const country = findCountry(query)
  if (!query.trim()) {
    countrySearchTarget.value = ''
    return
  }
  if (!country) {
    countrySearchTarget.value = ''
    countrySearchMessage.value = '未找到国家'
    return
  }
  countrySearchTimer = setTimeout(() => {
    scrollToCountry(country)
    countrySearchMessage.value = ''
  }, 220)
})

const priceTableRows = computed(() => {
  const byTier = new Map((result.value?.rows || []).map((row) => [row.key, row]))
  return COUNTRY_PRICE_ROWS.map(({ country, tier }) => {
    const tierRow = byTier.get(tier)
    return {
      country,
      tier,
      spreadRmb: tierRow?.half_rmb ?? null,
      price: manualCountryPrices[country] ?? autoCountryPrices[country],
      manual: Object.prototype.hasOwnProperty.call(manualCountryPrices, country),
      ready: germanPrice.value !== undefined && germanPrice.value !== null && Number.isFinite(Number(germanPrice.value)) && tierRow?.half_rmb !== null && tierRow?.half_rmb !== undefined,
    }
  })
})

function syncCountryPrices() {
  const base = Number(germanPrice.value)
  const hasBase = germanPrice.value !== undefined && germanPrice.value !== null && Number.isFinite(base)
  const byTier = new Map((result.value?.rows || []).map((row) => [row.key, row]))
  for (const { country, tier } of COUNTRY_PRICE_ROWS) {
    const row = byTier.get(tier)
    if (!hasBase || row?.half_rmb === null || row?.half_rmb === undefined) {
      autoCountryPrices[country] = undefined
      continue
    }
    // 德国站申报价按 RMB 输入；加对应国家的半托定价差（RMB），售价保留 2 位小数。
    autoCountryPrices[country] = Math.round((base + row.half_rmb) * 100) / 100
  }
}

function syncGermanPriceFromCost() {
  if (germanCost.value === undefined || germanCost.value === null) return
  const cost = Number(germanCost.value)
  if (!Number.isFinite(cost) || cost < 0) return
  germanPrice.value = Math.round((cost / GERMANY_PRICE_DIVISOR) * 100) / 100
}

function fieldNumber(fields: Record<string, string> | undefined, field: string): number | null {
  const raw = fields?.[field]
  if (raw === undefined || raw === null) return null
  const normalized = String(raw).replace(/[,，\s]/g, '')
  if (!normalized) return null
  const value = Number(normalized)
  return Number.isFinite(value) ? value : null
}

function parseGermanCost(item: { fields?: Record<string, string> }): number | null {
  const cost = fieldNumber(item.fields, GERMANY_COST_FIELD)
  return cost !== null && cost > 0 ? cost : null
}

function parseProductWeight(item: { fields?: Record<string, string> }): number | null {
  const innerWeight = fieldNumber(item.fields, INNER_WEIGHT_FIELD)
  if (innerWeight !== null && innerWeight > 0) return innerWeight
  const outerWeight = fieldNumber(item.fields, OUTER_WEIGHT_FIELD)
  const packQuantity = fieldNumber(item.fields, PACK_QUANTITY_FIELD)
  if (outerWeight !== null && outerWeight > 0 && packQuantity !== null && packQuantity > 0) {
    return outerWeight / packQuantity
  }
  return null
}

async function lookupSku(raw: string, requestId: number) {
  try {
    const response = await querySkus([raw])
    if (requestId !== skuLookupRequestId) return
    const item = response.items.find((row) => row.sku.toUpperCase() === raw.toUpperCase())
    if (!item?.found) {
      notifyWarning('未找到该 SKU')
      return
    }
    const missing: string[] = []
    const cost = parseGermanCost(item)
    if (cost !== null) {
      germanCost.value = Math.round(cost * 100) / 100
      syncGermanPriceFromCost()
    } else {
      missing.push('德国站成本')
    }
    const productWeight = parseProductWeight(item)
    if (productWeight !== null) {
      weight.value = Math.round(productWeight * 100) / 100
    } else {
      missing.push('重量')
    }
    if (missing.length) notifyWarning(`该 SKU 暂无${missing.join('、')}`)
  } catch (error) {
    if (requestId === skuLookupRequestId) notifyError(error)
  } finally {
    if (requestId === skuLookupRequestId) skuLookingUp.value = false
  }
}

function scheduleSkuLookup(delay = 350) {
  if (skuLookupTimer) {
    clearTimeout(skuLookupTimer)
    skuLookupTimer = null
  }
  const raw = skuCode.value.trim()
  const requestId = ++skuLookupRequestId
  if (!raw) {
    skuLookingUp.value = false
    return
  }
  skuLookingUp.value = true
  if (delay <= 0) {
    void lookupSku(raw, requestId)
    return
  }
  skuLookupTimer = setTimeout(() => {
    skuLookupTimer = null
    void lookupSku(raw, requestId)
  }, delay)
}

function lookupSkuNow() {
  if (!skuCode.value.trim()) return
  scheduleSkuLookup(0)
}

function flushPendingSkuLookup() {
  if (skuLookupTimer) lookupSkuNow()
}

function setCountryPrice(country: string, value: number | undefined) {
  if (value === undefined || value === null || !Number.isFinite(Number(value))) {
    delete manualCountryPrices[country]
    return
  }
  manualCountryPrices[country] = Math.round(Number(value) * 100) / 100
}

function resetCountryPrice(country: string) {
  delete manualCountryPrices[country]
}

const PRICE_COPY_COLUMNS = [
  { header: '德国站申报价', country: '德国' },
  { header: '法国站价格', country: '法国' },
  { header: '意大利站价格', country: '意大利' },
  { header: '西班牙站价格', country: '西班牙' },
  { header: '波兰站价格', country: '波兰' },
  { header: '捷克站价格', country: '捷克共和国' },
  { header: '葡萄牙站价格', country: '葡萄牙' },
  { header: '匈牙利站价格', country: '匈牙利' },
  { header: '瑞典站价格', country: '瑞典' },
  { header: '荷兰站价格', country: '荷兰' },
  { header: '比利时站价格', country: '比利时' },
  { header: '丹麦站价格', country: '丹麦' },
  { header: '罗马尼亚站价格', country: '罗马尼亚' },
  { header: '奥地利站价格', country: '奥地利' },
  { header: '斯洛伐克站价格', country: '斯洛伐克' },
  { header: '爱尔兰站价格', country: '爱尔兰' },
  { header: '克罗地亚站价格', country: '克罗地亚' },
  { header: '保加利亚站价格', country: '保加利亚' },
  { header: '希腊站价格', country: '希腊' },
  { header: '芬兰站价格', country: '芬兰' },
  { header: '拉脱维亚站价格', country: '拉脱维亚' },
  { header: '立陶宛站价格', country: '立陶宛' },
  { header: '斯洛文尼亚站价格', country: '斯洛文尼亚' },
  { header: '爱沙尼亚站价格', country: '爱沙尼亚' },
  { header: '卢森堡站价格', country: '卢森堡' }
] as const

function normalizePriceHeader(value: string) {
  return value
    .replace(/^\uFEFF/, '')
    .replace(/[\s\u3000]+/g, '')
    .replace(/^["']|["']$/g, '')
    .replace(/[（(](?:RMB|CNY|元)[）)]$/i, '')
    .replace(/(?:RMB|CNY|元)$/i, '')
}

function countryForPriceHeader(header: string) {
  const normalized = normalizePriceHeader(header)
  const bare = normalized.replace(/站?(?:申报价|价格)$/, '')
  const country = bare === '捷克' ? '捷克共和国' : bare
  return PRICE_COPY_COLUMNS.find((column) => column.country === country)?.country ?? ''
}

function parsePriceCell(value: string) {
  const cleaned = value
    .trim()
    .replace(/[,，]/g, '')
    .replace(/(?:RMB|CNY|元|¥|￥)/gi, '')
    .trim()
  if (!cleaned) return null
  const number = Number(cleaned)
  return Number.isFinite(number) ? Math.round(number * 100) / 100 : null
}

function parsePastedPriceGrid(text: string) {
  const lines = text
    .replace(/^\uFEFF/, '')
    .replace(/\r\n?/g, '\n')
    .split('\n')
    .filter((line) => line.trim() !== '')
  if (!lines.length) throw new Error('请先粘贴价格表内容')
  const firstRow = lines[0].split('\t').map((cell) => cell.trim())
  const hasHeader = firstRow.some((cell) => normalizePriceHeader(cell) === '颜色' || Boolean(countryForPriceHeader(cell)))
  const headers = hasHeader
    ? firstRow
    : ['颜色', ...PRICE_COPY_COLUMNS.map((column) => column.header)]
  const dataLines = hasHeader ? lines.slice(1) : lines
  if (!dataLines.length) throw new Error('粘贴内容需要包含价格数据行')
  const rows = dataLines.map((line) => {
    const cells = line.split('\t').map((cell) => cell.trim())
    return Array.from({ length: headers.length }, (_, index) => cells[index] ?? '')
  })
  if (!headers.some((header) => countryForPriceHeader(header))) {
    throw new Error('未识别到国家价格列，请保留表头名称')
  }
  return { headers, rows }
}

function filledPriceGrid() {
  const headers = pastedPriceHeaders.value.length
    ? [...pastedPriceHeaders.value]
    : ['颜色', ...PRICE_COPY_COLUMNS.map((column) => column.header)]
  const rows = pastedPriceRows.value.length
    ? pastedPriceRows.value.map((row) => [...row])
    : [[copyColor.value.trim() || 'black', ...PRICE_COPY_COLUMNS.map(() => '')]]
  const priceByCountry = new Map(priceTableRows.value.map((row) => [row.country, row.price]))
  return {
    headers,
    rows: rows.map((row) => headers.map((header, index) => {
      const country = countryForPriceHeader(header)
      if (!country) return row[index] ?? ''
      const raw = (row[index] ?? '').trim()
      if (raw) {
        const parsed = parsePriceCell(raw)
        return parsed === null ? raw : parsed.toFixed(2)
      }
      const price = priceByCountry.get(country)
      return price === undefined || price === null ? '' : Number(price).toFixed(2)
    })),
  }
}

function importPastedPriceTable() {
  try {
    const parsed = parsePastedPriceGrid(pricePasteText.value)
    pastedPriceHeaders.value = parsed.headers
    pastedPriceRows.value = parsed.rows
    const colorIndex = parsed.headers.findIndex((header) => normalizePriceHeader(header) === '颜色')
    const importedColor = colorIndex >= 0 ? parsed.rows[0][colorIndex]?.trim() : ''
    if (importedColor) copyColor.value = importedColor
    // 单行已填价格时同步到卡片；空单元格继续按当前计算价补齐。
    if (parsed.rows.length === 1) {
      parsed.headers.forEach((header, index) => {
        const country = countryForPriceHeader(header)
        const parsedPrice = country ? parsePriceCell(parsed.rows[0][index] ?? '') : null
        if (country && parsedPrice !== null) setCountryPrice(country, parsedPrice)
      })
    }
    pricePasteDialogVisible.value = false
    notifySuccess(`已导入 ${parsed.rows.length} 行价格`)
  } catch (error) {
    notifyError(error)
  }
}

function clearImportedPriceGrid() {
  pricePasteText.value = ''
  pastedPriceHeaders.value = []
  pastedPriceRows.value = []
  copyColor.value = 'black'
}

async function copyPriceRow() {
  const grid = filledPriceGrid()
  const text = [grid.headers, ...grid.rows].map((row) => row.join('\t')).join('\r\n')
  try {
    await navigator.clipboard.writeText(text)
    clearImportedPriceGrid()
    notifySuccess(`已复制 ${grid.rows.length} 行价格`)
  } catch {
    const textarea = document.createElement('textarea')
    textarea.value = text
    textarea.style.position = 'fixed'
    textarea.style.opacity = '0'
    document.body.appendChild(textarea)
    textarea.select()
    const copied = document.execCommand('copy')
    textarea.remove()
    if (copied) {
      clearImportedPriceGrid()
      notifySuccess(`已复制 ${grid.rows.length} 行价格`)
    } else notifyError('复制失败，请检查浏览器剪贴板权限')
  }
}

function handlePriceQuickCommand(command: string) {
  if (command === 'import') {
    pricePasteDialogVisible.value = true
    return
  }
  void copyPriceRow()
}

watch([germanPrice, result], syncCountryPrices, { flush: 'post' })
watch(germanCost, syncGermanPriceFromCost, { flush: 'post' })
watch(skuCode, () => scheduleSkuLookup())
onBeforeUnmount(() => {
  if (countrySearchTimer) clearTimeout(countrySearchTimer)
  if (timer) clearTimeout(timer)
  if (skuLookupTimer) clearTimeout(skuLookupTimer)
})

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
      <div class="eu-field eu-field--sku">
        <label for="eu-sku">SKU货号</label>
        <el-input
          id="eu-sku"
          v-model="skuCode"
          clearable
          @keyup.enter="lookupSkuNow"
          @blur="flushPendingSkuLookup"
        >
          <template v-if="skuLookingUp" #suffix>
            <el-icon class="is-loading"><Loading /></el-icon>
          </template>
        </el-input>
      </div>
      <div class="eu-field">
        <label for="eu-german-cost">德国站成本（RMB）</label>
        <el-input-number
          id="eu-german-cost"
          v-model="germanCost"
          :min="0"
          :max="1000000"
          :step="0.5"
          :precision="2"
          controls-position="right"
        />
      </div>
      <div class="eu-field">
        <label for="eu-weight">实重（KG）</label>
        <el-input-number
          id="eu-weight"
          v-model="weight"
          :min="0.01"
          :max="1000"
          :step="0.5"
          :precision="2"
          controls-position="right"
        />
      </div>
      <div class="eu-field">
        <label for="eu-german-price">德国站申报价（RMB）</label>
        <el-input-number
          id="eu-german-price"
          v-model="germanPrice"
          :min="0"
          :max="1000000"
          :step="0.5"
          :precision="2"
          controls-position="right"
        />
      </div>
      <el-tooltip content="按实重计算，不与体积重取大；续重按整公斤向上取整。" placement="top">
        <el-icon class="eu-weight-help"><InfoFilled /></el-icon>
      </el-tooltip>
      <el-button :icon="Refresh" :loading="loading" @click="load">重新计算</el-button>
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

      <section class="eu-price-sheet">
        <div class="eu-price-sheet__head">
          <div class="eu-price-sheet__title">
            <h3>价格表</h3>
            <el-input
              v-model="countrySearch"
              class="eu-country-search"
              size="small"
              clearable
              :prefix-icon="Search"
              placeholder="搜索国家"
              aria-label="搜索国家并定位价格卡片"
            />
            <span v-if="countrySearchMessage" class="eu-country-search__message">{{ countrySearchMessage }}</span>
          </div>
          <div class="eu-price-sheet__actions">
            <span v-if="germanPrice !== undefined && germanPrice !== null" class="eu-price-sheet__base">德国站 {{ fmt(germanPrice) }} RMB</span>
            <el-dropdown trigger="click" @command="handlePriceQuickCommand">
              <el-button size="small" :icon="CopyDocument">
                Excel快速编辑
                <el-icon class="el-icon--right"><ArrowDown /></el-icon>
              </el-button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item command="import">第一步：粘贴导入</el-dropdown-item>
                  <el-dropdown-item command="copy">第二步：复制</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </div>
        </div>
        <div ref="priceStrip" class="eu-price-strip" aria-label="各国价格，可横向滚动">
          <article
            v-for="row in priceTableRows"
            :key="row.country"
            :ref="(element: unknown) => setCountryCardRef(row.country, element)"
            class="eu-price-card"
            :class="{ 'is-search-target': countrySearchTarget === row.country }"
          >
            <div class="eu-price-card__country">{{ row.country }}</div>
            <small class="eu-price-card__tier">{{ row.tier === 'T0' ? '德国基准' : row.tier }}</small>
            <div class="eu-price-card__price">
              <el-input-number
                :model-value="row.price"
                :min="0"
                :max="1000000"
                :step="0.1"
                :precision="2"
                :controls="false"
                :placeholder="germanPrice === undefined || germanPrice === null ? '德国价未填' : '—'"
                class="eu-country-price-input"
                @update:model-value="(value: number | undefined) => setCountryPrice(row.country, value)"
              />
              <span class="eu-price-currency">RMB</span>
            </div>
            <div class="eu-price-card__foot">
              <span v-if="row.manual" class="eu-price-status manual">手动</span>
              <span v-else-if="row.ready" class="eu-price-status auto">自动</span>
              <span v-else class="eu-price-status waiting">待计算</span>
              <el-button v-if="row.manual" link type="primary" @click="resetCountryPrice(row.country)">恢复自动</el-button>
            </div>
          </article>
        </div>
      </section>

      <div class="eu-table-wrap">
        <table class="eu-table">
          <thead>
            <tr>
              <th rowspan="2">档位</th>
              <th rowspan="2">覆盖国家</th>
              <th colspan="3">目的国运费 (EUR)</th>
              <th colspan="2">价差</th>
              <th colspan="3">半托定价差</th>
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

    <el-dialog v-model="pricePasteDialogVisible" title="第一步：粘贴导入" width="min(900px, 94vw)" destroy-on-close>
      <el-input
        v-model="pricePasteText"
        class="eu-price-paste-input"
        type="textarea"
        :rows="10"
        resize="vertical"
        placeholder="从 Excel 复制表头和价格行后粘贴到这里"
      />
      <template #footer>
        <el-button @click="pricePasteDialogVisible = false">取消</el-button>
        <el-button type="primary" @click="importPastedPriceTable">导入</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.eu-pricing { display: flex; flex-direction: column; gap: 16px; }

.eu-input { display: flex; align-items: center; gap: 12px 14px; flex-wrap: wrap; }
.eu-field { display: flex; align-items: center; gap: 8px; min-width: 0; flex: 0 0 auto; }
.eu-field label { white-space: nowrap; }
.eu-field .el-input-number { width: 150px; }
.eu-field--sku .el-input { width: 170px; }
.eu-input label { font-size: 13px; color: var(--text-regular); font-weight: 600; }
.eu-input__hint { font-size: 12px; color: var(--text-muted); }

.eu-body { display: flex; flex-direction: column; gap: 14px; }

.eu-price-sheet { display: flex; flex-direction: column; gap: 8px; padding: 14px; border: 1px solid var(--border); border-radius: 10px; background: #fff; }
.eu-price-sheet__head { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.eu-price-sheet__title { display: flex; align-items: center; gap: 12px; min-width: 0; }
.eu-price-sheet__head h3 { flex: 0 0 auto; margin: 0; color: var(--text-strong); font-size: 14px; }
.eu-country-search { width: 190px; }
.eu-country-search__message { color: var(--text-muted); font-size: 11px; white-space: nowrap; }
.eu-price-sheet__head p { margin: 4px 0 0; color: var(--text-muted); font-size: 12px; line-height: 1.55; }
.eu-price-sheet__base { flex: 0 0 auto; padding: 4px 8px; color: var(--primary); background: #f2f7ff; border-radius: 6px; font-size: 12px; font-weight: 600; }
.eu-price-sheet__actions { display: flex; align-items: center; justify-content: flex-end; gap: 8px; flex-wrap: wrap; }
.eu-price-paste-input :deep(.el-textarea__inner) { font-family: Consolas, 'Courier New', monospace; line-height: 1.6; white-space: pre; }
.eu-price-strip { display: flex; gap: 8px; overflow-x: auto; overflow-y: hidden; padding: 2px 1px 10px; scroll-snap-type: x proximity; overscroll-behavior-inline: contain; }
.eu-price-strip, .eu-table-wrap { scrollbar-width: thin; -ms-overflow-style: auto; scrollbar-color: #aeb7c5 #eef1f5; }
.eu-price-strip::-webkit-scrollbar, .eu-table-wrap::-webkit-scrollbar { display: block; width: 8px; height: 8px; }
.eu-price-strip::-webkit-scrollbar-track, .eu-table-wrap::-webkit-scrollbar-track { background: #eef1f5; border-radius: 999px; }
.eu-price-strip::-webkit-scrollbar-thumb, .eu-table-wrap::-webkit-scrollbar-thumb { background: #aeb7c5; border: 2px solid #eef1f5; border-radius: 999px; }
.eu-price-strip::-webkit-scrollbar-thumb:hover, .eu-table-wrap::-webkit-scrollbar-thumb:hover { background: #7f8b9d; }
.eu-price-card { flex: 0 0 148px; min-width: 148px; min-height: 116px; display: flex; flex-direction: column; align-items: center; gap: 7px; padding: 11px 10px; border: 1px solid var(--border); border-radius: 8px; background: #fff; scroll-snap-align: start; }
.eu-price-card:first-child { background: #f7f9fc; }
.eu-price-card.is-search-target { border-color: var(--primary); box-shadow: 0 0 0 2px color-mix(in srgb, var(--primary) 16%, transparent); transition: border-color 160ms ease, box-shadow 160ms ease; }
@media (prefers-reduced-motion: reduce) {
  .eu-price-card.is-search-target { transition-duration: 0ms; }
}
.eu-price-card__country { width: 100%; color: var(--text-strong); font-size: 13px; font-weight: 650; text-align: center; }
.eu-price-card__tier { color: var(--text-muted); font-size: 11px; }
.eu-price-card__price { width: 100%; display: flex; align-items: center; justify-content: center; gap: 4px; margin-top: 2px; }
.eu-country-price-input { width: 112px; min-width: 0; }
.eu-country-price-input :deep(.el-input__wrapper) { min-height: 29px; padding: 1px 6px; box-shadow: none; background: #f7f9fc; }
.eu-country-price-input :deep(.el-input__inner) { text-align: center; font-size: 13px; font-weight: 600; }
.eu-country-price-input :deep(.el-input__wrapper:hover), .eu-country-price-input :deep(.el-input__wrapper.is-focus) { box-shadow: 0 0 0 1px var(--primary) inset; background: #fff; }
.eu-price-currency { flex: 0 0 auto; color: var(--text-muted); font-size: 10px; }
.eu-price-card__foot { width: 100%; min-height: 18px; display: flex; align-items: center; justify-content: center; gap: 4px; margin-top: auto; }
.eu-price-status { display: inline-block; padding: 1px 6px; border-radius: 4px; font-size: 10px; line-height: 16px; }
.eu-price-status.auto { color: #16865c; background: #eaf8f1; }
.eu-price-status.manual { color: #8a4b00; background: #fff4dd; }
.eu-price-status.waiting { color: var(--text-muted); background: #f2f4f8; }
.eu-price-card__foot .el-button { padding-left: 2px; padding-right: 2px; font-size: 11px; }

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
.dot.green { background: var(--tb-color-success, #16855b); }
.dot.yellow { background: var(--tb-color-warning, #d97706); }
.dot.red { background: var(--tb-color-danger, #d92d20); }

.eu-notes { padding: 12px 14px; background: #fafbfd; border: 1px solid var(--border); border-radius: 10px; }
.eu-notes h4 { margin: 0 0 6px; font-size: 13px; color: var(--text-strong); }
.eu-notes ol { margin: 0; padding-left: 18px; color: var(--text-muted); font-size: 12px; line-height: 1.8; }

.eu-version { margin: 0; font-size: 11px; color: var(--text-muted); }
</style>
