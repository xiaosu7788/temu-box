<script setup lang="ts">
import { computed, onActivated, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ArrowDown, ArrowUp, CopyDocument, Delete, Download, EditPen, Plus, RefreshRight, Search, UploadFilled } from '@element-plus/icons-vue'
import type { UploadFile, UploadFiles, UploadUserFile } from 'element-plus'
import { activityDownloadUrl, createActivityProfitPreset, deleteActivityProfitPreset, getActivityProfitPresets, getActivityTask, getActivityTasks, getSettings, previewActivitySkuRules, processBulkActivity, updateActivityProfitPreset } from '../api'
import type { ActivityProfitPreset } from '../api'
import { confirmAction, notifyError, notifySuccess, notifyWarning, promptText } from '../feedback'
import type { ActivityIdProfitRule, ActivityIdType, ActivityPricingMode, ActivitySetMapping, ActivitySingleRule, ActivitySkuPreview, ActivitySkuPreviewItem, ActivitySkuRules, ActivityTaskItem } from '../types'
import CostRules from '../components/CostRules.vue'
import FileUploadCard from '../components/FileUploadCard.vue'
import CopyableText from '../components/CopyableText.vue'
import { regionOptionsLoaded, selectedRegionCode as regionCode } from '../regionState'

const files = ref<UploadUserFile[]>([])
const task = ref<ActivityTaskItem | null>(null)
const loading = ref(false)
const loadingTask = ref(false)
const useCustomUplift = ref(false)
const customUpliftLimit = ref(1)
const defaultUpliftLimit = ref(1)
const activityPricingMode = ref<ActivityPricingMode>('standard')
const costProfitMin = ref(30)
const costProfitMax = ref<number | null>(null)
const defaultCostProfitMin = ref(30)
const defaultCostProfitMax = ref<number | null>(null)
const isInventoryCostMode = computed(() => activityPricingMode.value === 'inventory_cost')
const costProfitValid = computed(() => !isInventoryCostMode.value || (
  Number.isFinite(costProfitMin.value)
  && costProfitMin.value >= 0
  && (
    costProfitMax.value === null
    || (
      Number.isFinite(costProfitMax.value)
      && costProfitMax.value >= costProfitMin.value
    )
  )
))
const useCustomSkuRules = ref(false)
const useCustomIdProfitRules = ref(false)
const idProfitRules = ref<ActivityIdProfitRule[]>([])
/** 弹窗里的临时规则草稿；点「确认并应用」才提交到本次任务 */
const idProfitDraftRules = ref<ActivityIdProfitRule[]>([])
const defaultIdProfitRules = ref<ActivityIdProfitRule[]>([])
const idProfitDialogVisible = ref(false)
const idDialogOpenedBySwitch = ref(false)
const idRuleDraftType = ref<ActivityIdType>('SPU')
const idRuleDraftIds = ref('')
const idRuleDraftProfit = ref(0)
const skuRulesDialogVisible = ref(false)
const skuRulesConfigured = ref(false)
const dialogOpenedBySwitch = ref(false)
const setKeywords = ref<string[]>([])
const includeEmptySetKeyword = ref(false)
const setMappings = ref<ActivitySetMapping[]>([])
const singleRules = ref<ActivitySingleRule[]>([{ mode: 'last_segment', delimiter: '-' }])
const skuPreview = ref<ActivitySkuPreview | null>(null)
const previewDialogVisible = ref(false)
const previewPage = ref(1)
const previewPageSize = ref(100)
const previewFilter = ref<ActivitySkuPreviewItem['result'] | ''>('')
const previewSite = ref('')
const previewing = ref(false)
// 「识别不到 SKC」默认全部删除；用户可在预览或提交前取消，改为只删勾选项/原样保留
const dropUnrecognizedSkcs = ref<string[]>([])
const dropAllUnrecognized = ref(true)
const previewLoading = ref(false)
let pollTimer: ReturnType<typeof setInterval> | undefined
const idRuleTypes = computed<ActivityIdType[]>(() => (
  isInventoryCostMode.value ? ['SKU'] : ['SPU', 'SKC', 'SKU']
))
const defaultSkuRules = ref<ActivitySkuRules>({
  set_keywords: [],
  set_mappings: [],
  single_rules: [{ mode: 'last_segment', delimiter: '-' }],
})
const keywordOptions = computed(() => defaultSkuRules.value.set_keywords.filter(Boolean))
const supportedSetPieces = computed(() => (defaultSkuRules.value.allowed_pieces || []).slice().sort((left, right) => left - right))
const hasSetPieces = computed(() => supportedSetPieces.value.length > 0)

function cloneSingleRules(rules: ActivitySingleRule[] | undefined): ActivitySingleRule[] {
  if (!rules?.length) return [{ mode: 'last_segment', delimiter: '-' }]
  return rules.map((rule) => ({ ...rule }))
}

function createDefaultSkuRules(): ActivitySkuRules {
  return {
    ...defaultSkuRules.value,
    set_keywords: [...defaultSkuRules.value.set_keywords],
    set_mappings: defaultSkuRules.value.set_mappings.map((item) => ({ ...item })),
    single_rules: cloneSingleRules(defaultSkuRules.value.single_rules),
  }
}

const appliedSkuRules = ref<ActivitySkuRules>(createDefaultSkuRules())
const draftSkuRules = computed<ActivitySkuRules>(() => ({
  set_keywords: [...new Set(setKeywords.value.map((item) => item.trim()).filter(Boolean).concat(includeEmptySetKeyword.value ? [''] : []))],
  set_mappings: setMappings.value.map((item) => ({ pattern: item.pattern.trim(), pieces: item.pieces })),
  single_rules: singleRules.value.map((rule) => (
    rule.mode === 'after_marker'
      ? { mode: rule.mode, marker: (rule.marker || '').trim() }
      : { mode: rule.mode, delimiter: (rule.delimiter || '').trim() }
  )),
}))
const skuRulesValid = computed(() => {
  if (setMappings.value.some((item) => !item.pattern.trim())) return false
  if (!singleRules.value.length) return false
  return singleRules.value.every((rule) =>
    rule.mode === 'after_marker' ? !!rule.marker?.trim() : !!rule.delimiter?.trim(),
  )
})

function addSingleRule() {
  singleRules.value.push({ mode: 'last_segment', delimiter: '-' })
}

