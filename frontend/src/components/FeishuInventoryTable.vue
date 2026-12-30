<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Picture } from '@element-plus/icons-vue'
import type { SkuResult } from '../types'
import { formatFeishuField, imagePreviewUrl, isLinkValue, linkHref } from '../feishuFormat'
import CopyableText from './CopyableText.vue'

const props = defineProps<{
  items: SkuResult[]
  columns: string[]
  loading?: boolean
  storageKey?: string
  columnSortable?: boolean
  columnWidths?: Record<string, number>
  columnResizable?: boolean
  emptyText?: string
}>()

const emit = defineEmits<{
  detail: [item: SkuResult]
  reorder: [columns: string[]]
  resize: [payload: { column: string; width: number }]
}>()

const columnOrder = ref<string[]>([])
const dragColumn = ref<string | null>(null)
const dragOverColumn = ref<string | null>(null)
const tableWrapRef = ref<HTMLElement | null>(null)
const resizeGuideRef = ref<HTMLElement | null>(null)
let dragPointerX = 0
let autoScrollFrame: number | null = null
let resizeState: { column: string; startX: number; startWidth: number } | null = null
let resizeCursor = ''
let resizeUserSelect = ''

const storageName = computed(() => `temubox.feishu-column-order:${props.storageKey || 'default'}`)

function mergeOrder(base: string[], preferred: string[]) {
  const available = new Set(base)
  const ordered = preferred.filter((column) => available.has(column))
  const seen = new Set(ordered)
  return ordered.concat(base.filter((column) => !seen.has(column)))
}

function loadStoredOrder() {
  try {
    const raw = localStorage.getItem(storageName.value)
    const value = raw ? JSON.parse(raw) : []
    return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : []
  } catch {
    return []
  }
}

function persistStoredOrder(columns: string[]) {
  try {
    localStorage.setItem(storageName.value, JSON.stringify(columns))
  } catch {
    // localStorage 不可用时只在当前页面保留拖拽结果
  }
}

function syncColumns() {
  const base = props.columns.filter(Boolean)
  const firstFields = props.items.find((item) => item.fields && Object.keys(item.fields).length)?.fields
  const source = base.length ? base : (firstFields ? Object.keys(firstFields) : ['子SKU编码'])
  const next = mergeOrder(source, props.columnSortable ? loadStoredOrder() : [])
  if (JSON.stringify(next) !== JSON.stringify(columnOrder.value)) columnOrder.value = next
}

watch(() => props.columns, syncColumns, { immediate: true })
watch(() => props.storageKey, syncColumns)
watch(() => props.columnSortable, syncColumns)
watch(() => props.items, () => {
  if (!props.columns.length) syncColumns()
})

const effectiveColumns = computed(() => {
  const columns = columnOrder.value.filter(Boolean)
  if (columns.length) return columns
  return ['子SKU编码']
})

function getScrollContainer(): HTMLElement | null {
  const root = tableWrapRef.value
  if (!root) return null
  const candidates = [
    '.el-table__body-wrapper .el-scrollbar__wrap',
    '.el-table__body-wrapper',
    '.el-scrollbar__wrap',
  ]
  for (const selector of candidates) {
    const element = root.querySelector(selector)
    if (element instanceof HTMLElement) return element
  }
  return null
}

function stopAutoScroll() {
  if (autoScrollFrame !== null) {
    window.cancelAnimationFrame(autoScrollFrame)
    autoScrollFrame = null
  }
}

function startAutoScroll() {
  if (autoScrollFrame !== null) return
  const tick = () => {
    if (!dragColumn.value) {
      autoScrollFrame = null
      return
    }
    const root = tableWrapRef.value
    const scroller = getScrollContainer()
    if (root && scroller && dragPointerX > 0) {
      const rect = root.getBoundingClientRect()
      const edge = Math.min(96, rect.width / 4)
      if (dragPointerX <= rect.left + edge) {
        scroller.scrollLeft -= 18
      } else if (dragPointerX >= rect.right - edge) {
        scroller.scrollLeft += 18
      }
    }
    autoScrollFrame = window.requestAnimationFrame(tick)
  }
  autoScrollFrame = window.requestAnimationFrame(tick)
}

function onDragStart(column: string, event: DragEvent) {
  if (!props.columnSortable) return
  dragColumn.value = column
  dragOverColumn.value = null
  dragPointerX = event.clientX
  if (event.dataTransfer) {
    event.dataTransfer.effectAllowed = 'move'
    event.dataTransfer.setData('text/plain', column)
  }
  startAutoScroll()
}

function onDragOver(event: DragEvent) {
  event.preventDefault()
  dragPointerX = event.clientX
  if (event.dataTransfer) event.dataTransfer.dropEffect = 'move'
}

