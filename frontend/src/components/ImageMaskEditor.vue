<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Brush, Delete, RefreshLeft, Remove, ZoomIn, ZoomOut } from '@element-plus/icons-vue'

type Tool = 'brush' | 'eraser'
type Point = { x: number; y: number }
type Stroke = { tool: Tool; size: number; points: Point[] }

const props = defineProps<{
  modelValue: boolean
  imageUrl: string
  initialMaskUrl?: string | null
  saving?: boolean
}>()

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  save: [file: File]
}>()

const canvasRef = ref<HTMLCanvasElement | null>(null)
const loading = ref(false)
const error = ref('')
const tool = ref<Tool>('brush')
const brushSize = ref(72)
const zoom = ref(1)
const historyCount = ref(0)
const strokes = ref<Stroke[]>([])
let image: HTMLImageElement | null = null
let initialMask: HTMLImageElement | null = null
let editableMask: HTMLCanvasElement | null = null
let paintOverlay: HTMLCanvasElement | null = null
let activeStroke: Stroke | null = null
let activePointer: number | null = null

const hasChanges = computed(() => strokes.value.length > 0 || Boolean(initialMask))

function close() {
  emit('update:modelValue', false)
}

function drawStroke(context: CanvasRenderingContext2D, stroke: Stroke) {
  if (!stroke.points.length) return
  context.save()
  context.globalCompositeOperation = stroke.tool === 'brush' ? 'destination-out' : 'source-over'
  context.strokeStyle = '#fff'
  context.fillStyle = '#fff'
  context.lineCap = 'round'
  context.lineJoin = 'round'
  context.lineWidth = stroke.size
  const first = stroke.points[0]
  context.beginPath()
  context.moveTo(first.x, first.y)
  if (stroke.points.length === 1) {
    context.arc(first.x, first.y, stroke.size / 2, 0, Math.PI * 2)
    context.fill()
  } else {
    for (const point of stroke.points.slice(1)) context.lineTo(point.x, point.y)
    context.stroke()
  }
  context.restore()
}

function render() {
  const canvas = canvasRef.value
  const context = canvas?.getContext('2d')
  if (!canvas || !context || !image) return

  if (!editableMask || !paintOverlay) return
  editableMask.width = image.naturalWidth
  editableMask.height = image.naturalHeight
  const maskContext = editableMask.getContext('2d')
  if (!maskContext) return
  maskContext.fillStyle = '#fff'
  maskContext.fillRect(0, 0, editableMask.width, editableMask.height)
  if (initialMask) maskContext.drawImage(initialMask, 0, 0, editableMask.width, editableMask.height)
  for (const stroke of strokes.value) drawStroke(maskContext, stroke)
  if (activeStroke) drawStroke(maskContext, activeStroke)

  canvas.width = image.naturalWidth
  canvas.height = image.naturalHeight
  context.clearRect(0, 0, canvas.width, canvas.height)
  context.drawImage(image, 0, 0)
  paintOverlay.width = editableMask.width
  paintOverlay.height = editableMask.height
  const paintedContext = paintOverlay.getContext('2d')
  if (!paintedContext) return
  paintedContext.fillStyle = 'rgba(37, 99, 235, 0.55)'
  paintedContext.fillRect(0, 0, paintOverlay.width, paintOverlay.height)
  paintedContext.globalCompositeOperation = 'destination-out'
  paintedContext.drawImage(editableMask, 0, 0)
  context.drawImage(paintOverlay, 0, 0)
}

async function openEditor() {
  if (!props.modelValue) return
  loading.value = true
  error.value = ''
  strokes.value = []
  activeStroke = null
  initialMask = null
  historyCount.value = 0
  zoom.value = 1
  try {
    image = await loadImage(props.imageUrl)
    if (image.naturalWidth > 4096 || image.naturalHeight > 4096) throw new Error('遮罩编辑仅支持最大 4096 × 4096 的参考图。')
    editableMask = document.createElement('canvas')
    paintOverlay = document.createElement('canvas')
    if (props.initialMaskUrl) initialMask = await loadImage(props.initialMaskUrl)
    await new Promise<void>((resolve) => requestAnimationFrame(() => resolve()))
    render()
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '参考图载入失败。'
  } finally {
    loading.value = false
  }
}

function loadImage(url: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const element = new Image()
    element.onload = () => resolve(element)
    element.onerror = () => reject(new Error('图片载入失败，请确认参考图仍可访问。'))
    element.src = url
  })
}

function pointFromEvent(event: PointerEvent): Point | null {
  const canvas = canvasRef.value
  if (!canvas) return null
  const bounds = canvas.getBoundingClientRect()
  return {
    x: ((event.clientX - bounds.left) / bounds.width) * canvas.width,
    y: ((event.clientY - bounds.top) / bounds.height) * canvas.height,
  }
}

function startStroke(event: PointerEvent) {
  if (loading.value || props.saving || !canvasRef.value || event.button !== 0) return
  const point = pointFromEvent(event)
  if (!point) return
  event.preventDefault()
  canvasRef.value.setPointerCapture(event.pointerId)
  activePointer = event.pointerId
  activeStroke = { tool: tool.value, size: brushSize.value, points: [point] }
  render()
}

