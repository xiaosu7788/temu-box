<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { Delete, Edit, Plus, Refresh } from '@element-plus/icons-vue'
import { deletePermissionGroup, getAdminCategories, getPermissionCatalog, getPermissionGroups } from '../api'
import type { PermissionGroup } from '../api'
import type { PermissionCatalog } from '../types'
import { confirmAction, notifyError, notifySuccess } from '../feedback'
import AdminPageHeader from '../components/AdminPageHeader.vue'
import PermissionEditor from '../components/PermissionEditor.vue'

const groups = ref<PermissionGroup[]>([])
const catalog = ref<PermissionCatalog | null>(null)
const categories = ref<Array<{ code: string; name: string }>>([])
const loading = ref(false)
const editorVisible = ref(false)
const editing = ref<PermissionGroup | null>(null)

async function load() {
  loading.value = true
  try {
    const [groupRows, permissionCatalog, categoryPage] = await Promise.all([
      getPermissionGroups(),
      getPermissionCatalog(),
      getAdminCategories(),
    ])
    groups.value = groupRows
    catalog.value = permissionCatalog
    categories.value = (categoryPage.items || []).filter((item) => item.enabled).map((item) => ({ code: item.code, name: item.name }))
  } catch (error) {
    notifyError(error)
  } finally {
    loading.value = false
  }
}

function openCreate() {
  editing.value = null
  editorVisible.value = true
}

function openEdit(group: PermissionGroup) {
  editing.value = group
  editorVisible.value = true
}

async function remove(group: PermissionGroup) {
  if (!await confirmAction(`删除权限组「${group.name}」？已套用到用户的权限不会改变。`, '删除权限组')) return
  try {
    await deletePermissionGroup(group.id)
    notifySuccess('权限组已删除')
    await load()
  } catch (error) {
    notifyError(error)
  }
}

async function editorSaved() {
  await load()
}

function permissionSummary(group: PermissionGroup): string {
  const p = group.permissions
  const count = p.modules.length + p.store_modules.length + p.admin_modules.length
  const categoryText = p.categories.includes('*') ? '全部品类' : `${p.categories.length} 个品类`
  return `${count} 项权限 · ${categoryText}`
}

onMounted(load)
</script>

<template>
  <div class="admin-page">
    <section class="section-band">
      <AdminPageHeader title="权限组" description="保存常用的功能与品类权限组合；套用到用户后是独立快照，后续修改权限组不会改动已有用户。">
        <template #actions>
          <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
          <el-button type="primary" :icon="Plus" @click="openCreate">新建权限组</el-button>
        </template>
      </AdminPageHeader>

      <el-empty v-if="!loading && !groups.length" description="还没有权限组，创建后可在用户权限设置中一键套用" />
      <el-table v-else :data="groups" v-loading="loading" stripe>
        <el-table-column prop="name" label="权限组名称" min-width="180" />
        <el-table-column prop="description" label="说明" min-width="240">
          <template #default="scope"><span :class="{ 'table-muted': !scope.row.description }">{{ scope.row.description || '—' }}</span></template>
        </el-table-column>
        <el-table-column label="权限范围" min-width="220">
          <template #default="scope">{{ permissionSummary(scope.row) }}</template>
        </el-table-column>
        <el-table-column label="更新时间" width="190">
          <template #default="scope">{{ scope.row.updated_at ? new Date(scope.row.updated_at).toLocaleString() : '—' }}</template>
        </el-table-column>
        <el-table-column label="操作" width="150" align="right">
          <template #default="scope">
            <div class="admin-row-actions">
              <el-button link type="primary" :icon="Edit" @click="openEdit(scope.row)">编辑</el-button>
              <el-button link type="danger" :icon="Delete" @click="remove(scope.row)">删除</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </section>

    <PermissionEditor
      v-model="editorVisible"
      mode="group"
      :group="editing"
      :users="[]"
      :catalog="catalog"
      :categories="categories"
      @saved="editorSaved"
    />
  </div>
</template>