function removeSingleRule(index: number) {
  singleRules.value.splice(index, 1)
}
const idProfitRulesValid = computed(() => !useCustomIdProfitRules.value || (
  idProfitRules.value.length > 0
  && idProfitRules.value.every((rule) => (
    rule.id.trim()
    && Number.isFinite(rule.profit)
    && (
      !isInventoryCostMode.value
      || (rule.id_type === 'SKU' && rule.profit >= 0 && rule.profit <= 1000)
    )
  ))
))
const idProfitRulesSummary = computed(() => {
  if (!idProfitRules.value.length) return '尚未设置'
  const preview = idProfitRules.value.slice(0, 2).map((rule) => (
    isInventoryCostMode.value
      ? `${rule.id} ${rule.profit.toFixed(2)}%`
      : `${rule.id_type} ${rule.id}`
  )).join('、')
  return idProfitRules.value.length > 2 ? `${preview} 等 ${idProfitRules.value.length} 条` : preview
})
const appliedSetKeywords = computed(() => appliedSkuRules.value.set_keywords.map((item) => item || '空标识'))
const appliedMappings = computed(() => appliedSkuRules.value.set_mappings.map((item) => `${item.pattern} → ${item.pieces}件套`))
function describeSingleRule(rule: ActivitySingleRule) {
  if (rule.mode === 'first_segment') return `第一个“${rule.delimiter}”前的数字`
  if (rule.mode === 'after_marker') return `“${rule.marker}”后的数字`
  return `最后一个“${rule.delimiter}”后的数字`
}
const appliedSingleRule = computed(() => {
  const rules = appliedSkuRules.value.single_rules
  if (!rules?.length) return '未配置'
  return rules.map((rule, index) => (rules.length > 1 ? `${index + 1}. ${describeSingleRule(rule)}` : describeSingleRule(rule))).join('；')
})
const canPreview = computed(() => !!regionCode.value && files.value.length === 1 && !!files.value[0]?.raw && costProfitValid.value && (!useCustomIdProfitRules.value || idProfitRulesValid.value) && (!useCustomSkuRules.value || skuRulesConfigured.value))
const previewItems = computed(() => skuPreview.value?.items || [])
// 兼容旧后端：缺少 total_items 时回落到当前页条数，避免分页器异常
const previewTotal = computed(() => skuPreview.value?.total_items ?? skuPreview.value?.items?.length ?? 0)
const previewFilterOptions = computed<ActivitySkuPreviewItem['result'][]>(() => (
  isInventoryCostMode.value ? ['单品', '无法识别'] : ['单品', '套装', '无法识别']
))
const previewSiteOptions = computed(() => skuPreview.value?.site_options || [])

// 识别不到的 SKC 明细（后端按全表聚合，与 result_filter、分页无关）
const unrecognizedSkcs = computed(() => skuPreview.value?.unrecognized_skcs || [])
const unrecognizedSearch = ref('')
const filteredUnrecognizedSkcs = computed(() => {
  const query = unrecognizedSearch.value.trim().toUpperCase()
  if (!query) return unrecognizedSkcs.value
  return unrecognizedSkcs.value.filter((item) => unrecognizedSkcLabel(item.skc).toUpperCase().includes(query))
})
const unrecognizedSkcTotal = computed(() => skuPreview.value?.unrecognized_skc_total ?? unrecognizedSkcs.value.length)
const unrecognizedSkcsTruncated = computed(() => skuPreview.value?.unrecognized_skcs_truncated ?? unrecognizedSkcTotal.value > unrecognizedSkcs.value.length)
const unrecognizedRowCount = computed(() => skuPreview.value?.unrecognized_rows || 0)
// 空 SKC 行单独提示，避免用户以为自己没有这类数据
const blankSkcRowCount = computed(() => unrecognizedSkcs.value.find((item) => !item.skc)?.count || 0)
const dropRowCount = computed(() => {
  if (dropAllUnrecognized.value) return unrecognizedRowCount.value
  const counts = new Map(unrecognizedSkcs.value.map((item) => [item.skc, item.count]))
  return dropUnrecognizedSkcs.value.reduce((sum, skc) => sum + (counts.get(skc) || 0), 0)
})
const dropPickText = computed(() => (dropAllUnrecognized.value ? `全部 ${unrecognizedRowCount.value} 行` : `已选 ${dropUnrecognizedSkcs.value.length} 项 / ${dropRowCount.value} 行`))
const dropSummary = computed(() => {
  if (dropAllUnrecognized.value) {
    return unrecognizedRowCount.value
      ? `删除全部 ${unrecognizedRowCount.value} 行无法识别数据`
      : '删除无法识别的 SKC 所在行'
  }
  if (!dropUnrecognizedSkcs.value.length) return ''
  const blankSelected = dropUnrecognizedSkcs.value.includes('')
  const namedCount = dropUnrecognizedSkcs.value.filter(Boolean).length
  if (!namedCount) return `删除 SKC货号为空的行，共 ${dropRowCount.value} 行无法识别数据`
  const suffix = blankSelected ? '与 SKC货号为空的行' : ''
  return `删除 ${namedCount} 个 SKC${suffix}，共 ${dropRowCount.value} 行无法识别数据`
})
const costProfitSummary = computed(() => {
  const minValue = Number(costProfitMin.value ?? 0)
  const min = minValue.toFixed(2)
  if (costProfitMax.value === null || costProfitMax.value === minValue) {
    return `按成本价加 ${min}% 利润核算`
  }
  return `按 ${min}% ~ ${costProfitMax.value.toFixed(2)}% 利润率核算`
})
const canSubmit = computed(() => !!regionCode.value && files.value.length === 1 && !!files.value[0]?.raw && costProfitValid.value && (!useCustomIdProfitRules.value || idProfitRulesValid.value) && (isInventoryCostMode.value || !useCustomSkuRules.value || skuRulesConfigured.value))
const isActiveTask = computed(() => !!task.value && (task.value.status === 'queued' || task.value.status === 'running'))
const hasTaskStats = computed(() => task.value?.stats?.processed_rows !== undefined)
const showLogs = ref(true)
const logLines = computed(() => {
  if (!task.value) return []
  return task.value.logs.length ? task.value.logs : [task.value.message]
})

async function copyAllLogs() {
  if (!logLines.value.length) return
  await navigator.clipboard.writeText(logLines.value.join('\n'))
  notifySuccess('已复制任务日志')
}

function fileChanged(_file: UploadFile, uploadFiles: UploadFiles) {
  files.value = uploadFiles.slice(-1)
  skuPreview.value = null
  previewDialogVisible.value = false
  previewFilter.value = ''
  previewSite.value = ''
  resetUnrecognizedSelection()
}

function resetSkuRules() {
  const rules = createDefaultSkuRules()
  appliedSkuRules.value = rules
  skuRulesConfigured.value = false
  setKeywords.value = rules.set_keywords.filter(Boolean)
  includeEmptySetKeyword.value = rules.set_keywords.includes('')
  setMappings.value = rules.set_mappings.map((item) => ({ ...item }))
  singleRules.value = cloneSingleRules(rules.single_rules)
  skuPreview.value = null
}

function resetIdProfitRules() {
  idProfitRules.value = []
  idProfitDraftRules.value = []
  useCustomIdProfitRules.value = false
  idProfitDialogVisible.value = false
  idRuleDraftIds.value = ''
  idRuleDraftProfit.value = isInventoryCostMode.value ? defaultCostProfitMin.value : 0
}

function removeIdProfitRule(index: number) {
  idProfitDraftRules.value.splice(index, 1)
}

// ==================== ID 利润预设 ====================
// 把自己常用的「ID → 利润调整」存下来，下次报活动一键套用，不用重填。
// 预设按 (公司, 用户) 存，换公司不会串。

const profitPresets = ref<ActivityProfitPreset[]>([])
const selectedPresetId = ref<number | null>(null)
const presetSaving = ref(false)
const presetsLoaded = ref(false)

const selectedPreset = computed(() => profitPresets.value.find((item) => item.id === selectedPresetId.value) || null)

async function loadProfitPresets(force = false) {
  if (presetsLoaded.value && !force) return
  try {
    profitPresets.value = await getActivityProfitPresets()
    presetsLoaded.value = true
  } catch (error) {
    notifyError(error)
  }
}

