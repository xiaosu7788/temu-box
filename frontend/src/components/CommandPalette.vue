<script setup lang="ts">
/** 后台命令面板（Ctrl/⌘ + K）：主流 Vercel / Linear / Grafana 后台的标配导航入口。 */
import { computed, nextTick, ref, watch } from 'vue'
import { ArrowRight, Search } from '@element-plus/icons-vue'

export interface CommandItem {
  path: string
  label: string
  group: string
  keywords?: string
}

const props = defineProps<{ modelValue: boolean; items: CommandItem[] }>()
const emit = defineEmits<{ 'update:modelValue': [value: boolean]; navigate: [path: string] }>()

const query = ref('')
const activeIndex = ref(0)
const inputRef = ref<{ focus: () => void } | null>(null)

const filtered = computed(() => {
  const text = query.value.trim().toLowerCase()
  if (!text) return props.items
  return props.items.filter((item) => {
    const haystack = `${item.label} ${item.group} ${item.path} ${item.keywords || ''}`.toLowerCase()
    return haystack.includes(text)
  })
})

watch(
  () => props.modelValue,
  (open) => {
    if (open) {
      query.value = ''
      activeIndex.value = 0
      void nextTick(() => inputRef.value?.focus())
    }
  },
)

watch(query, () => { activeIndex.value = 0 })

function close() {
  emit('update:modelValue', false)
}

function go(item: CommandItem) {
  emit('navigate', item.path)
  close()
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    activeIndex.value = Math.min(activeIndex.value + 1, filtered.value.length - 1)
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    activeIndex.value = Math.max(activeIndex.value - 1, 0)
  } else if (event.key === 'Enter') {
    event.preventDefault()
    const item = filtered.value[activeIndex.value]
    if (item) go(item)
  } else if (event.key === 'Escape') {
    event.preventDefault()
    close()
  }
}
</script>

<template>
  <Teleport to="body">
    <Transition name="cmd-fade">
      <div v-if="modelValue" class="cmd-overlay" @click.self="close">
        <div class="cmd-panel" role="dialog" aria-modal="true" aria-label="搜索后台页面">
          <div class="cmd-input-row">
            <el-icon class="cmd-search-icon"><Search /></el-icon>
            <input
              ref="inputRef"
              v-model="query"
              class="cmd-input"
              type="text"
              placeholder="搜索后台页面，例如：品类、权限、审计…"
              aria-label="搜索后台页面"
              @keydown="onKeydown"
            />
            <kbd class="cmd-kbd">ESC</kbd>
          </div>

          <div class="cmd-results">
            <button
              v-for="(item, index) in filtered"
              :key="item.path"
              type="button"
              class="cmd-result"
              :class="{ active: index === activeIndex }"
              @mouseenter="activeIndex = index"
              @click="go(item)"
            >
              <span class="cmd-result-group">{{ item.group }}</span>
              <span class="cmd-result-label">{{ item.label }}</span>
              <span class="cmd-result-path">{{ item.path }}</span>
              <el-icon class="cmd-result-arrow"><ArrowRight /></el-icon>
            </button>
            <div v-if="!filtered.length" class="cmd-empty">没有匹配的页面</div>
          </div>

          <div class="cmd-footer">
            <span><kbd class="cmd-kbd">↑</kbd><kbd class="cmd-kbd">↓</kbd> 选择</span>
            <span><kbd class="cmd-kbd">↵</kbd> 打开</span>
            <span class="cmd-footer-spacer" />
            <span>{{ filtered.length }} 个页面</span>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<style>
/* 命令面板 teleport 到 body，用统一前缀限定全局样式 */
.cmd-overlay {
  position: fixed; inset: 0; z-index: 3000;
  display: flex; justify-content: center; align-items: flex-start;
  padding: min(14vh, 120px) 16px 16px;
  background: rgba(15, 23, 42, .42);
  backdrop-filter: blur(2px);
}

.cmd-panel {
  width: min(620px, 100%);
  overflow: hidden;
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 12px;
  box-shadow: 0 24px 60px rgba(16, 24, 40, .22), 0 4px 12px rgba(16, 24, 40, .08);
}

.cmd-input-row { display: flex; align-items: center; gap: 12px; padding: 14px 18px; border-bottom: 1px solid var(--border); }
.cmd-search-icon { flex: 0 0 auto; font-size: 18px; color: var(--text-placeholder); }
.cmd-input { flex: 1; min-width: 0; padding: 0; color: var(--text-strong); background: transparent; border: 0; outline: 0; font-size: 15px; }
.cmd-input::placeholder { color: var(--text-placeholder); }
.cmd-kbd { display: inline-flex; align-items: center; justify-content: center; min-width: 26px; padding: 2px 6px; color: var(--text-muted); background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 4px; font: 11px/1.4 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }

.cmd-results { max-height: min(52vh, 460px); overflow-y: auto; padding: 8px; }
.cmd-result {
  width: 100%; display: grid; grid-template-columns: 92px 1fr auto 16px; align-items: center; gap: 10px;
  padding: 10px 12px; text-align: left; background: transparent; border: 0; border-radius: 7px; cursor: pointer;
}
.cmd-result:hover, .cmd-result.active { background: #eff4ff; }
.cmd-result-group { color: var(--text-placeholder); font-size: 12px; }
.cmd-result-label { color: var(--text-strong); font-size: 13px; font-weight: 600; }
.cmd-result-path { color: var(--text-placeholder); font: 11px/1.4 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
.cmd-result-arrow { color: var(--primary); opacity: 0; }
.cmd-result.active .cmd-result-arrow { opacity: 1; }
.cmd-empty { padding: 34px 12px; color: var(--text-muted); font-size: 13px; text-align: center; }

.cmd-footer { display: flex; align-items: center; gap: 14px; padding: 9px 16px; color: var(--text-placeholder); background: var(--surface-subtle); border-top: 1px solid var(--border); font-size: 11px; }
.cmd-footer > span { display: inline-flex; align-items: center; gap: 5px; }
.cmd-footer-spacer { flex: 1; }

.cmd-fade-enter-active, .cmd-fade-leave-active { transition: opacity .15s ease; }
.cmd-fade-enter-from, .cmd-fade-leave-to { opacity: 0; }
.cmd-fade-enter-active .cmd-panel, .cmd-fade-leave-active .cmd-panel { transition: transform .15s ease; }
.cmd-fade-enter-from .cmd-panel, .cmd-fade-leave-to .cmd-panel { transform: translateY(-8px); }

@media (max-width: 720px) {
  .cmd-overlay { padding-top: 8vh; }
  .cmd-result { grid-template-columns: 76px 1fr 16px; }
  .cmd-result-path { display: none; }
}
</style>
