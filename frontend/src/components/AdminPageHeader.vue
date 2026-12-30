<script setup lang="ts">
/**
 * 后台页面操作区。页面标题已经由顶部面包屑展示，这里只保留右侧操作按钮。
 */
</script>

<template>
  <header v-if="$slots.actions" class="admin-page-header admin-page-header--actions-only">
    <div class="admin-page-header-actions">
      <slot name="actions" />
    </div>
  </header>
</template>
