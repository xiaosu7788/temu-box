<script setup lang="ts">
import { useRouter } from 'vue-router'

defineProps<{
  active: 'free' | 'agent' | 'ecommerce'
}>()

const router = useRouter()
</script>

<template>
  <div class="image-mode-bar">
    <div class="image-mode-tabs">
      <button
        type="button"
        :class="{ active: active === 'free' }"
        @click="router.push('/image')"
      >自由生图</button>
      <button
        type="button"
        :class="{ active: active === 'agent' }"
        @click="router.push('/image/agent')"
      >Agent生图</button>
      <button
        type="button"
        :class="{ active: active === 'ecommerce' }"
        @click="router.push('/image/ecom')"
      >电商生图</button>
    </div>
  </div>
</template>

<style scoped>
.image-mode-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 7px 10px;
  color: var(--tb-color-text-muted, #667085);
  background: var(--tb-color-surface, #fff);
  border: 1px solid var(--tb-color-border, #e4e7ec);
  border-radius: var(--tb-radius-lg, 12px);
  box-shadow: var(--tb-shadow-xs, 0 1px 2px rgba(16, 24, 40, .05));
  font-size: 12px;
}

.image-mode-tabs {
  display: inline-flex;
  gap: 4px;
  padding: 3px;
  background: var(--tb-color-surface-subtle, #f8fafc);
  border: 1px solid var(--tb-color-border-subtle, #edf0f4);
  border-radius: var(--tb-radius-sm, 8px);
}

.image-mode-tabs button {
  min-height: 28px;
  padding: 4px 12px;
  color: var(--tb-color-text-muted, #667085);
  background: transparent;
  border: 0;
  border-radius: 6px;
  cursor: pointer;
  font: inherit;
  font-weight: 500;
  transition: color var(--tb-motion-fast, 120ms) ease, background-color var(--tb-motion-fast, 120ms) ease, box-shadow var(--tb-motion-fast, 120ms) ease;
}

.image-mode-tabs button:hover {
  color: var(--tb-color-text-strong, #101828);
  background: rgba(255, 255, 255, .7);
}

.image-mode-tabs button:focus-visible {
  outline: 2px solid rgba(37, 99, 235, .32);
  outline-offset: 1px;
}

.image-mode-tabs button.active {
  color: var(--tb-color-primary, #2563eb);
  background: #fff;
  box-shadow: var(--tb-shadow-xs, 0 1px 2px rgba(16, 24, 40, .05));
  font-weight: 600;
}
</style>
