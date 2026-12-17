<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Check, CopyDocument, Download, Folder, FolderAdd, Loading, Plus } from '@element-plus/icons-vue'
import { notifyError, notifySuccess } from '../feedback'

type ImageMenuTarget = { jobId: string; assetId: string; mime: string; outputCount: number; left: number; top: number }
const MENU_WIDTH = 176
const MENU_HEIGHT = 214

const props = defineProps<{
  materializedAssetIds: ReadonlySet<string>
  materializingAssetIds: ReadonlySet<string>
  onDownload: (jobId: string, assetId: string) => void
  onDownloadAll: (jobId: string) => void
  onAddReference: (jobId: string, assetId: string) => void
  onSaveMaterial: (jobId: string, assetId: string) => void
}>()

const target = ref<ImageMenuTarget | null>(null)
const menu = ref<HTMLElement | null>(null)
let longPressTimer: number | undefined
let longPressOrigin: { x: number; y: number } | null = null
let suppressClickTimer: number | undefined

const canCopy = computed(() => typeof ClipboardItem !== 'undefined' && typeof navigator.clipboard?.write === 'function' && window.isSecureContext)
const isMaterialized = computed(() => Boolean(target.value && props.materializedAssetIds.has(target.value.assetId)))
const isMaterializing = computed(() => Boolean(target.value && props.materializingAssetIds.has(target.value.assetId)))

function imageFromTarget(targetValue: EventTarget | null) {
  return targetValue instanceof Element ? targetValue.closest<HTMLImageElement>('img[data-image-quick-menu="true"]') : null
}

function openAt(image: HTMLImageElement, x: number, y: number) {
  const jobId = image.dataset.imageJobId
  const assetId = image.dataset.imageAssetId
  if (!jobId || !assetId) return
  target.value = {
    jobId,
    assetId,
    mime: image.dataset.imageMime || 'image/png',
    outputCount: Number(image.dataset.imageOutputCount || 1),
    left: Math.max(8, Math.min(x, window.innerWidth - MENU_WIDTH - 8)),
    top: Math.max(8, Math.min(y, window.innerHeight - MENU_HEIGHT - 8)),
  }
}

function closeUnlessInside(event: Event) {
  if (menu.value && event.target instanceof Node && menu.value.contains(event.target)) return
  target.value = null
}

function onContextMenu(event: MouseEvent) {
  const image = imageFromTarget(event.target)
  if (!image) return
  event.preventDefault()
  event.stopPropagation()
  openAt(image, event.clientX, event.clientY)
}

function onTouchStart(event: PointerEvent) {
  if (event.pointerType !== 'touch') return
  const image = imageFromTarget(event.target)
  if (!image) return
  clearLongPress()
  longPressOrigin = { x: event.clientX, y: event.clientY }
  longPressTimer = window.setTimeout(() => {
    openAt(image, event.clientX, event.clientY)
    suppressNextClick()
    longPressOrigin = null
    longPressTimer = undefined
  }, 520)
}

function onTouchMove(event: PointerEvent) {
  if (!longPressOrigin) return
  if (Math.abs(event.clientX - longPressOrigin.x) + Math.abs(event.clientY - longPressOrigin.y) > 10) clearLongPress()
}

function clearLongPress() {
  if (longPressTimer !== undefined) window.clearTimeout(longPressTimer)
  longPressTimer = undefined
  longPressOrigin = null
}

async function copyImage() {
  const current = target.value
  target.value = null
  if (!current) return
  try {
    const response = await fetch(`/api/images/${encodeURIComponent(current.assetId)}`, { cache: 'no-store', credentials: 'same-origin' })
    if (!response.ok) throw new Error(`图片读取失败（HTTP ${response.status}）`)
    const blob = await response.blob()
    await navigator.clipboard.write([new ClipboardItem({ [blob.type || current.mime]: blob })])
    notifySuccess('图片已复制')
  } catch (error) {
    notifyError(error)
  }
}

function run(action: (current: ImageMenuTarget) => void) {
  const current = target.value
  target.value = null
  if (current) action(current)
}

watch(target, (current) => {
  if (!current) return
  document.addEventListener('mousedown', closeUnlessInside, true)
  document.addEventListener('touchstart', closeUnlessInside, true)
  document.addEventListener('scroll', closeUnlessInside, true)
  window.addEventListener('resize', closeUnlessInside)
  document.addEventListener('keydown', onKeydown)
})

