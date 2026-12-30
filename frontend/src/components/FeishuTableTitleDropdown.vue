<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArrowDown, Check, Grid } from '@element-plus/icons-vue'
import type { FeishuTableSource } from '../types'

const props = defineProps<{
  tables: FeishuTableSource[]
  modelValue: number | null
  label: string
}>()

const emit = defineEmits<{
  'update:modelValue': [value: number]
  change: [value: number]
}>()

const open = ref(false)

const currentTable = computed(
  () => props.tables.find((table) => table.id === props.modelValue) ?? null,
)

const currentCount = computed(() => {
  const count = currentTable.value?.record_count
  return typeof count === 'number' ? `${count.toLocaleString()} 条` : ''
})

function selectTable(command: string | number) {
  const id = Number(command)
  if (!id || id === props.modelValue) return
  emit('update:modelValue', id)
  emit('change', id)
}

function handleVisibleChange(value: boolean) {
  open.value = value
}
</script>

<template>
  <el-dropdown
    v-if="tables.length > 1"
    trigger="click"
    placement="bottom-start"
    :show-timeout="0"
    :hide-timeout="120"
    popper-class="feishu-table-switcher-popper"
    @command="selectTable"
    @visible-change="handleVisibleChange"
  >
    <button
      type="button"
      class="feishu-table-switcher"
      :class="{ 'is-open': open }"
      :aria-label="`切换数据表，当前 ${label}`"
      aria-haspopup="menu"
      :aria-expanded="open"
    >
      <span class="feishu-table-switcher__icon">
        <el-icon><Grid /></el-icon>
      </span>
      <span class="feishu-table-switcher__label">{{ label }}</span>
      <span v-if="currentCount" class="feishu-table-switcher__count">{{ currentCount }}</span>
      <el-icon class="feishu-table-switcher__chevron"><ArrowDown /></el-icon>
    </button>
    <template #dropdown>
      <el-dropdown-menu class="feishu-table-switcher-menu">
        <li class="feishu-table-switcher-menu__head" role="presentation">
          <span>数据表</span>
          <span>{{ tables.length }}</span>
        </li>
        <el-dropdown-item
          v-for="table in tables"
          :key="table.id"
          :command="table.id"
          class="feishu-table-switcher-menu__item"
          :class="{ 'is-current': table.id === modelValue }"
        >
          <div class="feishu-table-switcher-item">
            <span class="feishu-table-switcher-item__icon">
              <el-icon><Grid /></el-icon>
            </span>
            <span class="feishu-table-switcher-item__body">
              <span class="feishu-table-switcher-item__name">{{ table.name }}</span>
              <span class="feishu-table-switcher-item__meta">
                <span v-if="table.is_primary" class="feishu-table-switcher-item__badge">主表</span>
                <span>{{ table.record_count.toLocaleString() }} 条</span>
              </span>
            </span>
            <el-icon v-if="table.id === modelValue" class="feishu-table-switcher-item__check">
              <Check />
            </el-icon>
          </div>
        </el-dropdown-item>
      </el-dropdown-menu>
    </template>
  </el-dropdown>
  <div v-else class="feishu-table-switcher is-static">
    <span class="feishu-table-switcher__icon">
      <el-icon><Grid /></el-icon>
    </span>
    <span class="feishu-table-switcher__label">{{ label }}</span>
    <span v-if="currentCount" class="feishu-table-switcher__count">{{ currentCount }}</span>
  </div>
</template>

