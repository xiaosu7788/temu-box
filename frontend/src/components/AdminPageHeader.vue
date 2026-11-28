<script setup lang="ts">
/**
 * 后台内容区统一页头。
 *
 * 原来 15 个 admin 页面每页都重复 `.section-heading > .subpage-title > h2 + p`，
 * 操作按钮塞在标题右边，间距和字号全靠各页自己写。这里把结构固定下来：
 * 左侧标题 + 一句话说明，右侧操作区；需要状态徽标时插在标题后面。
 */
withDefaults(defineProps<{
  title: string
  description?: string
}>(), { description: '' })
</script>

<template>
  <header class="admin-page-header">
    <div class="admin-page-header-copy">
      <h2>
        {{ title }}
        <slot name="meta" />
      </h2>
      <p v-if="description">{{ description }}</p>
    </div>
    <div v-if="$slots.actions" class="admin-page-header-actions">
      <slot name="actions" />
    </div>
  </header>
</template>