async function applyProfitPreset(presetId: number | null) {
  if (!presetId) return
  const preset = profitPresets.value.find((item) => item.id === presetId)
  if (!preset) return
  if (
    idProfitDraftRules.value.length
    && !await confirmAction(
      `套用预设「${preset.name}」会替换当前 ${idProfitDraftRules.value.length} 条草稿条件，确定吗？`,
      '套用预设',
    )
  ) return
  idProfitDraftRules.value = preset.rules.map((rule) => ({
    ...rule,
    id_type: isInventoryCostMode.value ? 'SKU' : rule.id_type,
  }))
  notifySuccess(`已载入预设「${preset.name}」（${preset.rules.length} 条）；点「确认并应用」后生效`)
}

async function saveProfitPreset(mode: 'new' | 'update' = 'new') {
  if (!idProfitDraftRules.value.length) {
    notifyWarning('当前没有可保存的草稿条件，先添加几条再保存')
    return
  }
  const target = mode === 'update' ? selectedPreset.value : null
  if (mode === 'update' && !target) return

  const input = await promptText(
    mode === 'update'
      ? '可以顺手改个名字；保存后这个预设的条件会被当前条件替换'
      : isInventoryCostMode.value
        ? '给这套 SKU 利润率条件起个名字，以后可以一键套用'
        : '给这套 ID 利润条件起个名字，以后可以一键套用',
    mode === 'update' ? '更新预设' : '保存为预设',
    {
      initialValue: target?.name || '',
      placeholder: '例如：主推款加利润',
      validate: (value) => (value.length > 60 ? '名称不能超过 60 个字符' : true),
    },
  )
  if (input === null) return

  presetSaving.value = true
  try {
    if (target) {
      if (!await confirmAction(`用当前 ${idProfitDraftRules.value.length} 条草稿条件更新预设「${target.name}」？`, '更新预设')) return
      await updateActivityProfitPreset(target.id, input, idProfitDraftRules.value)
      notifySuccess(`已更新预设「${input}」`)
      selectedPresetId.value = target.id
    } else {
      const existing = profitPresets.value.find((item) => item.name === input)
      if (existing) {
        if (!await confirmAction(`已有同名预设「${input}」，用当前条件覆盖它吗？`, '覆盖预设')) return
        await updateActivityProfitPreset(existing.id, input, idProfitDraftRules.value)
        notifySuccess(`已覆盖预设「${input}」`)
        selectedPresetId.value = existing.id
      } else {
        const saved = await createActivityProfitPreset(input, idProfitDraftRules.value)
        notifySuccess(`已保存预设「${saved.name}」`)
        selectedPresetId.value = saved.id
      }
    }
    profitPresets.value = await getActivityProfitPresets()
  } catch (error) {
    notifyError(error)
  } finally {
    presetSaving.value = false
  }
}

async function removeProfitPreset() {
  const preset = selectedPreset.value
  if (!preset) return
  if (!await confirmAction(`删除预设「${preset.name}」？已提交的任务不受影响。`, '删除预设')) return
  presetSaving.value = true
  try {
    await deleteActivityProfitPreset(preset.id)
    notifySuccess('预设已删除')
    selectedPresetId.value = null
    profitPresets.value = await getActivityProfitPresets()
  } catch (error) {
    notifyError(error)
  } finally {
    presetSaving.value = false
  }
}

function openIdProfitDialog(fromSwitch = false) {
  idDialogOpenedBySwitch.value = fromSwitch
  idProfitDraftRules.value = idProfitRules.value.map((rule) => ({ ...rule }))
  idRuleDraftType.value = isInventoryCostMode.value ? 'SKU' : 'SPU'
  idRuleDraftIds.value = ''
  idRuleDraftProfit.value = isInventoryCostMode.value ? defaultCostProfitMin.value : 0
  idProfitDialogVisible.value = true
  void loadProfitPresets()
}

function handleIdProfitToggle(enabled: boolean) {
  if (enabled) openIdProfitDialog(true)
  else {
    idProfitDialogVisible.value = false
    skuPreview.value = null
  }
}

function addIdProfitDraftRules() {
  const ids = [...new Set(idRuleDraftIds.value.split(/[\s,，;；]+/).map((item) => item.trim()).filter(Boolean))]
  if (!ids.length) {
    notifyError(isInventoryCostMode.value ? '请至少输入一个 SKU货号' : '请至少输入一个商品 ID')
    return
  }
  if (!Number.isFinite(idRuleDraftProfit.value)) {
    notifyError(isInventoryCostMode.value ? '请输入有效的利润率' : '请输入有效的利润调整值')
    return
  }
  if (isInventoryCostMode.value && (idRuleDraftProfit.value < 0 || idRuleDraftProfit.value > 1000)) {
    notifyError('SKU 利润率必须在 0-1000% 之间')
    return
  }
  const normalized = new Map(idProfitDraftRules.value.map((rule) => [`${rule.id_type}:${rule.id.trim().toLowerCase()}`, rule]))
  ids.forEach((id) => {
    const rule = { id_type: idRuleDraftType.value, id, profit: Number(idRuleDraftProfit.value.toFixed(2)) }
    normalized.set(`${rule.id_type}:${id.toLowerCase()}`, rule)
  })
  idProfitDraftRules.value = [...normalized.values()]
  idRuleDraftIds.value = ''
  idRuleDraftProfit.value = 0
  notifySuccess(
    isInventoryCostMode.value
      ? `已添加 ${ids.length} 条 SKU 利润率条件到草稿；可继续添加`
      : `已添加 ${ids.length} 条 ${idRuleDraftType.value} 利润条件到草稿；可继续添加`,
  )
}

function applyIdProfitDraftRules() {
  if (!idProfitDraftRules.value.length) {
    notifyWarning(isInventoryCostMode.value ? '请先添加至少一条 SKU货号利润率条件' : '请先添加至少一条 ID 利润条件')
    return
  }
  idProfitRules.value = idProfitDraftRules.value.map((rule) => ({
    ...rule,
    id_type: isInventoryCostMode.value ? 'SKU' : rule.id_type,
  }))
  useCustomIdProfitRules.value = true
  idDialogOpenedBySwitch.value = false
  idProfitDialogVisible.value = false
  skuPreview.value = null
  notifySuccess(`已应用 ${idProfitRules.value.length} 条${isInventoryCostMode.value ? ' SKU 利润率' : ' ID 利润'}条件`)
}

function cancelIdProfitDialog() {
  idProfitDialogVisible.value = false
}

function closeIdProfitDialog() {
  // 弹窗里的列表是草稿；取消/点右上角关闭时不提交草稿。
  // 如果这是从总开关第一次打开且当前还没有已应用规则，则退回关闭态。
  if (idDialogOpenedBySwitch.value && !idProfitRules.value.length) useCustomIdProfitRules.value = false
  idProfitDraftRules.value = idProfitRules.value.map((rule) => ({ ...rule }))
  idDialogOpenedBySwitch.value = false
}

function loadSkuRuleDraft() {
  const rules = skuRulesConfigured.value ? appliedSkuRules.value : createDefaultSkuRules()
  setKeywords.value = rules.set_keywords.filter(Boolean)
  includeEmptySetKeyword.value = rules.set_keywords.includes('')
  setMappings.value = rules.set_mappings.map((item) => ({ ...item }))
  singleRules.value = cloneSingleRules(rules.single_rules)
}

function openSkuRulesDialog(fromSwitch = false) {
  dialogOpenedBySwitch.value = fromSwitch
  loadSkuRuleDraft()
  skuRulesDialogVisible.value = true
}

function handleSkuRulesToggle(enabled: boolean) {
  if (enabled) openSkuRulesDialog(true)
  else {
    skuRulesDialogVisible.value = false
    skuPreview.value = null
  }
}

