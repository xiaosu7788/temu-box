<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ArrowLeft, ArrowRight, Close, Download, FullScreen } from '@element-plus/icons-vue'

const props = defineProps<{
  src: string
  alt: string
  current?: number
  total?: number
  jobId?: string
  assetId?: string
  mime?: string
  outputCount?: number
  onPrevious?: () => void
  onNext?: () => void
  onDownload?: () => void
}>()

const emit = defineEmits<{ close: [] }>()
const scale = ref(1)
const offset = ref({ x: 0, y: 0 })
const image = ref<HTMLImageElement | null>(null)
const closeButton = ref<HTMLButtonElement | null>(null)
const zoomed = computed(() => scale.value > 1.01)
let dragOrigin: { pointerId: number; x: number; y: number; offsetX: number; offsetY: number } | null = null
let swipeOrigin: { pointerId: number; x: number; y: number; startedAt: number } | null = null
let resizeOrigin: { x: number; y: number; baseScale: number } | null = null
let previousOverflow = ''

function setScale(next: number, originX?: number, originY?: number) {
  const nextScale = Math.max(1, Math.min(6, next))
  if (originX !== undefined && originY !== undefined && image.value) {
    const centerX = window.innerWidth / 2
    const centerY = window.innerHeight / 2
    const ratio = nextScale / scale.value
    offset.value = {
      x: originX - (originX - centerX - offset.value.x) * ratio - centerX,
      y: originY - (originY - centerY - offset.value.y) * ratio - centerY,
    }
  } else if (nextScale === 1) {
    offset.value = { x: 0, y: 0 }
  }
  scale.value = nextScale
}

function onWheel(event: WheelEvent) {
  event.preventDefault()
  setScale(scale.value * Math.exp(-event.deltaY * 0.0015), event.clientX, event.clientY)
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    emit('close')
    return
  }
  if (event.defaultPrevented) return
  if (event.target instanceof Element && event.target.closest('[data-lightbox-resize]')) return
  if (event.key === 'ArrowLeft' && props.onPrevious) {
    event.preventDefault()
    event.stopPropagation()
    props.onPrevious()
  } else if (event.key === 'ArrowRight' && props.onNext) {
    event.preventDefault()
    event.stopPropagation()
    props.onNext()
  }
}

function beginDrag(event: PointerEvent) {
  if (scale.value <= 1) {
    if (event.pointerType === 'touch' && (props.onPrevious || props.onNext)) {
      swipeOrigin = { pointerId: event.pointerId, x: event.clientX, y: event.clientY, startedAt: performance.now() }
      image.value?.setPointerCapture(event.pointerId)
    }
    return
  }
  event.preventDefault()
  dragOrigin = { pointerId: event.pointerId, x: event.clientX, y: event.clientY, offsetX: offset.value.x, offsetY: offset.value.y }
  image.value?.setPointerCapture(event.pointerId)
}

function moveDrag(event: PointerEvent) {
  if (swipeOrigin?.pointerId === event.pointerId) return
  if (!dragOrigin) return
  offset.value = {
    x: dragOrigin.offsetX + event.clientX - dragOrigin.x,
    y: dragOrigin.offsetY + event.clientY - dragOrigin.y,
  }
}

function endDrag(event: PointerEvent, allowSwipe: boolean) {
  if (swipeOrigin?.pointerId === event.pointerId) {
    const swipe = swipeOrigin
    swipeOrigin = null
    if (image.value?.hasPointerCapture(event.pointerId)) image.value.releasePointerCapture(event.pointerId)
    const dx = event.clientX - swipe.x
    const dy = event.clientY - swipe.y
    const elapsed = performance.now() - swipe.startedAt
    if (allowSwipe && elapsed < 800 && Math.abs(dx) >= 56 && Math.abs(dx) > Math.abs(dy) * 1.2) {
      if (dx < 0) props.onNext?.()
      else props.onPrevious?.()
    }
  }
  if (dragOrigin?.pointerId === event.pointerId) {
    if (image.value?.hasPointerCapture(event.pointerId)) image.value.releasePointerCapture(event.pointerId)
    dragOrigin = null
  }
}

function onResizeDown(event: PointerEvent) {
  event.stopPropagation()
  event.preventDefault()
  if (!(event.currentTarget instanceof HTMLElement)) return
  resizeOrigin = { x: event.clientX, y: event.clientY, baseScale: scale.value }
  event.currentTarget.setPointerCapture(event.pointerId)
}

function onResizeMove(event: PointerEvent) {
  if (!resizeOrigin) return
  const delta = (event.clientX - resizeOrigin.x + event.clientY - resizeOrigin.y) / 2
  setScale(resizeOrigin.baseScale * Math.exp(delta / 220))
}

function onResizeUp(event: PointerEvent) {
  if (event.currentTarget instanceof HTMLElement && event.currentTarget.hasPointerCapture(event.pointerId)) {
    event.currentTarget.releasePointerCapture(event.pointerId)
  }
  resizeOrigin = null
}

function onResizeKeydown(event: KeyboardEvent) {
  const step = 1.15
  if (event.key === 'ArrowUp' || event.key === 'ArrowRight') {
    event.preventDefault()
    event.stopPropagation()
    setScale(scale.value * step)
  } else if (event.key === 'ArrowDown' || event.key === 'ArrowLeft') {
    event.preventDefault()
    event.stopPropagation()
    setScale(scale.value / step)
  }
}

