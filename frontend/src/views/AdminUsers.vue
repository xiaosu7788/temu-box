<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ArrowDown, Check, CloseBold, Delete, EditPen, MoreFilled, OfficeBuilding, Refresh, Search, Select, Shop, User as UserIcon, WarningFilled } from '@element-plus/icons-vue'
import {
  bulkDeleteAdminUsers,
  bulkUpdateAdminUsers,
  deleteAdminUser,
  getAdminUsers,
  getCategories,
  getCompanies,
  getMe,
  getPermissionCatalog,
  getPermissionGroups,
  updateAdminUser,
  updateUserStatus,
} from '../api'
import type { Company, PermissionGroup } from '../api'
import { confirmAction, notifyError, notifySuccess } from '../feedback'
import { activeCompanyId } from '../companyState'
import PermissionEditor from '../components/PermissionEditor.vue'
import AdminPageHeader from '../components/AdminPageHeader.vue'
import AdminFilterBar from '../components/AdminFilterBar.vue'
import type { PermissionCatalog, User } from '../types'
import { isAdminUser } from '../permissions'

const users = ref<User[]>([])
const selectedUsers = ref<User[]>([])
const loading = ref(false)
const saving = ref(false)
const deleting = ref<number | null>(null)
const bulkSaving = ref(false)
const editing = ref<User | null>(null)
const editDialogVisible = ref(false)
const bulkDialogVisible = ref(false)

/** 权限面板：单用户 / 批量共用同一个抽屉 */
const permissionVisible = ref(false)
const permissionUsers = ref<User[]>([])
const catalog = ref<PermissionCatalog | null>(null)

/** 可供分配的品类（管理员接口一次拿全量） */
const categoryOptions = ref<Array<{ code: string; name: string }>>([])

/** 公司分组（数据域）：绑定后该用户只能访问本公司的业务数据 */
const companyOptions = ref<Company[]>([])

const editForm = reactive({ username: '', display_name: '', note: '', password: '', company_id: null as number | null })
// 换绑公司：独立的轻量弹窗，避免和「编辑资料」混在一起（数据域属于权限范畴）
const companyDialogVisible = ref(false)
const companyTarget = ref<User | null>(null)
const companySaving = ref(false)
const companyForm = reactive({ company_id: null as number | null })
/** 当前登录账号 id：管理员改自己的公司后要刷新页面，否则视角会错位 */
const currentUserId = ref<number | null>(null)
// 审核通过时顺带指定归属公司：新用户注册后落在「默认公司」，不一定是管理员想要的那家
const approveDialogVisible = ref(false)
const approveTargets = ref<User[]>([])
const approveCompanyId = ref<number | null>(null)
const approvePermissionGroupId = ref<number | null>(null)
const approvePermissionGroups = ref<PermissionGroup[]>([])
const approveSaving = ref(false)
const approveIsBulk = computed(() => approveTargets.value.length > 1)
const canApplyApprovalGroup = computed(() => isAdminUser.value && approveTargets.value.length > 0 && approveTargets.value.every((user) => user.status === 'pending'))
const selectedApprovalGroup = computed(() => approvePermissionGroups.value.find((item) => item.id === approvePermissionGroupId.value) ?? null)

function approvalGroupSuffix(): string {
  const group = approvePermissionGroups.value.find((item) => item.id === approvePermissionGroupId.value)
  return group ? `，套用权限组「${group.name}」` : ''
}

function approvalGroupSummary(group: PermissionGroup): string {
  const modules = group.permissions.modules.length + group.permissions.store_modules.length
  const categoryText = group.permissions.categories.includes('*') ? '全部品类' : `${group.permissions.categories.length} 项品类`
  const adminText = group.permissions.admin_modules.length ? ` · ${group.permissions.admin_modules.length} 个后台页面` : ''
  return `${modules} 项权限 · ${categoryText}${adminText}`
}

function companyNameOf(id: number | null): string {
  return companyOptions.value.find((item) => item.id === id)?.name || ''
}

/** 默认选中管理员当前的公司视角；没切视角就沿用用户现有归属 */
async function openApproveDialog(targets: User[]) {
  approveTargets.value = targets
  approveCompanyId.value = activeCompanyId.value ?? targets[0]?.company_id ?? null
  approvePermissionGroupId.value = null
  approveDialogVisible.value = true
  if (isAdminUser.value) {
    try {
      approvePermissionGroups.value = await getPermissionGroups()
    } catch (error) {
      notifyError(error)
    }
  }
}