function onHeaderDragOver(column: string, event: DragEvent) {
  if (!props.columnSortable) return
  dragOverColumn.value = column
  onDragOver(event)
}

function onDrop(target: string, event: DragEvent) {
  event.preventDefault()
  if (!props.columnSortable) return
  const source = dragColumn.value || event.dataTransfer?.getData('text/plain') || ''
  dragColumn.value = null
  dragOverColumn.value = null
  stopAutoScroll()
  if (!source || source === target) return
  const from = columnOrder.value.indexOf(source)
  const to = columnOrder.value.indexOf(target)
  if (from < 0 || to < 0) return
  const next = [...columnOrder.value]
  const [moved] = next.splice(from, 1)
  next.splice(to, 0, moved)
  columnOrder.value = next
  persistStoredOrder(next)
  emit('reorder', next)
}

function onDragEnd() {
  dragColumn.value = null
  dragOverColumn.value = null
  stopAutoScroll()
}

function columnMinWidth(column: string) {
  return Math.min(280, Math.max(120, column.length * 16 + 40))
}

function columnWidth(column: string) {
  const width = props.columnWidths?.[column]
  return typeof width === 'number' && width >= 40 ? width : undefined
}

function onResizeStart(column: string, event: MouseEvent) {
  if (!props.columnResizable) return
  event.preventDefault()
  event.stopPropagation()
  const cell = (event.currentTarget as HTMLElement | null)?.closest('th')
  const startWidth = Math.max(
    40,
    Math.round(cell?.getBoundingClientRect().width || columnWidth(column) || columnMinWidth(column)),
  )
  resizeState = { column, startX: event.clientX, startWidth }
  const guide = resizeGuideRef.value
  if (guide) {
    const tableRect = tableWrapRef.value?.getBoundingClientRect()
    guide.style.display = 'block'
    guide.style.left = `${event.clientX}px`
    guide.style.top = `${tableRect?.top ?? 0}px`
    guide.style.height = `${tableRect?.height ?? 0}px`
  }
  resizeCursor = document.body.style.cursor
  resizeUserSelect = document.body.style.userSelect
  document.body.style.cursor = 'col-resize'
  document.body.style.userSelect = 'none'
  window.addEventListener('mousemove', onResizeMove)
  window.addEventListener('mouseup', onResizeEnd)
}

function onResizeMove(event: MouseEvent) {
  if (!resizeState) return
  const guide = resizeGuideRef.value
  if (guide) guide.style.left = `${event.clientX}px`
}

function cleanupResize() {
  if (!resizeState) return
  resizeState = null
  const guide = resizeGuideRef.value
  if (guide) guide.style.display = 'none'
  document.body.style.cursor = resizeCursor
  document.body.style.userSelect = resizeUserSelect
  window.removeEventListener('mousemove', onResizeMove)
  window.removeEventListener('mouseup', onResizeEnd)
}

function onResizeEnd(event: MouseEvent) {
  if (!resizeState) return
  const current = resizeState
  const width = Math.max(
    40,
    Math.min(1000, Math.round(current.startWidth + event.clientX - current.startX)),
  )
  cleanupResize()
  emit('resize', { column: current.column, width })
}

onBeforeUnmount(cleanupResize)

function isSkuColumn(column: string) {
  return ['子SKU编码', 'SKU编码', 'SKU', 'sku'].includes(column)
}

function cellText(row: SkuResult, column: string) {
  if (row.fields && column in row.fields) {
    return formatFeishuField(column, row.fields[column] || '') || '-'
  }
  if (isSkuColumn(column)) return row.sku || '-'
  return '-'
}

interface DisplayCell {
  text: string
  imageUrl: string
  link: string
  copyable: boolean
  empty: boolean
}

interface DisplayRow {
  row: SkuResult
  cells: Record<string, DisplayCell>
}

const NUMERIC_TEXT = /^[¥$€£]?\s*-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?%?$/

const tableModel = computed(() => {
  const columns = effectiveColumns.value
  const stats = new Map<string, { numeric: number; filled: number }>()
  const rows: DisplayRow[] = props.items.map((row) => {
    const cells: Record<string, DisplayCell> = {}
    for (const column of columns) {
      const text = cellText(row, column)
      const imageUrl = imagePreviewUrl(text)
      const trimmed = text.trim()
      cells[column] = {
        text,
        imageUrl,
        link: imageUrl || (isLinkValue(text) ? linkHref(text) : ''),
        copyable: isSkuColumn(column),
        empty: trimmed === '-' || trimmed === '',
      }
      if (trimmed && trimmed !== '-') {
        const stat = stats.get(column) || { numeric: 0, filled: 0 }
        stat.filled += 1
        if (NUMERIC_TEXT.test(trimmed)) stat.numeric += 1
        stats.set(column, stat)
      }
    }
    return { row, cells }
  })
  const numericColumns = new Set<string>()
  for (const [column, stat] of stats) {
    if (stat.filled >= 2 && stat.numeric / stat.filled >= 0.6) numericColumns.add(column)
  }
  return { rows, numericColumns }
})