<style>
/* 下拉面板会传送到 body，因此切换器样式保持全局作用域。 */
.feishu-table-switcher {
  display: inline-flex;
  align-items: center;
  gap: 9px;
  max-width: 100%;
  height: 40px;
  padding: 0 10px 0 5px;
  color: var(--tb-color-text-strong, #101828);
  background: transparent;
  border: 0;
  border-radius: 10px;
  font: inherit;
  cursor: pointer;
  outline: none;
  transition: background-color 160ms ease, box-shadow 160ms ease;
}

.feishu-table-switcher:hover,
.feishu-table-switcher:focus-visible,
.feishu-table-switcher.is-open {
  background: var(--tb-color-surface-hover, #f2f4f7);
}

.feishu-table-switcher:focus-visible {
  box-shadow: 0 0 0 3px rgba(37, 99, 235, .18);
}

.feishu-table-switcher.is-static {
  cursor: default;
}

.feishu-table-switcher.is-static:hover {
  background: transparent;
}

.feishu-table-switcher__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  width: 30px;
  height: 30px;
  color: var(--tb-color-primary, #2563eb);
  background: var(--tb-color-primary-soft, #eef4ff);
  border-radius: 9px;
  font-size: 16px;
  transition: color 160ms ease, background-color 160ms ease;
}

.feishu-table-switcher.is-open .feishu-table-switcher__icon {
  color: #fff;
  background: var(--tb-color-primary, #2563eb);
}

.feishu-table-switcher__label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 14.5px;
  font-weight: 600;
  letter-spacing: -.01em;
}

.feishu-table-switcher__count {
  flex: 0 0 auto;
  padding: 2px 8px;
  color: var(--tb-color-text-muted, #667085);
  background: #f2f4f7;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
  line-height: 1.5;
}

.feishu-table-switcher__chevron {
  flex: 0 0 auto;
  width: 13px;
  height: 13px;
  color: var(--tb-color-text-placeholder, #98a2b3);
  font-size: 13px;
  transition: transform 180ms var(--tb-ease-out, cubic-bezier(.22, 1, .36, 1)), color 160ms ease;
}

.feishu-table-switcher:hover .feishu-table-switcher__chevron {
  color: #475467;
}

.feishu-table-switcher.is-open .feishu-table-switcher__chevron {
  color: var(--tb-color-primary, #2563eb);
  transform: rotate(180deg);
}

.feishu-table-switcher-popper.el-popper {
  padding: 0 !important;
  border: 1px solid var(--tb-color-border, #e4e7ec) !important;
  border-radius: 12px !important;
  box-shadow: var(--tb-shadow-popover, 0 14px 36px rgba(16, 24, 40, .12)) !important;
  overflow: hidden;
}

.feishu-table-switcher-popper .el-popper__arrow {
  display: none;
}

.feishu-table-switcher-popper .el-dropdown-menu {
  min-width: 304px;
  max-width: 380px;
  padding: 6px;
  background: var(--tb-color-surface, #fff);
}

.feishu-table-switcher-menu__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px 10px 7px;
  color: var(--tb-color-text-placeholder, #98a2b3);
  font-size: 11px;
  font-weight: 600;
  letter-spacing: .06em;
  list-style: none;
}

.feishu-table-switcher-menu__item {
  height: auto !important;
  margin: 1px 0;
  padding: 0 !important;
  border-radius: 9px;
  line-height: normal !important;
  transition: background-color 120ms ease;
}

.feishu-table-switcher-menu__item:hover {
  background: #f5f7fb !important;
}

.feishu-table-switcher-menu__item.is-current {
  background: var(--tb-color-primary-softer, #f5f8ff) !important;
}

.feishu-table-switcher-item {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  min-width: 0;
  padding: 7px 10px;
}

.feishu-table-switcher-item__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  width: 28px;
  height: 28px;
  color: #667085;
  background: #f2f4f7;
  border-radius: 8px;
  font-size: 15px;
}

.feishu-table-switcher-menu__item.is-current .feishu-table-switcher-item__icon {
  color: var(--tb-color-primary, #2563eb);
  background: var(--tb-color-primary-soft, #eef4ff);
}

.feishu-table-switcher-item__body {
  display: flex;
  flex: 1 1 auto;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.feishu-table-switcher-item__name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: #344054;
  font-size: 13px;
  font-weight: 500;
}

.feishu-table-switcher-menu__item.is-current .feishu-table-switcher-item__name {
  color: #1d4ed8;
  font-weight: 600;
}

.feishu-table-switcher-item__meta {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex: 0 0 auto;
  margin-left: auto;
  color: #98a2b3;
  font-size: 11.5px;
  font-variant-numeric: tabular-nums;
}

.feishu-table-switcher-item__badge {
  padding: 1px 6px;
  color: #1d4ed8;
  background: #eef4ff;
  border-radius: 5px;
  font-size: 10.5px;
  font-weight: 500;
}

.feishu-table-switcher-item__check {
  flex: 0 0 auto;
  width: 14px;
  height: 14px;
  color: var(--tb-color-primary, #2563eb);
  font-size: 14px;
}

@media (prefers-reduced-motion: reduce) {
  .feishu-table-switcher,
  .feishu-table-switcher__icon,
  .feishu-table-switcher__chevron {
    transition: none;
  }
}
</style>