async function confirmApprove() {
  if (!approveTargets.value.length) return
  if (approvePermissionGroupId.value && !isAdminUser.value) {
    notifyError(new Error('只有管理员可以在审核时套用权限组'))
    return
  }
  if (!approveCompanyId.value) {
    notifyError(new Error('请选择归属公司'))
    return
  }
  approveSaving.value = true
  try {
    if (approveTargets.value.length === 1) {
      const updated = await updateUserStatus(approveTargets.value[0].id, 'approve', approveCompanyId.value, approvePermissionGroupId.value)
      const idx = users.value.findIndex((item) => item.id === updated.id)
      if (idx >= 0) users.value[idx] = { ...users.value[idx], ...updated }
      notifySuccess(`已通过审核，归属「${updated.company_name || companyNameOf(approveCompanyId.value)}」${approvalGroupSuffix()}`)
    } else {
      const ids = approveTargets.value.map((item) => item.id)
      const result = await bulkUpdateAdminUsers({
        user_ids: ids,
        status: 'approved',
        company_id: approveCompanyId.value,
        ...(approvePermissionGroupId.value ? { permission_group_id: approvePermissionGroupId.value } : {}),
      })
      selectedUsers.value = []
      notifySuccess(`已通过 ${result.updated} 个用户，归属「${companyNameOf(approveCompanyId.value)}」${approvalGroupSuffix()}`)
    }
    approveDialogVisible.value = false
    approveTargets.value = []
    await load()
  } catch (error) {
    notifyError(error)
  } finally {
    approveSaving.value = false
  }
}
const bulkForm = reactive({ setDisplayName: false, display_name: '', setNote: false, note: '', setCompany: false, company_id: null as number | null })
const selectedIds = computed(() => selectedUsers.value.filter((user) => user.role !== 'admin').map((user) => user.id))
const canBulkEdit = computed(() => bulkForm.setDisplayName || bulkForm.setNote || bulkForm.setCompany)

// ---- 检索与筛选：用户多了以后表格必须有入口，不然只能翻页找 ----
const keyword = ref('')
const statusFilter = ref<'all' | 'pending' | 'approved' | 'rejected'>('all')
/** 公司筛选：'all' = 全部；'none' = 未分配公司；数字 = 指定公司 */
const companyFilter = ref<'all' | 'none' | number>('all')
const permFilter = ref<'all' | 'no_modules' | 'no_categories' | 'store'>('all')

const moduleLabels = computed(() => {
  const map: Record<string, string> = {}
  for (const item of catalog.value?.modules ?? []) map[item.key] = item.label
  return map
})
const storeLabels = computed(() => {
  const map: Record<string, string> = {}
  for (const item of catalog.value?.store_modules ?? []) map[item.key] = item.label
  return map
})

function effectiveModules(user: User): string[] {
  return user.effective_modules ?? user.modules ?? []
}

function moduleTags(user: User): string[] {
  return effectiveModules(user).map((key) => moduleLabels.value[key] || key)
}

function storeTag(user: User): string {
  const subs = user.effective_store_modules ?? []
  if (!subs.length) return ''
  return subs.map((key) => storeLabels.value[key] || key).slice(0, 2).join(' · ')
}

function categoryText(user: User): string {
  if (user.categories_all) return '全部品类'
  const count = (user.categories ?? []).length
  return count ? `${count} 个品类` : '未配置品类'
}

/** 后台管理权限的中文名（列表里只显示前 1~2 个，多了显示数量） */
const adminLabels: Record<string, string> = {
  monitoring: '系统监控',
  tasks: '任务记录',
  inventory: '库存管理',
  categories: '品类管理',
  regions: '区域设置',
  settings: '成本参数',
  activity: '活动设置',
  store_users: '店铺用户',
  store_center: '店铺日志',
  users: '用户管理',
  system: '系统设置',
}

function adminTag(user: User): string {
  const keys = user.effective_admin_modules ?? user.admin_modules ?? []
  if (!keys.length) return ''
  if (user.admin_modules_all) return '后台 · 全部'
  const labels = keys.map((key) => adminLabels[key] || key)
  return `后台 · ${labels.slice(0, 2).join('/')}${labels.length > 2 ? ` 等 ${labels.length} 页` : ''}`
}

/** 按公司筛选后的用户集合：统计卡片和列表都以它为基准 */
const companyFilteredUsers = computed(() => {
  if (companyFilter.value === 'all') return users.value
  if (companyFilter.value === 'none') return users.value.filter((user) => !user.company_id)
  return users.value.filter((user) => user.company_id === companyFilter.value)
})

/** 有未分配公司的账号时才显示这个筛选项，避免多一个永远为空的选项 */
const hasUnassignedUser = computed(() => users.value.some((user) => !user.company_id))