function confirmSkuRules() {
  if (!skuRulesValid.value) return
  appliedSkuRules.value = {
    ...draftSkuRules.value,
    set_keywords: [...draftSkuRules.value.set_keywords],
    set_mappings: draftSkuRules.value.set_mappings.map((item) => ({ ...item })),
  }
  skuRulesConfigured.value = true
  useCustomSkuRules.value = true
  skuPreview.value = null
  dialogOpenedBySwitch.value = false
  skuRulesDialogVisible.value = false
  notifySuccess('自定义 SKC 规则已应用')
}

function closeSkuRulesDialog() {
  if (dialogOpenedBySwitch.value) useCustomSkuRules.value = false
  dialogOpenedBySwitch.value = false
}

function addSetMapping() {
  setMappings.value.push({ pattern: '', pieces: 4 })
}

function removeSetMapping(index: number) {
  setMappings.value.splice(index, 1)
}

let previewRequestId = 0

async function fetchPreview(page = previewPage.value) {
  const file = files.value[0]?.raw
  if (!file || !canPreview.value) return false
  const requestId = ++previewRequestId
  previewLoading.value = true
  try {
    const payload = await previewActivitySkuRules(
      file,
      useCustomSkuRules.value ? appliedSkuRules.value : undefined,
      regionCode.value,
      useCustomIdProfitRules.value ? idProfitRules.value : undefined,
      {
        page,
        pageSize: previewPageSize.value,
        resultFilter: previewFilter.value || null,
        siteFilter: previewSite.value || null,
      },
      isInventoryCostMode.value
        ? { min: Number(costProfitMin.value ?? 0), max: costProfitMax.value }
        : undefined,
    )
    if (requestId !== previewRequestId) return false  // 已有更新的请求，丢弃过期响应
    skuPreview.value = payload
    previewPage.value = payload.page
    // 重新预览后丢弃已经不在列表里的勾选（换文件、改识别规则、切区域品类都会走这里）
    const available = new Set((payload.unrecognized_skcs || []).map((item) => item.skc))
    dropUnrecognizedSkcs.value = dropUnrecognizedSkcs.value.filter((skc) => available.has(skc))
    return true
  } catch (error) {
    if (requestId === previewRequestId) notifyError(error)
    return false
  } finally {
    if (requestId === previewRequestId) previewLoading.value = false
  }
}

async function previewSkuRules() {
  const file = files.value[0]?.raw
  if (!file || !canPreview.value) return
  previewing.value = true
  try {
    previewPage.value = 1
    previewFilter.value = ''
    previewSite.value = ''
    if (!await fetchPreview(1)) return
    previewDialogVisible.value = true
    // 请求成功但表里没有数据行属于正常情况（如整表为空），不再误报成后台版本不一致
    if (skuPreview.value?.total_rows) {
      notifySuccess(isInventoryCostMode.value ? 'SKU成本核算预览已更新' : 'SKC识别预览已更新')
    } else {
      notifyWarning(
        isInventoryCostMode.value
          ? '当前表没有可预览的数据行，请检查 SKU货号与活动申报价格列'
          : '当前表没有可预览的数据行，请检查 SKC货号与活动申报价格列',
      )
    }
  } finally {
    previewing.value = false
  }
}

function previewPageChanged(page: number) {
  previewPage.value = page
  void fetchPreview(page)
}

function previewPageSizeChanged(size: number) {
  previewPageSize.value = size
  previewPage.value = 1
  void fetchPreview(1)
}

function previewFilterChanged() {
  previewPage.value = 1
  void fetchPreview(1)
}

function previewSiteChanged() {
  previewPage.value = 1
  void fetchPreview(1)
}

function selectAllUnrecognizedSkcs() {
  dropUnrecognizedSkcs.value = unrecognizedSkcs.value.map((item) => item.skc)
}

function clearUnrecognizedSkcs() {
  dropUnrecognizedSkcs.value = []
}

function resetUnrecognizedSelection() {
  dropUnrecognizedSkcs.value = []
  dropAllUnrecognized.value = true
}

// 空 SKC 在聚合里是空字符串，界面上要给出可读文案而不是一片空白
function unrecognizedSkcLabel(skc: string) {
  return skc ? skc : '（SKC货号为空）'
}

// 兼容旧后端：缺少 rows 时只显示行数，避免整块面板渲染失败
function unrecognizedRowsText(item: { count: number; rows?: number[]; rows_truncated?: boolean }) {
  const rows = item.rows || []
  if (!rows.length) return `${item.count} 行`
  return `${item.count} 行 · 行号 ${rows.join('、')}${item.rows_truncated ? ' 等' : ''}`
}

function previewPriceRange(item: ActivitySkuPreviewItem) {
  const low = item.final_price_low
  const high = item.final_price_high
  // 兼容旧后端：字段缺失（undefined）时不要继续调 toFixed，否则整块表格渲染失败
  if (typeof low !== 'number' || typeof high !== 'number') return '-'
  if (item.action === '不变' || Math.abs(low - high) < 0.000001) return `¥${low.toFixed(2)}`
  return `¥${low.toFixed(2)} ~ ¥${high.toFixed(2)}`
}

// 金额格式化：字段缺失/非数值一律显示 '-'，避免模板里直接 toFixed 抛异常
function formatMoney(value: unknown) {
  return typeof value === 'number' && Number.isFinite(value) ? `¥${value.toFixed(2)}` : '-'
}

function previewActionType(action: ActivitySkuPreviewItem['action']) {
  if (action === '将被删除' || action === '无法识别') return 'danger'
  if (action === '不变') return 'info'
  if (action === '调整') return 'warning'
  return 'success'
}

function previewValue(item: ActivitySkuPreviewItem) {
  if (item.value === null || item.value === undefined) return '-'
  return item.result === '套装' ? `${item.value}件` : `¥${item.value.toFixed(2)}`
}

function previewTagType(result: ActivitySkuPreviewItem['result']) {
  if (result === '无法识别') return 'danger'
  return result === '套装' ? 'warning' : 'success'
}

function mergeTask(incoming: ActivityTaskItem) {
  task.value = incoming
}

async function loadActiveTask() {
  loadingTask.value = true
  try {
    const serverTasks = await getActivityTasks()
    const active = serverTasks.find((item) => item.status === 'queued' || item.status === 'running')
    if (active) mergeTask(active)
    else if (task.value) mergeTask(await getActivityTask(task.value.id))
    if (isActiveTask.value) startPolling()
    else stopPolling()
  } catch (error) {
    notifyError(error)
  } finally {
    loadingTask.value = false
  }
}

async function refreshActiveTask() {
  if (!task.value || !isActiveTask.value) {
    stopPolling()
    return
  }
  try {
    mergeTask(await getActivityTask(task.value.id))
  } catch {
    // 轮询临时失败时保留当前任务展示。
  }
  if (!isActiveTask.value) stopPolling()
}

function startPolling() {
  if (pollTimer || !isActiveTask.value) return
  pollTimer = setInterval(() => { void refreshActiveTask() }, 1200)
}

function stopPolling() {
  if (pollTimer) clearInterval(pollTimer)
  pollTimer = undefined
}

