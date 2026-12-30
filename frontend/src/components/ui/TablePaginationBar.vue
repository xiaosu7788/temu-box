<script setup lang="ts">
withDefaults(defineProps<{
  total: number
  pageSizes?: number[]
}>(), {
  pageSizes: () => [10, 20, 30, 50, 100],
})

const page = defineModel<number>('page', { required: true })
const pageSize = defineModel<number>('pageSize', { required: true })

const emit = defineEmits<{
  'size-change': []
  'current-change': []
}>()

function handleSizeChange() {
  emit('size-change')
}

function handleCurrentChange() {
  emit('current-change')
}
</script>

<template>
  <div class="ui-pagination-bar">
    <div class="ui-pagination-bar__meta">
      <span class="ui-pagination-bar__total">共 {{ total.toLocaleString() }} 条</span>
      <slot />
    </div>
    <el-pagination
      v-model:current-page="page"
      v-model:page-size="pageSize"
      :page-sizes="pageSizes"
      layout="sizes, prev, pager, next, jumper"
      :total="total"
      @size-change="handleSizeChange"
      @current-change="handleCurrentChange"
    />
  </div>
</template>

<style scoped>
.ui-pagination-bar {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 12px;
  padding-top: 0;
}

.ui-pagination-bar__meta {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.ui-pagination-bar__total {
  color: var(--tb-color-text-muted, #667085);
  font-size: 12.5px;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.ui-pagination-bar :deep(.el-pagination) {
  --el-pagination-font-size: 12.5px;
  --el-pagination-button-width: 30px;
  --el-pagination-button-height: 30px;
  --el-pagination-border-radius: 8px;
  gap: 2px;
}

.ui-pagination-bar :deep(.el-pager li) {
  min-width: 30px;
  height: 30px;
  padding: 0 6px;
  color: #667085;
  background: transparent;
  border-radius: 8px;
  font-weight: 500;
  line-height: 30px;
  transition: background-color 140ms ease, color 140ms ease;
}

.ui-pagination-bar :deep(.el-pager li:hover) {
  color: #101828;
  background: #f2f5f9;
}

.ui-pagination-bar :deep(.el-pager li.is-active) {
  color: #1d4ed8;
  background: #eef4ff;
  font-weight: 600;
}

.ui-pagination-bar :deep(.btn-prev),
.ui-pagination-bar :deep(.btn-next) {
  min-width: 30px;
  height: 30px;
  background: transparent;
  border-radius: 8px;
  transition: background-color 140ms ease, color 140ms ease;
}

.ui-pagination-bar :deep(.btn-prev:hover),
.ui-pagination-bar :deep(.btn-next:hover) {
  background: #f2f5f9;
}

.ui-pagination-bar :deep(.el-select__wrapper) {
  min-height: 30px;
  padding: 0 10px;
  background: #f7f9fc;
  border-radius: 8px;
  box-shadow: 0 0 0 1px #e6ebf2 inset;
  font-size: 12.5px;
  transition: background-color 140ms ease, box-shadow 140ms ease;
}

.ui-pagination-bar :deep(.el-select__wrapper:hover) {
  background: #f3f6fa;
}

.ui-pagination-bar :deep(.el-select__wrapper.is-focused) {
  background: #fff;
  box-shadow: 0 0 0 1px var(--tb-color-primary, #2563eb) inset, 0 0 0 3px rgba(37, 99, 235, .12);
}

.ui-pagination-bar :deep(.el-pagination__jump) {
  color: #667085;
  font-size: 12.5px;
}

.ui-pagination-bar :deep(.el-pagination__editor.el-input) {
  width: 46px;
}

.ui-pagination-bar :deep(.el-pagination__editor .el-input__wrapper) {
  min-height: 30px;
  padding: 0 8px;
  background: #f7f9fc;
  border-radius: 8px;
  box-shadow: 0 0 0 1px #e6ebf2 inset;
}

@media (max-width: 720px) {
  .ui-pagination-bar {
    flex-wrap: wrap;
    justify-content: flex-start;
  }

  .ui-pagination-bar :deep(.el-pagination) {
    flex-wrap: wrap;
    row-gap: 6px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .ui-pagination-bar :deep(.el-pager li),
  .ui-pagination-bar :deep(.btn-prev),
  .ui-pagination-bar :deep(.btn-next),
  .ui-pagination-bar :deep(.el-select__wrapper) {
    transition: none;
  }
}
</style>