const filteredUsers = computed(() => {
  const text = keyword.value.trim().toLowerCase()
  return companyFilteredUsers.value.filter((user) => {
    if (text) {
      const haystack = `${user.username} ${user.display_name || ''} ${user.note || ''}`.toLowerCase()
      if (!haystack.includes(text)) return false
    }
    if (statusFilter.value !== 'all' && user.status !== statusFilter.value) return false
    if (permFilter.value === 'no_modules') {
      if (user.role === 'admin') return false
      if (effectiveModules(user).length) return false
    }
    if (permFilter.value === 'no_categories') {
      if (user.role === 'admin') return false
      if (user.categories_all || (user.categories ?? []).length) return false
    }
    if (permFilter.value === 'store') {
      if (user.role !== 'admin' && !effectiveModules(user).includes('store')) return false
    }
    return true
  })
})

const stats = computed(() => {
  const normal = companyFilteredUsers.value.filter((user) => user.role !== 'admin')
  return {
    total: normal.length,
    pending: normal.filter((user) => user.status === 'pending').length,
    noCategory: normal.filter((user) => !user.categories_all && !(user.categories ?? []).length).length,
    store: normal.filter((user) => effectiveModules(user).includes('store')).length,
  }
})

/** 指标卡既是概览也是快捷筛选：点一下就把表格过滤到对应人群 */
function applyQuickFilter(key: 'all' | 'pending' | 'noCategory' | 'store') {
  statusFilter.value = key === 'pending' ? 'pending' : 'all'
  permFilter.value = key === 'noCategory' ? 'no_categories' : key === 'store' ? 'store' : 'all'
}

const activeQuickFilter = computed(() => {
  if (statusFilter.value === 'pending' && permFilter.value === 'all') return 'pending'
  if (statusFilter.value === 'all' && permFilter.value === 'no_categories') return 'noCategory'
  if (statusFilter.value === 'all' && permFilter.value === 'store') return 'store'
  if (statusFilter.value === 'all' && permFilter.value === 'all') return 'all'
  return ''
})

async function load() {
  loading.value = true
  try {
    users.value = await getAdminUsers()
    const currentIds = new Set(users.value.map((user) => user.id))
    selectedUsers.value = selectedUsers.value.filter((user) => currentIds.has(user.id))
  } catch (error) {
    notifyError(error)
  } finally {
    loading.value = false
  }
}

async function loadCatalog() {
  try {
    catalog.value = await getPermissionCatalog()
  } catch {
    catalog.value = null
  }
}

/** 拉公司列表：绑定用户时用，失败不影响其它功能 */
async function loadCompanyOptions() {
  try {
    companyOptions.value = await getCompanies()
  } catch {
    companyOptions.value = []
  }
}

async function loadCurrentUser() {
  try {
    currentUserId.value = (await getMe()).id
  } catch {
    currentUserId.value = null
  }
}

/** 拉品类列表（/api/categories 已按当前用户过滤，管理员是全量） */
async function loadCategoryOptions() {
  try {
    const list = await getCategories()
    categoryOptions.value = (list || []).map((c) => ({ code: c.code, name: c.name || c.code }))
  } catch {
    categoryOptions.value = []
  }
}

function canSelect(row: User) {
  return row.role !== 'admin'
}

function onSelectionChange(rows: User[]) {
  selectedUsers.value = rows.filter((user) => user.role !== 'admin')
}

function formatLocalDateTime(value?: string | null) {
  if (!value) return '-'
  const date = new Date(value)
  if (!Number.isFinite(date.getTime())) return value
  const pad = (part: number) => String(part).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}

async function changeStatus(user: User, action: 'approve' | 'enable' | 'disable') {
  // 审核通过要选公司：新用户注册时落在「默认公司」，不一定是对的
  if (action === 'approve') {
    openApproveDialog([user])
    return
  }
  try {
    Object.assign(user, await updateUserStatus(user.id, action))
    notifySuccess(action === 'disable' ? '用户已禁用' : '用户已启用')
  } catch (error) {
    notifyError(error)
  }
}

function statusText(status: User['status']) {
  return { pending: '待审核', approved: '已启用', rejected: '已禁用' }[status] || status
}

function statusType(status: User['status']) {
  return status === 'approved' ? 'success' : status === 'rejected' ? 'info' : 'warning'
}

// ---- 权限面板 ----
function openPermissions(target: User | User[]) {
  permissionUsers.value = Array.isArray(target) ? target : [target]
  permissionVisible.value = true
  if (!catalog.value) void loadCatalog()
  if (!categoryOptions.value.length) void loadCategoryOptions()
}

async function onPermissionsSaved() {
  selectedUsers.value = []
  await load()
}

