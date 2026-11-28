<script setup lang="ts">
/**
 * 后台内容区统一筛选栏。
 *
 * 负责布局，不负责筛选逻辑：筛选项和按钮由页面通过默认插槽传入，
 * 右侧统计/提示通过 `stats` 插槽传入，避免每个页面各写一套 flex 和间距。
 */
</script>

<template>
  <section class="admin-filter-bar">
    <div class="admin-filter-bar-items">
      <slot />
    </div>
    <div v-if="$slots.stats" class="admin-filter-bar-stats">
      <slot name="stats" />
    </div>
  </section>
</template>