const displayRows = computed(() => tableModel.value.rows)
const numericColumns = computed(() => tableModel.value.numericColumns)

</script>

<template>
  <div
    ref="tableWrapRef"
    class="feishu-table-wrap"
    @dragover.prevent="onDragOver"
  >
  <el-table
    v-loading="loading"
    :data="displayRows"
    height="100%"
    :border="columnResizable"
    scrollbar-always-on
    stripe
  >
    <el-table-column label="详情" width="76" fixed="left" align="center">
      <template #default="{ row }">
        <button type="button" class="inventory-detail-chip" @click="emit('detail', row.row)">详情</button>
      </template>
    </el-table-column>
    <el-table-column
      v-for="column in effectiveColumns"
      :key="column"
      :label="column"
      :width="columnWidth(column)"
      :min-width="columnWidth(column) ? undefined : columnMinWidth(column)"
      :align="numericColumns.has(column) ? 'right' : undefined"
      :header-align="numericColumns.has(column) ? 'right' : undefined"
      :resizable="false"
      show-overflow-tooltip
    >
      <template #header>
        <div class="column-header-wrap">
          <span
            class="column-header"
            :class="{
              'is-sortable': columnSortable,
              'is-dragging': dragColumn === column,
              'is-drop-target': dragOverColumn === column && dragColumn !== column,
            }"
            :draggable="columnSortable"
            :title="columnSortable ? '拖拽调整列顺序' : undefined"
            @dragstart="onDragStart(column, $event)"
            @dragover.prevent="onHeaderDragOver(column, $event)"
            @drop="onDrop(column, $event)"
            @dragend="onDragEnd"
          >
            {{ column }}
          </span>
          <span
            v-if="columnResizable"
            class="column-resize-handle"
            title="拖动调整列宽"
            @mousedown="onResizeStart(column, $event)"
          />
        </div>
      </template>
      <template #default="{ row }">
        <CopyableText v-if="row.cells[column].copyable" :text="row.cells[column].text" />
        <el-image
          v-else-if="row.cells[column].imageUrl"
          class="inventory-thumb"
          :src="row.cells[column].imageUrl"
          :preview-src-list="[row.cells[column].imageUrl]"
          :initial-index="0"
          fit="cover"
          loading="lazy"
          preview-teleported
          hide-on-click-modal
        >
          <template #error>
            <div class="inventory-thumb__error"><el-icon><Picture /></el-icon></div>
          </template>
        </el-image>
        <a
          v-else-if="row.cells[column].link"
          class="inventory-link"
          :href="row.cells[column].link"
          target="_blank"
          rel="noopener noreferrer"
        >
          打开链接
        </a>
        <span v-else :class="{ 'inventory-cell-empty': row.cells[column].empty }">{{ row.cells[column].text }}</span>
      </template>
    </el-table-column>
    <template #empty>
      <el-empty :image-size="64" :description="emptyText || '暂无数据'" />
    </template>
  </el-table>
  <div ref="resizeGuideRef" class="column-resize-guide" />
  </div>
</template>