// ---- 编辑资料（权限已移出这个弹窗）----
function openEdit(user: User) {
  editing.value = user
  editForm.username = user.username
  editForm.display_name = user.display_name || ''
  editForm.note = user.note || ''
  editForm.password = ''
  editForm.company_id = user.company_id ?? null
  editDialogVisible.value = true
}

/** 换绑公司：数据域变更，单独一个弹窗 */
function openCompany(user: User) {
  companyTarget.value = user
  companyForm.company_id = user.company_id ?? null
  companyDialogVisible.value = true
}

async function saveCompany() {
  if (!companyTarget.value) return
  if (!companyForm.company_id) {
    notifyError(new Error('请选择要绑定到哪家公司'))
    return
  }
  companySaving.value = true
  try {
    const updated = await updateAdminUser(companyTarget.value.id, { company_id: companyForm.company_id })
    const idx = users.value.findIndex((u) => u.id === updated.id)
    if (idx >= 0) users.value[idx] = { ...users.value[idx], ...updated }
    companyDialogVisible.value = false
    companyTarget.value = null
    // 改的是自己：视角跟着变，整页重载一次最稳妥
    if (updated.id === currentUserId.value) {
      notifySuccess('已更换自己的所属公司，页面将刷新')
      setTimeout(() => window.location.reload(), 700)
      return
    }
    notifySuccess(`已把 ${updated.username} 绑定到「${updated.company_name || ''}」`)
  } catch (error) {
    notifyError(error)
  } finally {
    companySaving.value = false
  }
}

async function saveUser() {
  if (!editing.value) return
  saving.value = true
  try {
    const targetId = editing.value.id
    const updated = await updateAdminUser(targetId, {
      username: editForm.username.trim(),
      display_name: editForm.display_name.trim(),
      note: editForm.note.trim(),
      password: editForm.password || undefined,
      ...(editForm.company_id ? { company_id: editForm.company_id } : {}),
    })
    Object.assign(editing.value, updated)
    // 列表里的对象也要同步：openEdit 读的是 users 里的那一份，
    // 只更新 editing 的话，重新打开弹窗看到的还是旧值（品类权限勾选丢失就是这么来的）
    const idx = users.value.findIndex((u) => u.id === targetId)
    if (idx >= 0) users.value[idx] = { ...users.value[idx], ...updated }
    editDialogVisible.value = false
    editing.value = null
    notifySuccess('用户信息已更新')
  } catch (error) {
    notifyError(error)
  } finally {
    saving.value = false
  }
}

async function removeUser(user: User) {
  if (user.role === 'admin') return
  if (!await confirmAction(`删除用户 ${user.username}？用户将无法继续登录，历史任务记录会保留。`, '确认删除用户')) return
  deleting.value = user.id
  try {
    await deleteAdminUser(user.id)
    users.value = users.value.filter((item) => item.id !== user.id)
    selectedUsers.value = selectedUsers.value.filter((item) => item.id !== user.id)
    notifySuccess('用户已删除')
  } catch (error) {
    notifyError(error)
  } finally {
    deleting.value = null
  }
}

function handleRowCommand(command: string, user: User) {
  if (command === 'edit') openEdit(user)
  if (command === 'company') openCompany(user)
  if (command === 'delete') void removeUser(user)
}

// ---- 批量操作 ----
function openBulkEdit() {
  bulkForm.setDisplayName = false
  bulkForm.display_name = ''
  bulkForm.setNote = false
  bulkForm.note = ''
  bulkForm.setCompany = false
  bulkForm.company_id = null
  bulkDialogVisible.value = true
}

async function saveBulkEdit() {
  if (!selectedIds.value.length || !canBulkEdit.value) return
  bulkSaving.value = true
  const payload: { user_ids: number[]; display_name?: string; note?: string; company_id?: number } = { user_ids: selectedIds.value }
  if (bulkForm.setDisplayName) payload.display_name = bulkForm.display_name.trim()
  if (bulkForm.setNote) payload.note = bulkForm.note.trim()
  if (bulkForm.setCompany && bulkForm.company_id) payload.company_id = bulkForm.company_id
  try {
    await bulkUpdateAdminUsers(payload)
    bulkDialogVisible.value = false
    selectedUsers.value = []
    await load()
    notifySuccess(`已批量编辑 ${payload.user_ids.length} 个用户`)
  } catch (error) {
    notifyError(error)
  } finally {
    bulkSaving.value = false
  }
}

async function bulkSetStatus(status: 'approved' | 'rejected') {
  if (!selectedIds.value.length) return
  if (status === 'approved') {
    openApproveDialog([...selectedUsers.value])
    return
  }
  const label = '禁用'
  if (!await confirmAction(`确定${label}选中的 ${selectedIds.value.length} 个用户吗？`, `批量${label}`)) return
  bulkSaving.value = true
  try {
    const result = await bulkUpdateAdminUsers({ user_ids: selectedIds.value, status })
    selectedUsers.value = []
    await load()
    notifySuccess(`已${label} ${result.updated} 个用户`)
  } catch (error) {
    notifyError(error)
  } finally {
    bulkSaving.value = false
  }
}

