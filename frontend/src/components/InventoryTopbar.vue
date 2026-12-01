<script setup lang="ts">
/**
 * 库存页标题行（用户端与后台共用）。
 *
 * 现在是**内容区的第一行**，不再占用全局顶栏——全局顶栏统一显示面包屑/搜索/版本/用户
 * （用户端为页面标题/区域品类），与其他模块保持一致。
 * 左侧标题/标签/摘要 + 右侧操作区（通过默认插槽传入按钮与选择器）。
 */
interface TopbarSummaryItem {
  label: string
  value: string | number
}

withDefaults(
  defineProps<{
    title?: string
    subtitle?: string
    admin?: boolean
    summary?: TopbarSummaryItem[]
  }>(),
  {
    title: '库存管理',
    subtitle: '',
    admin: false,
    summary: () => [],
  },
)
</script>

<template>
  <div class="inventory-topbar">
    <div class="inventory-topbar-copy">
      <div class="inventory-title-line">
        <h1>{{ title }}</h1>
        <el-tag v-if="admin" size="small" type="warning">管理员</el-tag>
        <span v-if="subtitle" class="inventory-title-subtitle">{{ subtitle }}</span>
      </div>
      <div v-if="summary.length" class="inventory-topbar-summary">
        <span v-for="item in summary" :key="item.label">
          {{ item.label }} <strong>{{ item.value }}</strong>
        </span>
      </div>
    </div>
    <div class="inventory-topbar-actions">
      <slot />
    </div>
  </div>
</template>