watch(() => props.src, () => setScale(1))

onMounted(() => {
  previousOverflow = document.body.style.overflow
  document.body.style.overflow = 'hidden'
  document.addEventListener('keydown', onKeydown, true)
  void nextTick(() => closeButton.value?.focus())
})

onBeforeUnmount(() => {
  document.body.style.overflow = previousOverflow
  document.removeEventListener('keydown', onKeydown, true)
})
</script>

<template>
  <Teleport to="body">
    <div class="image-lightbox" role="dialog" aria-modal="true" aria-label="图片预览" @click.self="emit('close')" @wheel="onWheel">
      <img
        ref="image"
        class="image-lightbox-image"
        :class="{ zoomed }"
        :src="src"
        :alt="alt"
        :data-image-quick-menu="jobId && assetId ? 'true' : undefined"
        :data-image-job-id="jobId"
        :data-image-asset-id="assetId"
        :data-image-mime="mime"
        :data-image-output-count="outputCount"
        :style="{ transform: `translate3d(${offset.x}px, ${offset.y}px, 0) scale(${scale})` }"
        draggable="false"
        @pointerdown="beginDrag"
        @pointermove="moveDrag"
        @pointerup="endDrag($event, true)"
        @pointercancel="endDrag($event, false)"
        @dblclick="setScale(scale > 1 ? 1 : 2)"
      />

      <span v-if="total && total > 1" class="image-lightbox-count">{{ current }} / {{ total }}</span>
      <button v-if="onPrevious" type="button" class="image-lightbox-nav previous" aria-label="上一张图片" title="上一张图片" @click="onPrevious"><el-icon><ArrowLeft /></el-icon></button>
      <button v-if="onNext" type="button" class="image-lightbox-nav next" aria-label="下一张图片" title="下一张图片" @click="onNext"><el-icon><ArrowRight /></el-icon></button>

      <div class="image-lightbox-top-actions">
        <button v-if="onDownload" type="button" aria-label="下载图片" title="下载图片" @click="onDownload"><el-icon><Download /></el-icon></button>
        <button ref="closeButton" type="button" aria-label="关闭图片预览" title="关闭图片预览" @click="emit('close')"><el-icon><Close /></el-icon></button>
      </div>

      <div class="image-lightbox-hint">
        {{ zoomed ? `${Math.round(scale * 100)}% · ` : '' }}滚轮缩放 · 拖动平移 · 双击还原
      </div>
      <button
        type="button"
        class="image-lightbox-resize"
        data-lightbox-resize
        aria-label="拖动调整大小"
        title="拖动调整大小"
        @pointerdown="onResizeDown"
        @pointermove="onResizeMove"
        @pointerup="onResizeUp"
        @pointercancel="onResizeUp"
        @keydown="onResizeKeydown"
      >
        <el-icon><FullScreen /></el-icon>
      </button>
    </div>
  </Teleport>
</template>

<style scoped>
.image-lightbox { position: fixed; inset: 0; z-index: 4000; display: flex; align-items: center; justify-content: center; overflow: hidden; padding: 32px; background: rgb(0 0 0 / 35%); backdrop-filter: blur(40px); }
.image-lightbox-image { max-width: 100%; max-height: 100%; border-radius: 12px; object-fit: contain; user-select: none; touch-action: none; transition: none; }
.image-lightbox-image.zoomed { cursor: grab; }
.image-lightbox-image.zoomed:active { cursor: grabbing; }
.image-lightbox-count { position: absolute; top: 18px; left: 50%; transform: translateX(-50%); padding: 5px 12px; color: #fff; background: rgb(0 0 0 / 40%); border-radius: 999px; font-size: 12px; }
.image-lightbox-top-actions { position: absolute; top: 16px; right: 16px; display: flex; gap: 8px; }
.image-lightbox-top-actions button, .image-lightbox-nav, .image-lightbox-resize { display: grid; width: 40px; height: 40px; place-items: center; color: #fff; background: rgb(255 255 255 / 10%); border: 0; border-radius: 999px; cursor: pointer; font-size: 18px; transition: background .15s; }
.image-lightbox-top-actions button:hover, .image-lightbox-nav:hover, .image-lightbox-resize:hover { background: rgb(255 255 255 / 20%); }
.image-lightbox-nav { position: absolute; top: 50%; transform: translateY(-50%); width: 44px; height: 44px; }
.image-lightbox-nav.previous { left: 18px; }
.image-lightbox-nav.next { right: 18px; }
.image-lightbox-hint { position: absolute; bottom: 16px; left: 50%; padding: 5px 12px; color: rgb(255 255 255 / 80%); background: rgb(255 255 255 / 10%); border-radius: 999px; transform: translateX(-50%); font-size: 12px; white-space: nowrap; }
.image-lightbox-resize { position: absolute; right: 16px; bottom: 16px; width: 44px; height: 44px; background: rgb(255 255 255 / 15%); cursor: nwse-resize; touch-action: none; }
@media (max-width: 640px) { .image-lightbox { padding: 16px; } .image-lightbox-top-actions { top: 10px; right: 10px; } .image-lightbox-nav.previous { left: 8px; } .image-lightbox-nav.next { right: 8px; } .image-lightbox-hint { bottom: 10px; } .image-lightbox-resize { right: 10px; bottom: 10px; } }
</style>