async function submit() {
  const file = files.value[0]?.raw
  if (!file) return
  loading.value = true
  const summary = isInventoryCostMode.value ? costProfitSummary.value : dropSummary.value
  try {
    mergeTask(await processBulkActivity(
      file,
      regionCode.value,
      useCustomUplift.value ? customUpliftLimit.value : undefined,
      useCustomSkuRules.value ? appliedSkuRules.value : undefined,
      useCustomIdProfitRules.value ? idProfitRules.value : undefined,
      {
        // 默认「删除全部」；取消后只删勾选到的 SKC，全不勾 = 行原样保留
        skcs: dropAllUnrecognized.value ? undefined : [...dropUnrecognizedSkcs.value],
        all: dropAllUnrecognized.value,
        keep: !dropAllUnrecognized.value && !dropUnrecognizedSkcs.value.length,
      },
      isInventoryCostMode.value
        ? { min: Number(costProfitMin.value ?? 0), max: costProfitMax.value }
        : undefined,
    ))
    files.value = []
    useCustomUplift.value = false
    customUpliftLimit.value = defaultUpliftLimit.value
    costProfitMin.value = defaultCostProfitMin.value
    costProfitMax.value = defaultCostProfitMax.value
    useCustomSkuRules.value = false
    resetSkuRules()
    resetIdProfitRules()
    resetUnrecognizedSelection()
    startPolling()
    notifySuccess(summary ? `任务已提交，后台正在处理（${summary}）` : '任务已提交，后台正在处理')
  } catch (error) {
    notifyError(error)
  } finally {
    loading.value = false
  }
}

function reset() {
  files.value = []
  useCustomUplift.value = false
  customUpliftLimit.value = defaultUpliftLimit.value
  costProfitMin.value = defaultCostProfitMin.value
  costProfitMax.value = defaultCostProfitMax.value
  useCustomSkuRules.value = false
  resetSkuRules()
  resetIdProfitRules()
  previewFilter.value = ''
  previewSite.value = ''
  resetUnrecognizedSelection()
}

async function loadRegionDefaults(code: string) {
  if (!code) return
  try {
    const settings = await getSettings(code)
    activityPricingMode.value = settings.activity.pricing_mode || 'standard'
    defaultUpliftLimit.value = settings.activity.uplift_limit
    customUpliftLimit.value = settings.activity.uplift_limit
    defaultCostProfitMin.value = settings.activity.cost_profit_percent_min ?? 0
    defaultCostProfitMax.value = settings.activity.cost_profit_percent_max ?? null
    costProfitMin.value = defaultCostProfitMin.value
    costProfitMax.value = defaultCostProfitMax.value
    defaultSkuRules.value = {
      ...settings.activity.default_skc_rules,
      set_keywords: [...settings.activity.default_skc_rules.set_keywords],
      set_mappings: settings.activity.default_skc_rules.set_mappings.map((item) => ({ ...item })),
    }
    defaultIdProfitRules.value = settings.activity.id_profit_rules.map((rule) => ({
      ...rule,
      id_type: isInventoryCostMode.value ? 'SKU' : rule.id_type,
    }))
    resetSkuRules()
  } catch (error) {
    notifyError(error)
  }
}

async function bootstrap() {
  try {
    await Promise.all([loadActiveTask(), loadRegionDefaults(regionCode.value)])
  } catch (error) {
    notifyError(error)
  }
}

watch(regionCode, (code) => { void loadRegionDefaults(code) })
onMounted(bootstrap)
onActivated(() => { void loadActiveTask() })
onBeforeUnmount(stopPolling)
</script>

