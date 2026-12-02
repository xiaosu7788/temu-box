<script setup lang="ts">
/**
 * 公司视角切换器（仅管理员）。
 *
 * 管理员可以切到任意公司查看/操作那家公司的数据；普通用户看不到这个入口——
 * 他们的数据域恒等于自己绑定的公司，后端也会忽略他们带的 `X-Company-Id`。
 */
import { onMounted } from 'vue'
import { OfficeBuilding } from '@element-plus/icons-vue'
import {
  activeCompanyId,
  activeCompanyLabel,
  companies,
  isSwitched,
  loadCompanies,
  setActiveCompany,
} from '../companyState'
import { isAdminUser } from '../permissions'

onMounted(() => {
  if (isAdminUser.value) void loadCompanies()
})

function change(value: number | 0) {
  setActiveCompany(value ? Number(value) : null)
  // 整页重载：品类、区域、成本参数、库存都要按新公司重新取，避免残留旧数据
  window.location.reload()
}
</script>

<template>
  <el-dropdown v-if="isAdminUser && companies.length > 1" trigger="click" @command="change">
    <button class="company-switch" :class="{ 'is-switched': isSwitched }" type="button" :title="isSwitched ? `正在以「${activeCompanyLabel}」的视角操作：这里看到的、改的都是这家公司的数据。点此切回自己的公司。` : '切换公司视角：切换后看到的是该公司的品类、区域、成本参数与库存'">
      <el-icon><OfficeBuilding /></el-icon>
      <span class="company-switch__name">{{ activeCompanyLabel }}</span>
      <span v-if="isSwitched" class="company-switch__flag">代为查看</span>
    </button>
    <template #dropdown>
      <el-dropdown-menu>
        <el-dropdown-item disabled class="company-switch__title">切换公司视角</el-dropdown-item>
        <el-dropdown-item :command="0">
          我的公司
        </el-dropdown-item>
        <el-dropdown-item v-for="item in companies" :key="item.id" :command="item.id" divided>
          {{ item.name }}
          <span v-if="item.status !== 'active'" class="company-switch__off">（已停用）</span>
        </el-dropdown-item>
      </el-dropdown-menu>
    </template>
  </el-dropdown>
</template>

<style scoped>
.company-switch {
  display: flex;
  align-items: center;
  gap: 6px;
  height: 32px;
  padding: 0 10px;
  color: var(--text-regular);
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  border-radius: 8px;
  cursor: pointer;
  font-size: 13px;
  transition: border-color .15s ease, color .15s ease, background .15s ease;
}

.company-switch:hover {
  color: var(--primary);
  border-color: #c7d7f5;
}

/* 切到别家公司时给个明显的底色，避免「以为在改自己的数据」 */
.company-switch.is-switched {
  color: #8a4b00;
  background: #fff7e6;
  border-color: #f5c77e;
}

.company-switch__name {
  max-width: 140px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.company-switch__flag {
  padding: 0 5px;
  color: #8a4b00;
  background: #ffe9bf;
  border-radius: 4px;
  font-size: 11px;
}

.company-switch__off {
  color: var(--text-muted);
  font-size: 12px;
}

.company-switch__title {
  color: var(--text-muted);
  font-size: 12px;
}
</style>
