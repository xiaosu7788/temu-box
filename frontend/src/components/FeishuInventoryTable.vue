<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import type { SkuResult } from '../types'
import { formatFeishuField } from '../feishuFormat'
import CopyableText from './CopyableText.vue'

const props = defineProps<{
  items: SkuResult[]
  columns: string[]
  loading?: boolean
  storageKey?: string
  columnSortable?: boolean
  columnWidths?: Record<string, number>
  columnResizable?: boolean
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

function isUrl(value: string) {
  return /^https?:\/\//i.test(value.trim())
}
</script>

<template>
  <div
    ref="tableWrapRef"
    class="feishu-table-wrap"
    @dragover.prevent="onDragOver"
  >
  <el-table
    v-loading="loading"
    :data="items"
    height="100%"
    :border="columnResizable"
    scrollbar-always-on
    stripe
  >
    <el-table-column label="详情" width="78" fixed="left" align="center">
      <template #default="{ row }">
        <el-button link type="primary" @click="emit('detail', row)">详情</el-button>
      </template>
    </el-table-column>
    <el-table-column
      v-for="column in effectiveColumns"
      :key="column"
      :label="column"
      :width="columnWidth(column)"
      :min-width="columnWidth(column) ? undefined : columnMinWidth(column)"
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
        <CopyableText v-if="isSkuColumn(column)" :text="cellText(row, column)" />
        <a
          v-else-if="isUrl(cellText(row, column))"
          class="inventory-link"
          :href="cellText(row, column)"
          target="_blank"
          rel="noopener noreferrer"
        >
          打开链接
        </a>
        <span v-else>{{ cellText(row, column) }}</span>
      </template>
    </el-table-column>
  </el-table>
  <div ref="resizeGuideRef" class="column-resize-guide" />
  </div>
</template>

<style scoped>
.feishu-table-wrap {
  position: relative;
  height: 100%;
  min-height: 0;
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
  padding: 2px 4px;
  border-radius: 3px;
  transition: background-color 0.12s ease, box-shadow 0.12s ease;
}

.column-header.is-sortable {
  cursor: grab;
}

.column-header.is-sortable:active {
  cursor: grabbing;
}

.column-header.is-dragging {
  opacity: 0.45;
}

.column-header.is-drop-target {
  background: #dbeafe;
  box-shadow: inset 2px 0 0 #2563eb;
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
  background: rgba(37, 99, 235, 0.22);
}

.column-resize-guide {
  position: fixed;
  z-index: 3000;
  display: none;
  width: 2px;
  background: #2563eb;
  pointer-events: none;
  box-shadow: 0 0 0 1px rgba(37, 99, 235, 0.12);
}

.inventory-link {
  color: #2563eb;
  text-decoration: none;
}

.inventory-link:hover {
  text-decoration: underline;
}
</style>