<style scoped>
.feishu-table-wrap {
  position: relative;
  height: 100%;
  min-height: 0;
  background: var(--tb-color-surface, #fff);
}

.feishu-table-wrap :deep(.el-table) {
  --el-table-border-color: #eef1f5;
  --el-table-header-bg-color: #f8fafc;
  --el-table-row-hover-bg-color: #f3f7ff;
  --el-table-tr-bg-color: #fff;
  background: transparent;
  color: #344054;
  font-size: 13px;
}

.feishu-table-wrap :deep(.el-table__inner-wrapper::before) {
  display: none;
}

.feishu-table-wrap :deep(th.el-table__cell) {
  height: 40px;
  padding: 0;
  color: #5b6472;
  background: #f8fafc;
  border-bottom: 1px solid #e8edf4;
  font-size: 12px;
  font-weight: 600;
  letter-spacing: .01em;
}

.feishu-table-wrap :deep(td.el-table__cell) {
  height: 44px;
  padding: 0;
  color: #344054;
  background: #fff;
  border-bottom: 1px solid #f0f3f7;
}

.feishu-table-wrap :deep(.el-table__row--striped td.el-table__cell) {
  background: #fbfcfe;
}

.feishu-table-wrap :deep(.el-table__body tr:hover > td.el-table__cell) {
  background: #f3f7ff;
}

.feishu-table-wrap :deep(.cell) {
  padding: 0 12px;
  line-height: 1.45;
}

.feishu-table-wrap :deep(.el-table-fixed-column--left) {
  box-shadow: inset -1px 0 0 #eef1f5;
}

.feishu-table-wrap :deep(th.el-table-fixed-column--left) {
  background: #f8fafc;
}

.feishu-table-wrap :deep(.is-right .cell) {
  font-variant-numeric: tabular-nums;
}

.feishu-table-wrap :deep(.el-scrollbar__bar.is-horizontal) {
  height: 8px;
  bottom: 2px;
}

.feishu-table-wrap :deep(.el-scrollbar__thumb) {
  background: #c9d3e0;
  border-radius: 999px;
  opacity: 1;
}

.feishu-table-wrap :deep(.el-scrollbar__thumb:hover) {
  background: #94a3b8;
}

.inventory-detail-chip {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 26px;
  padding: 0 10px;
  color: #475467;
  background: #f2f5f9;
  border: 1px solid transparent;
  border-radius: 8px;
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  line-height: 1;
  cursor: pointer;
  transition: color 140ms ease, background-color 140ms ease, transform 140ms ease;
}

.inventory-detail-chip:hover {
  color: #1d4ed8;
  background: #e8f0ff;
}

.inventory-detail-chip:active {
  transform: scale(.97);
}

.inventory-detail-chip:focus-visible {
  outline: 2px solid rgba(37, 99, 235, .4);
  outline-offset: 1px;
}

.feishu-table-wrap :deep(.el-table__row:hover) .inventory-detail-chip {
  color: #1d4ed8;
  background: #e8f0ff;
}

.inventory-cell-empty {
  color: #b0b8c4;
}

.column-header-wrap {
  position: relative;
  display: flex;
  align-items: center;
  width: 100%;
  height: 100%;
}

.column-header {
  flex: 1;
  display: inline-block;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  user-select: none;
  padding: 2px 5px;
  border-radius: var(--tb-radius-xs, 6px);
  transition: background-color 140ms ease, box-shadow 140ms ease;
}

.column-header.is-sortable {
  cursor: grab;
}

.column-header.is-sortable:hover {
  background: rgba(37, 99, 235, .06);
}

.column-header.is-sortable:active {
  cursor: grabbing;
}

.column-header.is-dragging {
  opacity: 0.45;
}

.column-header.is-drop-target {
  background: var(--tb-color-primary-soft, #eef4ff);
  box-shadow: inset 2px 0 0 var(--tb-color-primary, #2563eb);
}

.column-resize-handle {
  position: absolute;
  top: 0;
  right: -5px;
  bottom: 0;
  z-index: 2;
  width: 10px;
  cursor: col-resize;
}

.column-resize-handle:hover,
.column-resize-handle:active {
  background: rgba(37, 99, 235, .24);
}

.column-resize-guide {
  position: fixed;
  z-index: 3000;
  display: none;
  width: 2px;
  background: var(--tb-color-primary, #2563eb);
  pointer-events: none;
  box-shadow: 0 0 0 1px rgba(37, 99, 235, 0.12);
}

.inventory-link {
  display: inline-flex;
  align-items: center;
  padding: 2px 6px;
  margin: -2px -6px;
  color: var(--tb-color-primary, #2563eb);
  border-radius: 6px;
  font-size: 12.5px;
  font-weight: 500;
  text-decoration: none;
  transition: color 140ms ease, background-color 140ms ease;
}

.inventory-link:hover {
  color: var(--tb-color-primary-hover, #1d4ed8);
  background: #eef4ff;
}

.inventory-link:focus-visible {
  outline: 2px solid rgba(37, 99, 235, .35);
  outline-offset: 2px;
  border-radius: 4px;
}

.inventory-thumb {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  vertical-align: middle;
  width: 34px;
  height: 34px;
  overflow: hidden;
  background: #f7f9fc;
  border: 1px solid #e6ebf2;
  border-radius: 8px;
  transition: transform 180ms var(--tb-ease-out, cubic-bezier(.22, 1, .36, 1)), box-shadow 180ms ease, border-color 140ms ease;
}

.inventory-thumb :deep(.el-image__inner) {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.inventory-thumb:hover {
  border-color: rgba(37, 99, 235, .32);
  transform: scale(1.06);
  box-shadow: 0 6px 16px rgba(15, 23, 42, .14);
}

.inventory-thumb__error {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 100%;
  height: 100%;
  color: #98a2b3;
  background: #f5f7fa;
}

@media (prefers-reduced-motion: reduce) {
  .inventory-detail-chip,
  .inventory-link,
  .inventory-thumb,
  .column-header {
    transition: none;
  }
}
</style>
