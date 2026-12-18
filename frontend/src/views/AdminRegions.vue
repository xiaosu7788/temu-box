<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { Delete, Edit, MoreFilled, Plus, Refresh } from '@element-plus/icons-vue'
import { useRouter } from 'vue-router'
import { createAdminRegion, deleteAdminRegion, getAdminRegion, getAdminRegions, saveAdminRegion } from '../api'
import { confirmAction, notifyError, notifySuccess } from '../feedback'
import type { RegionModule, RegionProfile, RegionSummary } from '../types'
import AdminPageHeader from '../components/AdminPageHeader.vue'

const router = useRouter()
const regions = ref<RegionSummary[]>([])
const loading = ref(false)
const savingCode = ref('')
const createVisible = ref(false)
const editVisible = ref(false)
const editingProfile = ref<RegionProfile | null>(null)
const MODULE_OPTIONS: Array<{ value: RegionModule; label: string }> = [
  { value: 'orders', label: '订单计算' },
  { value: 'activities', label: '批量活动' },
]
const editForm = reactive({ code: '', name: '', currency: 'CNY', sort_order: 100, enabled_modules: ['orders', 'activities'] as RegionModule[] })
const createForm = reactive({ code: '', name: '', currency: 'CNY', copy_from: '', sort_order: 100, enabled_modules: ['orders', 'activities'] as RegionModule[] })

async function load() {
  loading.value = true
  try { regions.value = await getAdminRegions() } catch (error) { notifyError(error) } finally { loading.value = false }
}

async function updateMeta(region: RegionSummary, values: Partial<RegionSummary>) {
  savingCode.value = region.code
  try {
    const profile = await getAdminRegion(region.code)
    await saveAdminRegion(region.code, { ...profile, ...values })
    notifySuccess('区域设置已保存')
    await load()
  } catch (error) { notifyError(error) } finally { savingCode.value = '' }
}

async function openEdit(region: RegionSummary) {
  savingCode.value = region.code
  try {
    editingProfile.value = await getAdminRegion(region.code)
    Object.assign(editForm, {
      code: editingProfile.value.code,
      name: editingProfile.value.name,
      currency: editingProfile.value.currency,
      sort_order: editingProfile.value.sort_order,
      enabled_modules: [...editingProfile.value.enabled_modules],
    })
    editVisible.value = true
  } catch (error) {
    notifyError(error)
  } finally {
    savingCode.value = ''
  }
}

async function saveEdit() {
  if (!editingProfile.value) return
  if (!editForm.enabled_modules.length) {
    notifyError(new Error('至少启用订单计算或批量活动中的一项'))
    return
  }
  savingCode.value = editingProfile.value.code
  try {
    await saveAdminRegion(editingProfile.value.code, {
      ...editingProfile.value,
      name: editForm.name.trim(),
      currency: editForm.currency.trim().toUpperCase(),
      sort_order: editForm.sort_order,
      enabled_modules: [...editForm.enabled_modules],
    })
    editVisible.value = false
    notifySuccess('区域信息已保存')
    await load()
  } catch (error) {
    notifyError(error)
  } finally {
    savingCode.value = ''
  }
}

async function create() {
  if (!createForm.enabled_modules.length) {
    notifyError(new Error('至少启用订单计算或批量活动中的一项'))
    return
  }
  const firstRegion = regions.value.length === 0
  savingCode.value = 'new'
  try {
    await createAdminRegion({ ...createForm, code: createForm.code.toUpperCase() })
    createVisible.value = false
    Object.assign(createForm, { code: '', name: '', currency: 'CNY', copy_from: regions.value.find((item) => item.is_default)?.code || regions.value[0]?.code || '', sort_order: 100, enabled_modules: ['orders', 'activities'] })
    notifySuccess(firstRegion ? '首个区域已创建并自动设为主区域' : '区域已创建并复制参数')
    await load()
  } catch (error) { notifyError(error) } finally { savingCode.value = '' }
}

function openCreate() {
  Object.assign(createForm, {
    code: '',
    name: '',
    currency: 'CNY',
    copy_from: regions.value.find((item) => item.is_default)?.code || regions.value[0]?.code || '',
    sort_order: 100,
    enabled_modules: ['orders', 'activities'],
  })
  createVisible.value = true
}

function handleRowCommand(command: string, region: RegionSummary) {
  if (command === 'default') void updateMeta(region, { is_default: true, enabled: true })
  if (command === 'toggle') void updateMeta(region, { enabled: !region.enabled })
  if (command === 'delete') void remove(region)
}

async function remove(region: RegionSummary) {
  if (!await confirmAction(`确认删除区域“${region.name}”？`, '删除区域')) return
  try { await deleteAdminRegion(region.code); notifySuccess('区域已删除'); await load() } catch (error) { notifyError(error) }
}

function editParameters(region: RegionSummary) {
  router.push({ path: '/admin/settings', query: { region: region.code } })
}

onMounted(load)
</script>

