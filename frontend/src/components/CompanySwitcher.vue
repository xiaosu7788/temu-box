<script setup lang="ts">
/**
 * 公司视角切换器（仅管理员）。
 *
 * 管理员可以切到任意公司查看/操作那家公司的数据；普通用户看不到这个入口——
 * 他们的数据域恒等于自己绑定的公司，后端也会忽略他们带的 `X-Company-Id`。
 */
import { computed, onMounted, ref } from 'vue'
import { OfficeBuilding } from '@element-plus/icons-vue'
import { getCompanies } from '../api'
import type { Company } from '../api'
import { activeCompanyId, setActiveCompany } from '../companyState'
import { isAdminUser } from '../permissions'

const companies = ref<Company[]>([])
const loading = ref(false)

const currentName = computed(() => {
  if (!activeCompanyId.value) return '我的公司'
  return companies.value.find((item) => item.id === activeCompanyId.value)?.name || '我的公司'
})

onMounted(async () => {
  if (!isAdminUser.value) return
  loading.value = true
  try {
    companies.value = await getCompanies()
  } catch {
    companies.value = []
  } finally {
    loading.value = false
  }
})

function change(value: number | 0) {
  setActiveCompany(value ? Number(value) : null)
  // 整页重载：品类、区域、成本参数、库存都要按新公司重新取，避免残留旧数据
  window.location.reload()
}
</script>

<template>
  <el-dropdown v-if="isAdminUser && companies.length > 1" trigger="click" @command="change">
    <button class="company-switch" type="button" :title="`当前视角：${currentName}`">
      <el-icon><OfficeBuilding /></el-icon>
      <span class="company-switch__name">{{ currentName }}</span>
      <span v-if="activeCompanyId" class="company-switch__flag">切换中</span>
    </button>
    <template #dropdown>
      <el-dropdown-menu>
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
  transition: border-color .15s ease, color .15s ease;
}

.company-switch:hover {
  color: var(--primary);
  border-color: #c7d7f5;
}

.company-switch__name {
  max-width: 120px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.company-switch__flag {
  padding: 0 5px;
  color: var(--primary);
  background: #eef3ff;
  border-radius: 4px;
  font-size: 11px;
}

.company-switch__off {
  color: var(--text-muted);
  font-size: 12px;
}
</style>