async function bulkDelete() {
  const ids = [...selectedIds.value]
  if (!ids.length || !await confirmAction(`确定删除选中的 ${ids.length} 个用户吗？历史任务记录会保留。`, '批量删除用户')) return
  bulkSaving.value = true
  try {
    const result = await bulkDeleteAdminUsers(ids)
    selectedUsers.value = []
    await load()
    notifySuccess(`已删除 ${result.deleted} 个用户`)
  } catch (error) {
    notifyError(error)
  } finally {
    bulkSaving.value = false
  }
}

function handleBulkCommand(command: string) {
  if (command === 'permission') openPermissions(selectedUsers.value.filter((user) => user.role !== 'admin'))
  if (command === 'edit') openBulkEdit()
  if (command === 'enable') void bulkSetStatus('approved')
  if (command === 'disable') void bulkSetStatus('rejected')
  if (command === 'delete') void bulkDelete()
}

onMounted(() => {
  void load()
  void loadCatalog()
  void loadCategoryOptions()
  void loadCompanyOptions()
  void loadCurrentUser()
})
</script>

<template>
  <section class="section-band admin-subpage admin-users-page">
    <AdminPageHeader title="用户管理" description="审核账号、配置功能权限与品类范围——权限点「权限」单独设置，和账号资料分开">
      <template #actions>
        <div class="user-toolbar">
        <el-tag v-if="selectedIds.length" type="primary" effect="plain">已选 {{ selectedIds.length }} 人</el-tag>
        <el-dropdown v-if="selectedIds.length" trigger="click" @command="handleBulkCommand">
          <el-button type="primary" :icon="MoreFilled" :loading="bulkSaving">
            批量操作<el-icon class="el-icon--right"><ArrowDown /></el-icon>
          </el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="permission" :icon="Select">批量设置权限</el-dropdown-item>
              <el-dropdown-item command="edit" :icon="EditPen">批量编辑名称/备注</el-dropdown-item>
              <el-dropdown-item command="enable" :icon="Check">批量启用</el-dropdown-item>
              <el-dropdown-item command="disable" :icon="CloseBold">批量禁用</el-dropdown-item>
              <el-dropdown-item command="delete" :icon="Delete" divided>批量删除</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
        <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
        </div>
      </template>
    </AdminPageHeader>

    <!-- 指标卡：先回答「用户群里现在有几件事要处理」，点卡片即筛选 -->
    <div class="admin-stat-grid">
      <button type="button" class="admin-stat-card" :class="{ active: activeQuickFilter === 'all' }" @click="applyQuickFilter('all')">
        <span class="admin-stat-card__icon is-blue"><el-icon><UserIcon /></el-icon></span>
        <span class="admin-stat-card__body">
          <strong class="admin-stat-card__value">{{ stats.total }}</strong>
          <span class="admin-stat-card__label">全部用户</span>
        </span>
      </button>
      <button type="button" class="admin-stat-card" :class="{ active: activeQuickFilter === 'pending' }" @click="applyQuickFilter('pending')">
        <span class="admin-stat-card__icon is-orange"><el-icon><WarningFilled /></el-icon></span>
        <span class="admin-stat-card__body">
          <strong class="admin-stat-card__value">{{ stats.pending }}</strong>
          <span class="admin-stat-card__label">待审核</span>
        </span>
      </button>
      <button type="button" class="admin-stat-card" :class="{ active: activeQuickFilter === 'noCategory' }" @click="applyQuickFilter('noCategory')">
        <span class="admin-stat-card__icon is-red"><el-icon><CloseBold /></el-icon></span>
        <span class="admin-stat-card__body">
          <strong class="admin-stat-card__value">{{ stats.noCategory }}</strong>
          <span class="admin-stat-card__label">未配品类</span>
        </span>
      </button>
      <button type="button" class="admin-stat-card" :class="{ active: activeQuickFilter === 'store' }" @click="applyQuickFilter('store')">
        <span class="admin-stat-card__icon is-green"><el-icon><Shop /></el-icon></span>
        <span class="admin-stat-card__body">
          <strong class="admin-stat-card__value">{{ stats.store }}</strong>
          <span class="admin-stat-card__label">已开通店铺</span>
        </span>
      </button>
    </div>

    <AdminFilterBar>
      <el-input v-model="keyword" :prefix-icon="Search" clearable placeholder="搜索用户名 / 显示名称 / 备注" class="filter-search" />
      <el-select v-model="statusFilter" class="filter-select" aria-label="按状态筛选">
        <el-option label="全部状态" value="all" />
        <el-option label="待审核" value="pending" />
        <el-option label="已启用" value="approved" />
        <el-option label="已禁用" value="rejected" />
      </el-select>
      <el-select v-model="companyFilter" class="filter-select" aria-label="按公司筛选">
        <el-option label="全部公司" value="all" />
        <el-option
          v-for="item in companyOptions"
          :key="item.id"
          :label="item.name"
          :value="item.id"
        />
        <el-option v-if="hasUnassignedUser" label="未分配公司" value="none" />
      </el-select>
      <el-select v-model="permFilter" class="filter-select" aria-label="按权限筛选">
        <el-option label="全部权限" value="all" />
        <el-option label="无任何模块" value="no_modules" />
        <el-option label="未配置品类" value="no_categories" />
        <el-option label="已开通店铺" value="store" />
      </el-select>
      <template #stats>
        共 {{ stats.total }} 人 · 待审核 {{ stats.pending }} · 未配品类 {{ stats.noCategory }} · 店铺 {{ stats.store }}
      </template>
    </AdminFilterBar>

    <el-table
      v-loading="loading"
      :data="filteredUsers"
      row-key="id"
      stripe
      @selection-change="onSelectionChange"
    >
      <el-table-column type="selection" width="48" :selectable="canSelect" />
      <el-table-column label="用户" min-width="170">
        <template #default="scope">
          <div class="user-cell">
            <span class="user-avatar" :class="{ 'is-admin': scope.row.role === 'admin' }">
              {{ [...(scope.row.display_name || scope.row.username)][0]?.toUpperCase() }}
            </span>
            <span class="user-cell-copy">
              <strong>{{ scope.row.username }}</strong>
              <span v-if="scope.row.display_name">{{ scope.row.display_name }}</span>
              <span v-if="scope.row.note" class="user-note" :title="scope.row.note">{{ scope.row.note }}</span>
            </span>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="公司" width="150">
        <template #default="scope">
          <span v-if="scope.row.company_name" class="company-cell">{{ scope.row.company_name }}</span>
          <span v-else class="perm-warn">未分配</span>
        </template>
      </el-table-column>
      <el-table-column label="权限" min-width="260">
        <template #default="scope">
          <div v-if="scope.row.role === 'admin'" class="perm-cell">
            <span class="perm-admin">管理员 · 全部权限</span>
          </div>
          <div v-else class="perm-cell">
            <div class="perm-tags">
              <template v-if="moduleTags(scope.row).length">
                <span v-for="label in moduleTags(scope.row).slice(0, 3)" :key="label" class="perm-pill">{{ label }}</span>
                <span v-if="moduleTags(scope.row).length > 3" class="perm-pill perm-pill--more">
                  +{{ moduleTags(scope.row).length - 3 }}
                </span>
              </template>
              <span v-else class="perm-none">无模块权限</span>
              <span v-if="scope.row.modules_configured === false" class="perm-pill perm-pill--dim">按默认</span>
            </div>
            <div class="perm-sub">
              <span :class="{ 'perm-warn': !scope.row.categories_all && !(scope.row.categories ?? []).length }">
                {{ categoryText(scope.row) }}
              </span>
              <span v-if="storeTag(scope.row)" class="perm-sub-sep">· {{ storeTag(scope.row) }}</span>
              <span v-if="adminTag(scope.row)" class="perm-sub-sep perm-sub-admin">· {{ adminTag(scope.row) }}</span>
            </div>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="状态" width="100">
        <template #default="scope"><el-tag :type="statusType(scope.row.status)" size="small">{{ statusText(scope.row.status) }}</el-tag></template>
      </el-table-column>
      <el-table-column label="注册时间" min-width="165">
        <template #default="scope"><span class="user-date">{{ formatLocalDateTime(scope.row.created_at) }}</span></template>
      </el-table-column>
      <el-table-column label="操作" width="230" fixed="right">
        <template #default="scope">
          <div class="row-actions">
            <template v-if="scope.row.role !== 'admin'">
              <el-button size="small" type="primary" plain @click="openPermissions(scope.row)">权限</el-button>
              <el-button v-if="scope.row.status === 'pending'" size="small" type="success" :icon="Select" @click="changeStatus(scope.row, 'approve')">通过</el-button>
              <el-button v-if="scope.row.status !== 'rejected'" size="small" plain type="warning" :icon="CloseBold" @click="changeStatus(scope.row, 'disable')">禁用</el-button>
              <el-button v-else size="small" plain type="success" :icon="Check" @click="changeStatus(scope.row, 'enable')">启用</el-button>
              <el-dropdown trigger="click" @command="(command: string) => handleRowCommand(command, scope.row)">
                <el-button size="small" circle :icon="MoreFilled" aria-label="更多操作" />
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item command="edit" :icon="EditPen">编辑资料</el-dropdown-item>
                    <el-dropdown-item command="company" :icon="OfficeBuilding">换绑公司</el-dropdown-item>
                    <el-dropdown-item command="delete" :icon="Delete" divided>删除用户</el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
            </template>
            <!-- 管理员不可被改资料/删除，但允许改自己（或同行管理员）所属公司 -->
            <el-dropdown v-else trigger="click" @command="(command: string) => handleRowCommand(command, scope.row)">
              <el-button size="small" circle :icon="MoreFilled" aria-label="更多操作" />
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item command="company" :icon="OfficeBuilding">换绑公司</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </div>
        </template>
      </el-table-column>
    </el-table>
    <el-empty v-if="!loading && !users.length" description="暂无用户" />

    <!-- 权限面板：单个 / 批量共用 -->
    <PermissionEditor
      v-model="permissionVisible"
      :allow-groups="isAdminUser"
      :users="permissionUsers"
      :catalog="catalog"
      :categories="categoryOptions"
      @saved="onPermissionsSaved"
    />

    <el-dialog v-model="editDialogVisible" title="编辑用户资料" width="min(520px, calc(100vw - 32px))" :close-on-click-modal="false" destroy-on-close>
      <el-form label-position="top" @submit.prevent="saveUser">
        <el-form-item label="用户名"><el-input v-model="editForm.username" maxlength="80" autocomplete="off" /></el-form-item>
        <el-form-item label="显示名称"><el-input v-model="editForm.display_name" maxlength="120" placeholder="请输入显示名称" /></el-form-item>
        <el-form-item label="管理员备注"><el-input v-model="editForm.note" type="textarea" :rows="3" maxlength="500" show-word-limit placeholder="仅管理员可见" /></el-form-item>
        <el-form-item label="重置密码"><el-input v-model="editForm.password" type="password" show-password maxlength="128" autocomplete="new-password" placeholder="不修改密码请留空" /></el-form-item>
        <el-form-item label="所属公司">
          <el-select v-model="editForm.company_id" placeholder="选择公司" style="width: 100%" clearable>
            <el-option
              v-for="item in companyOptions"
              :key="item.id"
              :label="item.status === 'active' ? item.name : `${item.name}（已停用）`"
              :value="item.id"
            />
          </el-select>
          <p class="perm-hint">公司即数据域：绑定后该用户只能访问这家公司的业务数据。留空表示未分配。</p>
        </el-form-item>
        <p class="perm-hint">功能权限和品类范围在列表的「权限」里设置。</p>
      </el-form>
      <template #footer>
        <el-button @click="editDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" :disabled="editForm.username.trim().length < 3 || (!!editForm.password && editForm.password.length < 8)" @click="saveUser">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="companyDialogVisible" title="换绑公司" width="min(460px, calc(100vw - 32px))" :close-on-click-modal="false" destroy-on-close>
      <p class="bulk-summary">
        把 <strong>{{ companyTarget?.username }}</strong> 绑定到哪家公司？
        换绑后该账号只能看到新公司的品类、区域、成本参数与库存。
      </p>
      <el-form label-position="top">
        <el-form-item label="所属公司">
          <el-select v-model="companyForm.company_id" placeholder="选择公司" style="width: 100%">
            <el-option
              v-for="item in companyOptions"
              :key="item.id"
              :label="item.status === 'active' ? item.name : `${item.name}（已停用）`"
              :value="item.id"
              :disabled="item.status !== 'active'"
            />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="companyDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="companySaving" :disabled="!companyForm.company_id" @click="saveCompany">
          保存绑定
        </el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="approveDialogVisible" title="通过审核" width="min(460px, calc(100vw - 32px))" :close-on-click-modal="false" destroy-on-close>
      <p class="bulk-summary">
        <template v-if="approveIsBulk">将通过 {{ approveTargets.length }} 个用户的审核。</template>
        <template v-else>将通过 <strong>{{ approveTargets[0]?.username }}</strong> 的审核。</template>
        新用户注册时会先落到「默认公司」，这里选定归属后就只属于这家公司。
      </p>
      <el-form label-position="top">
        <el-form-item label="归属公司">
          <el-select v-model="approveCompanyId" placeholder="选择公司" style="width: 100%">
            <el-option
              v-for="item in companyOptions"
              :key="item.id"
              :label="item.status === 'active' ? item.name : `${item.name}（已停用）`"
              :value="item.id"
              :disabled="item.status !== 'active'"
            />
          </el-select>
        </el-form-item>
        <el-form-item v-if="canApplyApprovalGroup && approvePermissionGroups.length" label="权限组（可选）">
          <el-select v-model="approvePermissionGroupId" clearable placeholder="不套用，使用默认权限" style="width: 100%">
            <el-option v-for="group in approvePermissionGroups" :key="group.id" :label="group.name" :value="group.id" />
          </el-select>
          <p v-if="selectedApprovalGroup" class="approve-group-summary">
            {{ selectedApprovalGroup.description || approvalGroupSummary(selectedApprovalGroup) }}
          </p>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="approveDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="approveSaving" :disabled="!approveCompanyId" @click="confirmApprove">
          通过并归入该公司
        </el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="bulkDialogVisible" title="批量编辑用户" width="min(520px, calc(100vw - 32px))" :close-on-click-modal="false" destroy-on-close>
      <p class="bulk-summary">将编辑 {{ selectedIds.length }} 个普通用户。勾选要批量修改的字段，未勾选的字段保持不变。</p>
      <el-form label-position="top">
        <el-form-item>
          <el-checkbox v-model="bulkForm.setDisplayName">批量设置显示名称</el-checkbox>
          <el-input v-model="bulkForm.display_name" :disabled="!bulkForm.setDisplayName" maxlength="120" placeholder="留空可清除所选用户的显示名称" />
        </el-form-item>
        <el-form-item>
          <el-checkbox v-model="bulkForm.setNote">批量设置备注</el-checkbox>
          <el-input v-model="bulkForm.note" type="textarea" :rows="3" :disabled="!bulkForm.setNote" maxlength="500" show-word-limit placeholder="留空可清除所选用户的备注" />
        </el-form-item>
        <el-form-item>
          <el-checkbox v-model="bulkForm.setCompany">批量设置所属公司</el-checkbox>
          <el-select v-model="bulkForm.company_id" :disabled="!bulkForm.setCompany" placeholder="选择公司" style="width: 100%">
            <el-option v-for="item in companyOptions" :key="item.id" :label="item.name" :value="item.id" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="bulkDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="bulkSaving" :disabled="!canBulkEdit" @click="saveBulkEdit">应用到所选用户</el-button>
      </template>
    </el-dialog>
  </section>