watch(target, (current, previous) => {
  if (current || !previous) return
  document.removeEventListener('mousedown', closeUnlessInside, true)
  document.removeEventListener('touchstart', closeUnlessInside, true)
  document.removeEventListener('scroll', closeUnlessInside, true)
  window.removeEventListener('resize', closeUnlessInside)
  document.removeEventListener('keydown', onKeydown)
})

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') target.value = null
}

function suppressNextClick() {
  const preventClick = (event: MouseEvent) => {
    event.preventDefault()
    event.stopPropagation()
    if (suppressClickTimer !== undefined) window.clearTimeout(suppressClickTimer)
    suppressClickTimer = undefined
    document.removeEventListener('click', preventClick, true)
  }
  suppressClickTimer = window.setTimeout(() => {
    document.removeEventListener('click', preventClick, true)
    suppressClickTimer = undefined
  }, 800)
  document.addEventListener('click', preventClick, true)
}

onMounted(() => {
  document.addEventListener('contextmenu', onContextMenu, true)
  document.addEventListener('pointerdown', onTouchStart, true)
  document.addEventListener('pointermove', onTouchMove, true)
  document.addEventListener('pointerup', clearLongPress, true)
  document.addEventListener('pointercancel', clearLongPress, true)
})

onBeforeUnmount(() => {
  clearLongPress()
  if (suppressClickTimer !== undefined) window.clearTimeout(suppressClickTimer)
  document.removeEventListener('contextmenu', onContextMenu, true)
  document.removeEventListener('pointerdown', onTouchStart, true)
  document.removeEventListener('pointermove', onTouchMove, true)
  document.removeEventListener('pointerup', clearLongPress, true)
  document.removeEventListener('pointercancel', clearLongPress, true)
  document.removeEventListener('mousedown', closeUnlessInside, true)
  document.removeEventListener('touchstart', closeUnlessInside, true)
  document.removeEventListener('scroll', closeUnlessInside, true)
  window.removeEventListener('resize', closeUnlessInside)
  document.removeEventListener('keydown', onKeydown)
})
</script>

<template>
  <Teleport to="body">
    <div v-if="target" ref="menu" class="image-quick-menu" role="menu" aria-label="图片快捷菜单" :style="{ left: `${target.left}px`, top: `${target.top}px` }" @contextmenu.prevent>
      <button v-if="canCopy" role="menuitem" @click="copyImage"><el-icon><CopyDocument /></el-icon>复制图片</button>
      <button role="menuitem" @click="run((current) => onDownload(current.jobId, current.assetId))"><el-icon><Download /></el-icon>下载当前</button>
      <button v-if="target.outputCount > 1" role="menuitem" @click="run((current) => onDownloadAll(current.jobId))"><el-icon><Folder /></el-icon>下载全部</button>
      <button role="menuitem" @click="run((current) => onAddReference(current.jobId, current.assetId))"><el-icon><Plus /></el-icon>加入参考图</button>
      <button role="menuitem" :disabled="isMaterialized || isMaterializing" @click="run((current) => onSaveMaterial(current.jobId, current.assetId))">
        <el-icon :class="{ 'is-spinning': isMaterializing }"><Check v-if="isMaterialized" /><Loading v-else-if="isMaterializing" /><FolderAdd v-else /></el-icon>
        {{ isMaterialized ? '已加入素材库' : isMaterializing ? '正在加入…' : '加入素材库' }}
      </button>
    </div>
  </Teleport>
</template>

<style scoped>
.image-quick-menu { position: fixed; z-index: 4500; width: 176px; overflow: hidden; padding: 4px; background: var(--surface, #fff); border: 1px solid var(--border); border-radius: 8px; box-shadow: 0 12px 32px rgb(16 24 40 / 20%); }
.image-quick-menu button { display: flex; width: 100%; min-height: 36px; align-items: center; gap: 8px; padding: 8px 12px; color: var(--text-regular); background: transparent; border: 0; border-radius: 6px; cursor: pointer; font: inherit; font-size: 14px; text-align: left; }
.image-quick-menu button:hover { background: var(--surface-subtle); }
.image-quick-menu button:disabled { cursor: not-allowed; opacity: .55; }
.image-quick-menu .el-icon { flex: 0 0 auto; font-size: 16px; }
.image-quick-menu .is-spinning { animation: image-quick-menu-spin 1s linear infinite; }
@keyframes image-quick-menu-spin { to { transform: rotate(360deg); } }
</style>