<template>
  <div class="admin-page admin-regions-page">
    <section class="section-band">
      <AdminPageHeader title="区域设置" description="每个区域可独立启用订单计算和批量活动，并维护各自参数；首个区域自动成为主区域">
        <template #actions>
          <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
          <el-button type="primary" :icon="Plus" @click="openCreate">新增区域</el-button>
        </template>
      </AdminPageHeader>
      <el-table :data="regions" v-loading="loading" stripe>
        <el-table-column prop="name" label="区域" min-width="140" />
        <el-table-column prop="code" label="代码" width="100" />
        <el-table-column prop="currency" label="币种" width="90" />
        <el-table-column prop="sort_order" label="排序" width="80" />
        <el-table-column label="启用业务" min-width="170">
          <template #default="scope">
            <div class="region-module-tags">
              <el-tag v-if="scope.row.enabled_modules.includes('orders')" size="small" type="primary" effect="plain">订单计算</el-tag>
              <el-tag v-if="scope.row.enabled_modules.includes('activities')" size="small" type="success" effect="plain">批量活动</el-tag>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="110"><template #default="scope"><el-tag :type="scope.row.enabled ? 'success' : 'info'">{{ scope.row.enabled ? '启用' : '停用' }}</el-tag></template></el-table-column>
        <el-table-column label="主区域" width="100"><template #default="scope"><el-tag v-if="scope.row.is_default" type="primary" effect="dark" size="small">主区域</el-tag><span v-else class="table-muted">—</span></template></el-table-column>
        <el-table-column label="操作" width="150" align="right">
          <template #default="scope">
            <div class="admin-row-actions">
              <el-button link type="primary" :icon="Edit" :loading="savingCode === scope.row.code" @click="openEdit(scope.row)">编辑</el-button>
              <el-button link type="primary" @click="editParameters(scope.row)">参数</el-button>
              <el-dropdown trigger="click" @command="(command: string) => handleRowCommand(command, scope.row)">
                <el-button link :icon="MoreFilled" aria-label="更多操作" />
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item command="default" :disabled="scope.row.is_default">设为主区域</el-dropdown-item>
                    <el-dropdown-item command="toggle" :disabled="scope.row.is_default">{{ scope.row.enabled ? '停用区域' : '启用区域' }}</el-dropdown-item>
                    <el-dropdown-item command="delete" :icon="Delete" divided :disabled="scope.row.is_default">删除区域</el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </section>

    <el-dialog v-model="editVisible" title="编辑业务区域" width="min(520px, calc(100vw - 32px))" :close-on-click-modal="false">
      <el-form label-position="top">
        <el-form-item label="区域名称"><el-input v-model="editForm.name" maxlength="80" /></el-form-item>
        <div class="region-create-grid">
          <el-form-item label="区域代码"><el-input v-model="editForm.code" disabled /><div class="region-code-hint">区域代码用于关联历史任务，创建后不可修改</div></el-form-item>
          <el-form-item label="币种"><el-input v-model="editForm.currency" maxlength="3" /></el-form-item>
        </div>
        <el-form-item label="显示排序"><el-input-number v-model="editForm.sort_order" :min="-10000" :max="10000" controls-position="right" /></el-form-item>
        <el-form-item label="启用业务">
          <el-checkbox-group v-model="editForm.enabled_modules">
            <el-checkbox v-for="item in MODULE_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</el-checkbox>
          </el-checkbox-group>
        </el-form-item>
      </el-form>
      <template #footer><el-button @click="editVisible = false">取消</el-button><el-button type="primary" :loading="savingCode === editForm.code" :disabled="!editForm.name.trim() || editForm.currency.trim().length !== 3 || !editForm.enabled_modules.length" @click="saveEdit">保存修改</el-button></template>
    </el-dialog>

    <el-dialog v-model="createVisible" title="新增业务区域" width="min(520px, calc(100vw - 32px))" :close-on-click-modal="false">
      <el-form label-position="top">
        <el-form-item label="区域名称"><el-input v-model="createForm.name" maxlength="80" placeholder="例如：欧洲区" /></el-form-item>
        <div class="region-create-grid"><el-form-item label="区域代码"><el-input v-model="createForm.code" maxlength="16" placeholder="例如：EU" /></el-form-item><el-form-item label="币种"><el-input v-model="createForm.currency" maxlength="3" /></el-form-item></div>
        <el-form-item label="复制现有配置"><el-select v-model="createForm.copy_from"><el-option v-for="region in regions" :key="region.code" :label="region.name" :value="region.code" /></el-select></el-form-item>
        <el-form-item label="启用业务">
          <el-checkbox-group v-model="createForm.enabled_modules">
            <el-checkbox v-for="item in MODULE_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</el-checkbox>
          </el-checkbox-group>
        </el-form-item>
      </el-form>
      <template #footer><el-button @click="createVisible = false">取消</el-button><el-button type="primary" :loading="savingCode === 'new'" :disabled="!createForm.name.trim() || createForm.code.trim().length < 2 || !createForm.enabled_modules.length" @click="create">创建区域</el-button></template>
    </el-dialog>
  </div>
</template>

<style scoped>
.region-module-tags { display: flex; flex-wrap: wrap; gap: 5px; }
</style>