function moveStroke(event: PointerEvent) {
  if (!activeStroke || activePointer !== event.pointerId) return
  const point = pointFromEvent(event)
  if (!point) return
  const previous = activeStroke.points[activeStroke.points.length - 1]
  if (!previous || Math.hypot(point.x - previous.x, point.y - previous.y) >= 1.5) {
    activeStroke.points.push(point)
    render()
  }
}

function endStroke(event: PointerEvent) {
  if (!activeStroke || activePointer !== event.pointerId) return
  if (event.type !== 'pointercancel') {
    strokes.value = [...strokes.value, activeStroke].slice(-200)
    historyCount.value = strokes.value.length
  }
  activeStroke = null
  activePointer = null
  render()
}

function undo() {
  if (!strokes.value.length) return
  strokes.value = strokes.value.slice(0, -1)
  historyCount.value = strokes.value.length
  render()
}

function clearMask() {
  strokes.value = []
  initialMask = null
  historyCount.value = 0
  render()
}

function changeZoom(delta: number) {
  zoom.value = Math.max(0.5, Math.min(2, Math.round((zoom.value + delta) * 10) / 10))
}

function saveMask() {
  if (!editableMask) return
  editableMask.toBlob((blob) => {
    if (!blob) {
      error.value = '遮罩导出失败，请重试。'
      return
    }
    emit('save', new File([blob], `mask-${Date.now()}.png`, { type: 'image/png' }))
  }, 'image/png')
}

watch(() => props.modelValue, (open) => { if (open) void openEditor() })
onBeforeUnmount(() => {
  image = null
  initialMask = null
  editableMask = null
  paintOverlay = null
})
</script>

<template>
  <el-dialog :model-value="modelValue" title="绘制遮罩" width="min(980px, 96vw)" class="image-mask-editor" @update:model-value="(open: boolean) => !open && close()">
    <div class="mask-editor-shell" v-loading="loading">
      <div class="mask-editor-toolbar">
        <div class="mask-editor-tools">
          <el-button :type="tool === 'brush' ? 'primary' : 'default'" :icon="Brush" @click="tool = 'brush'">标记重绘区域</el-button>
          <el-button :type="tool === 'eraser' ? 'primary' : 'default'" :icon="Remove" @click="tool = 'eraser'">擦除标记</el-button>
          <el-button :icon="RefreshLeft" :disabled="historyCount === 0" @click="undo">撤销</el-button>
          <el-button :icon="Delete" :disabled="!hasChanges" @click="clearMask">清空</el-button>
        </div>
        <div class="mask-editor-brush"><span>笔刷 {{ brushSize }} px</span><el-slider v-model="brushSize" :min="12" :max="240" :show-tooltip="false" /></div>
        <div class="mask-editor-zoom"><el-button text circle :icon="ZoomOut" aria-label="缩小" @click="changeZoom(-0.1)" /><span>{{ Math.round(zoom * 100) }}%</span><el-button text circle :icon="ZoomIn" aria-label="放大" @click="changeZoom(0.1)" /></div>
      </div>
      <div v-if="error" class="mask-editor-error">{{ error }}</div>
      <div class="mask-editor-canvas-wrap">
        <canvas ref="canvasRef" :style="{ transform: `scale(${zoom})`, cursor: tool === 'brush' ? 'crosshair' : 'cell' }" @pointerdown="startStroke" @pointermove="moveStroke" @pointerup="endStroke" @pointercancel="endStroke" />
      </div>
      <p class="mask-editor-hint"><span class="mask-hint-swatch" />蓝色区域会交给生图模型重新绘制，未标记区域作为保留内容。</p>
    </div>
    <template #footer>
      <el-button @click="close">取消</el-button>
      <el-button type="primary" :loading="saving" :disabled="loading || Boolean(error) || !hasChanges" @click="saveMask">应用遮罩</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.mask-editor-shell { display: grid; gap: 12px; }
.mask-editor-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 14px; flex-wrap: wrap; }
.mask-editor-tools, .mask-editor-zoom { display: flex; align-items: center; gap: 6px; }
.mask-editor-brush { display: flex; align-items: center; gap: 10px; color: var(--text-muted); font-size: 11px; }
.mask-editor-brush :deep(.el-slider) { width: 150px; }
.mask-editor-zoom { color: var(--text-muted); font-size: 11px; }
.mask-editor-canvas-wrap { display: flex; min-height: 260px; max-height: 66vh; align-items: center; justify-content: center; overflow: auto; padding: 12px; background: #101828; border-radius: 9px; }
.mask-editor-canvas-wrap canvas { display: block; width: auto; height: auto; max-width: 100%; max-height: 62vh; touch-action: none; transform-origin: center; }
.mask-editor-hint { display: flex; align-items: center; gap: 8px; margin: 0; color: var(--text-muted); font-size: 11px; }
.mask-hint-swatch { width: 14px; height: 14px; background: rgba(37,99,235,.6); border: 1px solid rgba(37,99,235,.8); border-radius: 4px; }
.mask-editor-error { padding: 8px 10px; color: var(--danger); background: color-mix(in srgb, var(--danger) 8%, white); border-radius: 6px; font-size: 12px; }
@media (max-width: 640px) { .mask-editor-tools { flex-wrap: wrap; }.mask-editor-tools .el-button { margin-left: 0; }.mask-editor-toolbar { justify-content: flex-start; }.mask-editor-brush { flex: 1; }.mask-editor-brush :deep(.el-slider) { width: 100px; }.mask-editor-canvas-wrap { min-height: 220px; padding: 6px; } }
</style>