<template>
  <el-alert
    v-if="regionOptionsLoaded && !regionCode"
    type="warning"
    :closable="false"
    show-icon
    title="当前公司没有可用于批量活动的区域"
    description="请管理员先在「区域设置」中创建区域、指定主区域并启用批量活动。"
    style="margin-bottom: 12px"
  />
  <CostRules mode="activity" :region-code="regionCode" />

  <section class="section-band activity-upload-panel">
    <div class="section-heading">
      <div>
        <h2>上传报名商品表</h2>
      </div>
      <el-button :icon="RefreshRight" :disabled="loading" @click="reset">重置</el-button>
    </div>

    <FileUploadCard
      v-model="files"
      title="报名商品信息表"
      :disabled="loading || isActiveTask"
      @change="fileChanged"
    />

    <div class="activity-task-config">
      <div class="activity-task-config__head">
        <div>
          <strong>本次任务参数</strong>
        </div>
        <el-tag size="small" effect="plain" round>{{ isInventoryCostMode ? 'SKU成本模式' : '标准模式' }}</el-tag>
      </div>
      <div class="activity-settings-row" :class="{ 'is-cost-mode': isInventoryCostMode }">
      <div v-if="!isInventoryCostMode" class="activity-custom-settings">
        <div class="activity-setting-copy">
          <strong>本次任务自定义浮动上限</strong>
        </div>
        <el-switch v-model="useCustomUplift" class="activity-setting-switch" :width="45" aria-label="启用自定义浮动上限" />
        <el-input-number v-model="customUpliftLimit" :disabled="!useCustomUplift" :min="0" :max="1000" :precision="2" :step="0.1" controls-position="right" />
      </div>
      <div class="activity-id-profit-entry" :class="{ 'is-active': useCustomIdProfitRules }">
        <div class="activity-setting-copy">
          <strong>{{ isInventoryCostMode ? '本次任务 SKU 利润率条件' : '本次任务 ID 利润条件' }}</strong>
          <span>{{ useCustomIdProfitRules ? idProfitRulesSummary : `默认 ${defaultIdProfitRules.length} 条` }}</span>
        </div>
        <el-switch v-model="useCustomIdProfitRules" class="activity-setting-switch" :width="45" :aria-label="isInventoryCostMode ? '启用本次任务 SKU 利润率条件' : '启用本次任务 ID 利润条件'" @change="handleIdProfitToggle" />
        <el-button type="primary" plain :disabled="!useCustomIdProfitRules" @click="openIdProfitDialog(false)">设置条件</el-button>
      </div>
      <div v-if="isInventoryCostMode" class="activity-custom-settings activity-cost-profit-settings">
        <div class="activity-setting-copy">
          <strong>本次任务 SKU 成本利润率</strong>
        </div>
        <div class="activity-cost-profit-inputs">
          <label class="activity-profit-field">
            <span class="activity-profit-field__label">最低利润率</span>
            <div class="activity-profit-field__control">
              <el-input-number v-model="costProfitMin" :min="0" :max="1000" :precision="2" :controls="false" />
              <span>%</span>
            </div>
          </label>
          <label class="activity-profit-field">
            <span class="activity-profit-field__label">最高利润率</span>
            <div class="activity-profit-field__control">
              <el-input-number
                :model-value="costProfitMax ?? undefined"
                :min="costProfitMin"
                :max="1000"
                :precision="2"
                :controls="false"
                placeholder="留空"
                @update:model-value="(value: number | undefined) => costProfitMax = value ?? null"
              />
              <span>%</span>
            </div>
          </label>
        </div>
      </div>
      </div>
    </div>

    <div v-if="!isInventoryCostMode" class="activity-custom-settings activity-skc-settings-heading">
      <div class="activity-setting-copy">
        <strong>本次任务自定义 SKC 格式</strong>
      </div>
      <el-switch
        v-model="useCustomSkuRules"
        class="activity-setting-switch"
        :width="45"
        aria-label="启用自定义 SKC 格式"
        @change="handleSkuRulesToggle"
      />
    </div>

    <div v-if="!isInventoryCostMode && useCustomSkuRules && skuRulesConfigured" class="activity-skc-summary">
      <div class="activity-skc-summary-heading">
        <div><strong>已应用的 SKC 规则</strong></div>
        <el-button type="primary" plain @click="openSkuRulesDialog(false)">修改规则</el-button>
      </div>
      <dl class="activity-skc-summary-list">
        <div v-if="hasSetPieces"><dt>套装标识</dt><dd>{{ appliedSetKeywords.length ? appliedSetKeywords.join('、') : '未设置' }}</dd></div>
        <div v-if="hasSetPieces"><dt>固定映射</dt><dd>{{ appliedMappings.length ? appliedMappings.join('；') : '未设置' }}</dd></div>
        <div><dt>单品货值</dt><dd>{{ appliedSingleRule }}</dd></div>
        <div v-if="!hasSetPieces"><dt>套装规则</dt><dd>当前品类无套装档位，仅按单品规则识别</dd></div>
      </dl>
    </div>

    <el-dialog
      v-model="idProfitDialogVisible"
      :title="isInventoryCostMode ? '设置本次任务 SKU 利润率条件' : '设置本次任务 ID 利润条件'"
      width="min(720px, calc(100vw - 32px))"
      class="activity-id-profit-dialog"
      :close-on-click-modal="false"
      destroy-on-close
      @closed="closeIdProfitDialog"
    >
      <!-- 我的预设：存下来下次一键套用 -->
      <div class="activity-preset-bar">
        <div class="activity-preset-bar__head">
          <strong>我的预设</strong>
        </div>
        <div class="activity-preset-bar__body">
          <el-select
            v-model="selectedPresetId"
            class="activity-preset-select"
            placeholder="选择已保存的预设"
            clearable
            size="small"
            :disabled="!profitPresets.length"
          >
            <el-option
              v-for="preset in profitPresets"
              :key="preset.id"
              :label="`${preset.name}（${preset.rules.length} 条）`"
              :value="preset.id"
            />
          </el-select>
          <el-button size="small" type="primary" :disabled="!selectedPresetId" @click="applyProfitPreset(selectedPresetId)">套用</el-button>
          <el-button size="small" :icon="EditPen" :loading="presetSaving" :disabled="!selectedPresetId" @click="saveProfitPreset('update')">更新</el-button>
          <el-button size="small" :icon="Plus" :loading="presetSaving" @click="saveProfitPreset('new')">保存为新预设</el-button>
          <el-button size="small" :icon="Delete" type="danger" plain :loading="presetSaving" :disabled="!selectedPresetId" @click="removeProfitPreset">删除</el-button>
        </div>
      </div>

      <div class="activity-id-profit-form">
        <div class="activity-id-profit-form-heading">
          <strong>批量添加条件</strong>
        </div>
        <div class="activity-id-profit-form-grid">
          <label><span>{{ isInventoryCostMode ? '匹配字段' : 'ID 类型' }}</span><el-select v-model="idRuleDraftType" :disabled="isInventoryCostMode"><el-option v-for="type in idRuleTypes" :key="type" :label="type === 'SKU' && isInventoryCostMode ? 'SKU货号' : `${type} ID`" :value="type" /></el-select></label>
          <label>
            <span>{{ isInventoryCostMode ? '利润率' : '利润调整' }}</span>
            <el-input-number v-model="idRuleDraftProfit" :min="isInventoryCostMode ? 0 : -100000" :max="isInventoryCostMode ? 1000 : 100000" :precision="2" controls-position="right">
              <template v-if="isInventoryCostMode" #suffix>%</template>
            </el-input-number>
          </label>
        </div>
        <label class="activity-id-profit-textarea"><span>{{ isInventoryCostMode ? 'SKU货号' : '商品 ID' }}</span><el-input v-model="idRuleDraftIds" type="textarea" :rows="4" :placeholder="isInventoryCostMode ? '例如：\nK111-260725MC-1\nK71-240520-01-PK' : '例如：\n1169783790\n4248497589\n5878227564'" /></label>
        <el-button type="primary" :icon="Plus" @click="addIdProfitDraftRules">添加到条件列表</el-button>
      </div>
      <div class="activity-id-profit-current">
        <div class="activity-id-profit-heading-row"><div><strong>当前草稿条件（{{ idProfitDraftRules.length }}）</strong></div></div>
        <div v-if="idProfitDraftRules.length" class="activity-id-profit-list">
          <div v-for="(rule, index) in idProfitDraftRules" :key="`${rule.id_type}-${rule.id}-${index}`" class="activity-id-profit-row">
            <el-tag size="small" effect="plain">{{ isInventoryCostMode ? 'SKU货号' : `${rule.id_type} ID` }}</el-tag>
            <span class="activity-id-profit-value">{{ rule.id }}</span>
            <span class="activity-id-profit-label">{{ isInventoryCostMode ? '利润率' : '利润' }} {{ rule.profit >= 0 ? '+' : '' }}{{ rule.profit.toFixed(2) }}{{ isInventoryCostMode ? '%' : '' }}</span>
            <el-button link type="danger" :icon="Delete" aria-label="删除 ID 利润条件" @click="removeIdProfitRule(index)" />
          </div>
        </div>
        <el-empty v-else :image-size="42" description="暂无条件" />
      </div>
      <template #footer>
        <el-button @click="cancelIdProfitDialog">取消</el-button>
        <el-button type="primary" :disabled="!idProfitDraftRules.length" @click="applyIdProfitDraftRules">确认应用</el-button>
      </template>
    </el-dialog>

    <div class="activity-preview-actions">
      <el-button type="primary" plain :loading="previewing" :disabled="!canPreview" @click="previewSkuRules">{{ isInventoryCostMode ? '预览核算结果' : '预览识别结果' }}</el-button>
      <el-checkbox v-if="!isInventoryCostMode" v-model="dropAllUnrecognized">删除无法识别的 SKC 所在行</el-checkbox>
    </div>

    <el-dialog
      v-model="skuRulesDialogVisible"
      title="设置自定义 SKC 格式"
      width="min(880px, calc(100vw - 32px))"
      class="activity-skc-dialog"
      :close-on-click-modal="false"
      destroy-on-close
      @closed="closeSkuRulesDialog"
    >
      <div class="activity-rule-grid">
        <section v-if="hasSetPieces" class="activity-rule-section">
          <div class="activity-rule-title">
            <div><strong>套装识别规则</strong><span>按固定映射、套装标识的顺序识别</span></div>
          </div>
          <label class="activity-rule-field">
            <span>套装标识</span>
            <el-select v-model="setKeywords" multiple filterable allow-create default-first-option placeholder="输入标识后按回车添加">
              <el-option v-for="keyword in keywordOptions" :key="keyword" :label="keyword" :value="keyword" />
            </el-select>
          </label>
          <el-checkbox v-model="includeEmptySetKeyword">套装标识为空（从货号末尾提取件数）</el-checkbox>
          <el-alert v-if="includeEmptySetKeyword" type="warning" :closable="false" show-icon :title="`空标识会优先把末尾为 ${supportedSetPieces.join('/')} 的货号识别为套装`" />

          <div class="activity-mapping-heading">
            <span>固定映射</span>
            <el-button link type="primary" :icon="Plus" @click="addSetMapping">增加映射</el-button>
          </div>
          <div v-if="setMappings.length" class="activity-mapping-list">
            <div v-for="(mapping, index) in setMappings" :key="index" class="activity-mapping-row">
              <el-input v-model="mapping.pattern" placeholder="例如：四件组合" maxlength="64" />
              <el-select v-model="mapping.pieces" aria-label="套装件数">
                <el-option v-for="pieces in supportedSetPieces" :key="pieces" :label="`${pieces}件套`" :value="pieces" />
              </el-select>
              <el-button link type="danger" :icon="Delete" aria-label="删除固定映射" @click="removeSetMapping(index)" />
            </div>
          </div>
          <el-empty v-else :image-size="42" description="暂无固定映射" />
        </section>
        <section v-else class="activity-rule-section">
          <div class="activity-rule-title">
            <div><strong>套装识别规则</strong><span>当前品类无套装档位</span></div>
          </div>
          <el-alert type="info" :closable="false" show-icon title="该品类为无套装型，所有货号按单品规则提取货值" />
        </section>

        <section class="activity-rule-section">
          <div class="activity-rule-title">
            <div><strong>单品货值提取规则</strong><span>套装未匹配时，按从上到下的顺序依次尝试</span></div>
            <el-button link type="primary" :icon="Plus" :disabled="singleRules.length >= 20" @click="addSingleRule">增加规则</el-button>
          </div>
          <div v-if="singleRules.length" class="activity-single-rule-list">
            <div v-for="(rule, index) in singleRules" :key="index" class="activity-single-rule-row">
              <span class="activity-single-rule-order">{{ index + 1 }}</span>
              <el-select v-model="rule.mode" aria-label="单品货值提取方式">
                <el-option label="第一个分隔符前的数字（5-MB131-A → 5）" value="first_segment" />
                <el-option label="最后一个分隔符后的数字（MB131-A-5 → 5）" value="last_segment" />
                <el-option label="指定文字后的数字（MB131-price17.1 → 17.1）" value="after_marker" />
              </el-select>
              <el-input
                v-if="rule.mode === 'after_marker'"
                v-model="rule.marker"
                maxlength="32"
                placeholder="指定文字，例如：price"
              />
              <el-input v-else v-model="rule.delimiter" maxlength="10" placeholder="分隔符，例如：-" />
              <el-button link type="danger" :icon="Delete" :disabled="singleRules.length <= 1" aria-label="删除该规则" @click="removeSingleRule(index)" />
            </div>
          </div>
          <el-empty v-else :image-size="42" description="至少需要一条规则" />
          <p v-if="singleRules.length > 1" class="activity-rule-hint">多条规则按顺序尝试，命中第一条即停止；前置规则若误匹配，后面的规则不会再执行。</p>
        </section>
      </div>
      <template #footer>
        <el-button @click="skuRulesDialogVisible = false">取消</el-button>
        <el-button type="primary" :disabled="!skuRulesValid" @click="confirmSkuRules">确认使用</el-button>
      </template>
    </el-dialog>
    <el-dialog
      v-model="previewDialogVisible"
      :title="isInventoryCostMode ? 'SKU 成本核算预览' : 'SKC 识别预览'"
      width="min(1100px, calc(100vw - 32px))"
      class="activity-preview-dialog"
      append-to-body
      destroy-on-close
    >
      <div v-if="skuPreview" v-loading="previewLoading" class="activity-sku-preview">
        <div class="activity-preview-summary">
          <span>有效数据 <strong>{{ skuPreview.total_rows }}</strong></span>
          <span>单品 <strong>{{ skuPreview.single_rows }}</strong></span>
          <span>套装 <strong>{{ skuPreview.set_rows }}</strong></span>
          <span :class="{ danger: skuPreview.unrecognized_rows > 0 }">无法识别 <strong>{{ skuPreview.unrecognized_rows }}</strong></span>
        </div>
        <div class="activity-preview-toolbar">
          <el-select
            v-if="previewSiteOptions.length"
            v-model="previewSite"
            class="activity-preview-filter"
            placeholder="全部站点"
            clearable
            aria-label="站点筛选"
            @change="previewSiteChanged"
            @clear="previewSiteChanged"
          >
            <el-option v-for="site in previewSiteOptions" :key="site" :label="site" :value="site" />
          </el-select>
          <el-select
            v-model="previewFilter"
            class="activity-preview-filter"
            placeholder="全部明细"
            clearable
            aria-label="明细筛选"
            @change="previewFilterChanged"
            @clear="previewFilterChanged"
          >
            <el-option v-for="option in previewFilterOptions" :key="option" :label="`只看${option}`" :value="option" />
          </el-select>
        </div>
        <div v-if="!isInventoryCostMode && unrecognizedRowCount > 0" class="activity-unrecognized">
          <div class="activity-unrecognized-head">
            <p class="activity-unrecognized-title">
              识别不到 <strong>{{ unrecognizedSkcTotal }}</strong> 个 SKC，共 <strong>{{ unrecognizedRowCount }}</strong> 行。
              <span v-if="blankSkcRowCount" class="activity-unrecognized-warn">其中 {{ blankSkcRowCount }} 行因 SKC货号为空而无法识别（已单独列出）。</span>
              <span>{{ dropAllUnrecognized ? '默认删除这些行；取消下方勾选可改为只删勾选项或原样保留。' : '提交时只删除勾选的 SKC 所在行，其余无法识别行原样保留。' }}</span>
            </p>
            <div class="activity-unrecognized-tools">
              <el-input
                v-model="unrecognizedSearch"
                size="small"
                placeholder="按货号搜索..."
                clearable
                :prefix-icon="Search"
                style="width: 150px; margin-right: 6px;"
              />
              <el-button size="small" text :disabled="dropAllUnrecognized || !unrecognizedSkcs.length" @click="selectAllUnrecognizedSkcs">全选</el-button>
              <el-button size="small" text :disabled="dropAllUnrecognized || !dropUnrecognizedSkcs.length" @click="clearUnrecognizedSkcs">清空</el-button>
              <span class="activity-unrecognized-picked">{{ dropPickText }}</span>
            </div>
          </div>
          <el-checkbox-group v-model="dropUnrecognizedSkcs" :disabled="dropAllUnrecognized" class="activity-unrecognized-list">
            <el-checkbox v-for="item in filteredUnrecognizedSkcs" :key="item.skc" :value="item.skc" class="activity-unrecognized-item">
              <span v-if="!item.skc" class="activity-unrecognized-skc activity-unrecognized-empty-skc">（SKC货号为空）</span>
              <CopyableText v-else :text="item.skc" class="activity-unrecognized-skc" />
              <span class="activity-unrecognized-meta">{{ unrecognizedRowsText(item) }}</span>
            </el-checkbox>
          </el-checkbox-group>
          <div class="activity-unrecognized-foot">
            <el-checkbox v-model="dropAllUnrecognized">删除全部无法识别的 SKC 所在行（默认）</el-checkbox>
            <span v-if="unrecognizedSkcsTruncated" class="activity-unrecognized-warn">
              列表最多显示 {{ unrecognizedSkcs.length }} 个（共 {{ unrecognizedSkcTotal }} 个），其余请用上面的「删除全部」。
            </span>
          </div>
        </div>
        <div class="activity-preview-table-wrap">
          <el-table :data="previewItems" height="100%" stripe scrollbar-always-on>
            <el-table-column prop="row" label="行号" width="72" />
            <el-table-column :label="isInventoryCostMode ? 'SKU货号' : 'SKC货号'" min-width="220">
              <template #default="scope">
                <span v-if="!(isInventoryCostMode ? scope.row.lookup_sku : scope.row.skc)" class="table-muted">（空）</span>
                <CopyableText v-else :text="isInventoryCostMode ? scope.row.lookup_sku : scope.row.skc" />
              </template>
            </el-table-column>
            <el-table-column v-if="isInventoryCostMode" label="站点" width="90">
              <template #default="scope">{{ scope.row.country || '-' }}</template>
            </el-table-column>
            <el-table-column label="识别结果" width="100">
              <template #default="scope"><el-tag :type="previewTagType(scope.row.result)" size="small">{{ scope.row.result }}</el-tag></template>
            </el-table-column>
            <el-table-column :label="isInventoryCostMode ? '成本价' : '货值/件数'" width="110" align="right" header-align="right">
              <template #default="scope"><span class="tabular-num">{{ previewValue(scope.row) }}</span></template>
            </el-table-column>
            <el-table-column label="申报价" width="110" align="right" header-align="right">
              <template #default="scope">
                <span class="tabular-num" :class="{ 'price-strikethrough': scope.row.action === '将被删除' }">
                  {{ formatMoney(scope.row.reference_price) }}
                </span>
              </template>
            </el-table-column>
            <el-table-column :label="isInventoryCostMode ? '最低利润价' : '基础活动价'" width="120" align="right" header-align="right">
              <template #default="scope"><span class="tabular-num">{{ formatMoney(scope.row.base_price) }}</span></template>
            </el-table-column>
            <el-table-column :label="isInventoryCostMode ? 'SKU货号利润率' : 'ID利润调整'" width="170">
              <template #default="scope">
                <template v-if="isInventoryCostMode">
                  <span v-if="scope.row.matched_id_type && scope.row.matched_profit_percent !== null && scope.row.matched_profit_percent !== undefined" class="tabular-num">{{ scope.row.matched_id }} · {{ scope.row.matched_profit_percent.toFixed(2) }}%</span>
                  <span v-else>-</span>
                </template>
                <template v-else>
                  <span v-if="scope.row.matched_id_type" class="tabular-num">{{ scope.row.matched_id_type }} {{ scope.row.profit_adjustment >= 0 ? '+' : '' }}{{ scope.row.profit_adjustment.toFixed(2) }}</span>
                  <span v-else>-</span>
                </template>
              </template>
            </el-table-column>
            <el-table-column label="处理动作" width="110">
              <template #default="scope"><el-tag v-if="scope.row.action" :type="previewActionType(scope.row.action)" size="small" effect="plain">{{ scope.row.action }}</el-tag><span v-else>-</span></template>
            </el-table-column>
            <el-table-column label="调整后活动价" min-width="190" align="right" header-align="right">
              <template #default="scope">
                <div v-if="scope.row.action === '将被删除'" style="color: var(--danger, #d92d20); font-size: 12px;">
                  {{ scope.row.reason || '低价删除' }}
                </div>
                <div v-else-if="scope.row.action === '上浮'" style="display: inline-flex; align-items: center; gap: 6px;">
                  <span class="price-final-highlight">{{ previewPriceRange(scope.row) }}</span>
                  <span class="price-tag-uplift">上浮</span>
                </div>
                <div v-else-if="scope.row.action === '调整'" style="display: inline-flex; align-items: center; gap: 6px;">
                  <span class="price-final-highlight">{{ previewPriceRange(scope.row) }}</span>
                  <span class="price-tag-uplift">调整</span>
                </div>
                <div v-else>
                  <span class="tabular-num">{{ previewPriceRange(scope.row) }}</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column prop="method" label="识别依据" min-width="200" show-overflow-tooltip />
          </el-table>
        </div>
      </div>
      <el-empty v-else description="暂无预览数据" />
      <template #footer>
        <div class="activity-preview-footer">
          <el-pagination
            v-model:current-page="previewPage"
            v-model:page-size="previewPageSize"
            :total="previewTotal"
            :page-sizes="[50, 100, 200, 500]"
            layout="total, sizes, prev, pager, next, jumper"
            :disabled="previewLoading"
            background
            @current-change="previewPageChanged"
            @size-change="previewPageSizeChanged"
          />
          <el-button @click="previewDialogVisible = false">关闭</el-button>
        </div>
      </template>
    </el-dialog>
    <div class="action-row left">
      <el-button type="primary" :loading="loading" :disabled="!canSubmit" @click="submit">提交处理任务</el-button>
      <el-button :icon="RefreshRight" :loading="loadingTask" @click="loadActiveTask">刷新任务状态</el-button>
    </div>
  </section>

  <section v-if="task" class="section-band task-panel">
    <div class="section-heading">
      <div>
        <h2>任务进度</h2>
        <p>
          <el-tag size="small" effect="plain">{{ task.region_name }}</el-tag>
          <span class="mono">{{ task.filename }}</span>
          <CopyableText :text="task.id" tooltip="点击复制任务ID" />
        </p>
      </div>
      <el-tag :type="task.status === 'completed' ? 'success' : task.status === 'failed' ? 'danger' : 'primary'">
        {{ task.message }}
      </el-tag>
    </div>
    <el-progress :percentage="task.progress" :status="task.status === 'failed' ? 'exception' : task.status === 'completed' ? 'success' : undefined" />

    <div v-if="hasTaskStats" class="metric-strip activity-metrics">
      <div><span>处理行数</span><strong>{{ task.stats.processed_rows }}</strong></div>
      <div><span>{{ isInventoryCostMode ? '调整行数' : '替换行数' }}</span><strong>{{ task.stats.updated_rows }}</strong></div>
      <div><span>保留行数</span><strong>{{ task.stats.unchanged_rows }}</strong></div>
      <div><span>删除行数</span><strong>{{ task.stats.removed_rows }}</strong></div>
      <div v-if="!isInventoryCostMode"><span>命中 ID 条件</span><strong>{{ task.stats.id_profit_rule_matches || 0 }}</strong></div>
      <div v-if="isInventoryCostMode && task.stats.id_profit_rule_matches"><span>命中 SKU货号条件</span><strong>{{ task.stats.id_profit_rule_matches }}</strong></div>
      <div v-if="task.stats.removed_low_price_rows"><span>低价删除</span><strong>{{ task.stats.removed_low_price_rows }}</strong></div>
      <div v-if="task.stats.removed_missing_cost_rows"><span>缺少成本删除</span><strong>{{ task.stats.removed_missing_cost_rows }}</strong></div>
      <div v-if="task.stats.dropped_unrecognized_rows"><span>删除无法识别行</span><strong>{{ task.stats.dropped_unrecognized_rows }}</strong></div>
    </div>

    <div class="modern-log-window">
      <div class="modern-log-header">
        <div class="modern-log-dots">
          <span class="dot-red" />
          <span class="dot-yellow" />
          <span class="dot-green" />
          <span class="modern-log-title">任务执行日志</span>
        </div>
        <div class="modern-log-tools">
          <el-button text size="small" :icon="CopyDocument" @click="copyAllLogs">复制日志</el-button>
          <el-button text size="small" :icon="showLogs ? ArrowUp : ArrowDown" @click="showLogs = !showLogs">
            {{ showLogs ? '收起' : '展开' }}
          </el-button>
        </div>
      </div>
      <div v-show="showLogs" class="modern-log-content" aria-live="polite">
        <div v-for="(line, index) in logLines" :key="index" class="log-row">{{ line }}</div>
      </div>
    </div>

    <div v-if="task.download_ready" class="action-row left">
      <el-button type="success" :icon="Download" tag="a" :href="activityDownloadUrl(task.id)">下载结果</el-button>
    </div>
  </section>
</template>