</template>

<style scoped>
.approve-group-summary { margin: 6px 0 0; color: var(--text-muted); font-size: 12px; line-height: 1.5; }
.company-cell {
  color: var(--text-regular);
  font-size: 13px;
}

.user-toolbar,
.row-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.user-toolbar {
  flex-wrap: wrap;
  justify-content: flex-end;
}

.filter-search {
  width: 260px;
}

.filter-select {
  width: 150px;
}

.user-cell {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.user-avatar {
  width: 32px;
  height: 32px;
  display: grid;
  place-items: center;
  flex: 0 0 32px;
  color: var(--primary);
  background: #eff4ff;
  border-radius: 50%;
  font-size: 13px;
  font-weight: 600;
}

.user-avatar.is-admin {
  color: #b54708;
  background: #fff6e8;
}

.user-cell-copy {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.user-cell strong {
  font-size: 13px;
  color: var(--text-strong);
  font-weight: 600;
}

.user-cell span {
  font-size: 12px;
  color: var(--text-muted);
}

.user-note {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 220px;
}

.perm-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.perm-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.perm-pill {
  padding: 1px 8px;
  font-size: 12px;
  color: var(--text-regular);
  background: #f2f4f7;
  border-radius: 999px;
  white-space: nowrap;
}

.perm-pill--more {
  color: var(--text-muted);
}

.perm-pill--dim {
  color: var(--text-placeholder);
  background: transparent;
  border: 1px dashed var(--border);
}

.perm-none {
  font-size: 12px;
  color: #b54708;
}

.perm-admin {
  font-size: 12px;
  color: var(--text-muted);
}

.perm-sub {
  font-size: 12px;
  color: var(--text-muted);
}

.perm-warn {
  color: #b54708;
}

.perm-sub-sep {
  color: var(--text-placeholder);
}

/* 后台权限在列表里要能一眼看到，用主色区分于品类/店铺 */
.perm-sub-admin {
  color: var(--primary);
}

.user-date {
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.admin-row-hint {
  color: var(--text-muted);
  font-size: 12px;
}

.bulk-summary {
  margin: 0 0 14px;
  color: var(--text-muted);
  font-size: 13px;
}

.perm-hint {
  margin: 4px 0 0;
  color: var(--muted, #9ca3af);
  font-size: 12px;
}

@media (max-width: 760px) {
  .user-toolbar {
    justify-content: flex-start;
  }

  .filter-search,
  .filter-select {
    width: 100%;
  }
}
</style>
