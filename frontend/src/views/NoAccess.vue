<script setup lang="ts">
/**
 * 落地页：账号已启用但一个模块权限都没有。
 *
 * 后端把「显式关掉全部模块」存成哨兵后，这种状态才真正可达。
 * 没有这个页面，路由守卫会把用户和一个空菜单一起留在重定向循环里。
 */
import { Lock } from '@element-plus/icons-vue'
</script>

<template>
  <section class="section-band no-access">
    <div class="no-access-mark"><el-icon><Lock /></el-icon></div>
    <h2>当前账号还没有可用的功能权限</h2>
    <p>管理员还没有给你的账号开通模块。开通后刷新页面就能看到左侧菜单。</p>
    <p class="no-access-hint">刚注册的账号需要先等管理员审核通过。</p>
  </section>
</template>

<style scoped>
.no-access {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  padding: 56px 24px;
  text-align: center;
}

.no-access-mark {
  display: grid;
  place-items: center;
  width: 46px;
  height: 46px;
  margin-bottom: 6px;
  color: var(--text-muted);
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  border-radius: 50%;
}

.no-access-mark .el-icon {
  font-size: 20px;
}

.no-access h2 {
  margin: 0;
  font-size: 16px;
  color: var(--text-strong);
}

.no-access p {
  margin: 0;
  max-width: 420px;
  font-size: 13px;
  line-height: 1.6;
  color: var(--text-muted);
}

.no-access-hint {
  color: var(--text-placeholder);
}
</style>
