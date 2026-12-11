<script setup lang="ts">
/**
 * 权限面板（右侧抽屉）。
 *
 * 交互设计取自主流后台的三种做法，按这个项目的体量做了裁剪：
 * 1. 预设模板（Grafana 的 Viewer/Editor/Admin、Casdoor 的 role）—— 常见配置一键套用；
 * 2. 权限矩阵（Casdoor / RuoYi 的菜单树）—— 一级模块成行，店铺管理就地展开二级；
 * 3. 生效预览（Keycloak 的 effective roles）—— 保存前就能看到「这个用户登录后看到什么」。
 *
 * 语义（和 BACKEND permissions.py 对齐）：
 * - 模块勾选为空 = 显式关掉全部，不会退回默认；
 * - 只给店铺一级、不动二级 = 沿用老行为（四个二级全开）；
 * - 品类「全部」写通配符，包含以后新建的品类；空 = 没有任何品类。
 */
import { computed, ref, watch } from 'vue'
import { Close } from '@element-plus/icons-vue'
import { bulkUpdateAdminUsers, createPermissionGroup, getPermissionGroups, updateAdminUser, updatePermissionGroup } from '../api'
import type { PermissionGroup } from '../api'
import { confirmAction, notifyError, notifySuccess, notifyWarning } from '../feedback'
import type { PermissionCatalog, PermissionModule, PermissionTemplate, User } from '../types'

const props = defineProps<{
  modelValue: boolean
  /** 单选编辑时长度 1；批量时多个（保存会覆盖这些用户的权限） */
  users: User[]
  catalog: PermissionCatalog | null
  categories: Array<{ code: string; name: string }>
  mode?: 'user' | 'group'
  allowGroups?: boolean
  group?: PermissionGroup | null
}>()

const emit = defineEmits<{ 'update:modelValue': [value: boolean]; saved: [] }>()

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value),
})

const saving = ref(false)
const groupName = ref('')
const groupDescription = ref('')
const editingGroupId = ref<number | null>(null)
const isGroupMode = computed(() => props.mode === 'group')
const savedGroups = ref<PermissionGroup[]>([])
const selectedSavedGroupId = ref<number | null>(null)
const groupAppliedToDraft = ref(false)
const modules = ref<string[]>([])
const storeModules = ref<string[]>([])
/** 后台管理权限：空 = 一个后台页面都进不去（与业务模块的默认值语义不同） */
const adminModules = ref<string[]>([])
const categoryScope = ref<'all' | 'list'>('list')
const selectedCategories = ref<string[]>([])
const bulkConfirmed = ref(false)
const baselined = ref(false)
/** 批量模式下手动动过没有：允许「全部关掉」这种有效操作，但不能打开就保存 */
const interacted = ref(false)

const isBulk = computed(() => props.users.length > 1)
const single = computed(() => (props.users.length === 1 ? props.users[0] : null))
const moduleCatalog = computed(() => props.catalog?.modules ?? [])
const storeCatalog = computed(() => props.catalog?.store_modules ?? [])
const adminCatalog = computed(() => props.catalog?.admin_modules ?? [])
const adminOnlyKeys = computed(() => new Set(props.catalog?.admin_only ?? ['users', 'system']))
/** 后台模块按 group（概览/业务配置/店铺/系统）分组展示；细分项收进父模块弹窗，不占行 */
const adminGroups = computed<Array<{ name: string; items: PermissionModule[] }>>(() => {
  const groups: Array<{ name: string; items: PermissionModule[] }> = []
  for (const item of adminCatalog.value) {
    if (item.parent) continue
    const name = item.group || '其他'
    let bucket = groups.find((group) => group.name === name)
    if (!bucket) {
      bucket = { name, items: [] }
      groups.push(bucket)
    }
    bucket.items.push(item)
  }
  return groups
})
const templates = computed(() => props.catalog?.templates ?? [])
const allCategoriesMarker = computed(() => props.catalog?.all_categories ?? '*')
const storeEnabled = computed(() => modules.value.includes('store'))

// ==================== 细分权限 ====================
// 后端在目录里用 `parent` 标注细分项。这里统一收进父模块的弹窗，
// 不让它们和一级模块平级占行——一级模块列表只显示顶层项。

type SubSource = 'modules' | 'store_modules' | 'admin_modules'
type SubItem = PermissionModule & { source: SubSource }

/** 所有细分项，带来源（决定写回哪个数组） */
const subItems = computed<SubItem[]>(() =>
  [
    ...moduleCatalog.value.map((m) => ({ ...m, source: 'modules' as SubSource })),
    ...storeCatalog.value.map((m) => ({ ...m, source: 'store_modules' as SubSource })),
    ...adminCatalog.value.map((m) => ({ ...m, source: 'admin_modules' as SubSource })),
  ].filter((m) => m.parent),
)

/** 一级业务模块（去掉细分项） */
const topModules = computed(() => moduleCatalog.value.filter((m) => !m.parent))

/** 某个一级模块下的细分项。必须按来源区分：业务/店铺/后台三份目录里
 *  可能都有 parent === 'inventory' 的子项，混在一起会算错分母。 */
function subsOf(parentKey: string, scope: SubSource): SubItem[] {
  return subItems.value.filter((m) => m.parent === parentKey && m.source === scope)
}

/** 业务侧一级模块的细分项：一级业务模块在 modules，店铺二级挂在 store_modules */
function businessSubs(parentKey: string): SubItem[] {
  return subItems.value.filter(
    (m) => m.parent === parentKey && (m.source === 'modules' || m.source === 'store_modules'),
  )
}

/** 后台侧一级模块的细分项 */
function adminSubs(parentKey: string): SubItem[] {
  return subsOf(parentKey, 'admin_modules')
}

function listOf(source: SubSource) {
  if (source === 'store_modules') return storeModules
  if (source === 'admin_modules') return adminModules
  return modules
}

function isSubGranted(item: SubItem): boolean {
  return listOf(item.source).value.includes(item.key)
}

/** 细分弹窗：点父模块那行的「细分」按钮打开 */
const subDialog = ref<{ open: boolean; parentKey: string; title: string; scope: SubSource }>({
  open: false,
  parentKey: '',
  title: '',
  scope: 'modules',
})
const subDialogItems = computed(() => subsOf(subDialog.value.parentKey, subDialog.value.scope))
const subDialogGranted = computed(() => subDialogItems.value.filter(isSubGranted).length)

function openSubDialog(parentKey: string, label: string, scope: SubSource) {
  subDialog.value = { open: true, parentKey, title: label, scope }
}

/** 业务侧父模块打开弹窗：来源取第一个子项（同一父模块的子项来源一致） */
function openBusinessSubDialog(parentKey: string, label: string) {
  const subs = businessSubs(parentKey)
  openSubDialog(parentKey, label, subs[0]?.source ?? 'modules')
}

function toggleSub(item: SubItem, value: boolean) {
  interacted.value = true
  const next = new Set(listOf(item.source).value)
  if (value) next.add(item.key)
  else next.delete(item.key)
  if (item.source === 'store_modules') {
    storeModules.value = orderedKeys(storeCatalog.value.map((m) => m.key), [...next])
  } else if (item.source === 'admin_modules') {
    adminModules.value = orderedKeys(adminCatalog.value.map((m) => m.key), [...next])
  } else {
    modules.value = orderedKeys(moduleCatalog.value.map((m) => m.key), [...next])
  }
  // 给细分项开权限时父模块必须一起打开，否则这项权限没有入口
  if (value && item.parent && !listOf(item.source).value.includes(item.parent)) {
    if (item.source === 'admin_modules') toggleAdminModule(item.parent)
    else toggleModule(item.parent, true)
  }
}
const showUnconfiguredHint = computed(() => !isBulk.value && !!single.value && single.value.modules_configured === false)

const subtitle = computed(() => {
  if (isBulk.value) return `选中 ${props.users.length} 个用户，保存后他们的权限完全一致`
  const user = single.value
  if (!user) return ''
  const name = user.display_name ? `${user.display_name}（${user.username}）` : user.username
  return name
})

function orderedKeys(all: string[], chosen: string[]) {
  const set = new Set(chosen)
  return all.filter((key) => set.has(key))
}

function sameSet(a: string[], b: string[]) {
  if (a.length !== b.length) return false
  const left = [...a].sort()
  const right = [...b].sort()
  return left.every((value, index) => value === right[index])
}

/** 打开时从用户数据回填。未配置过的用户按「生效值」预填，保存后才会固定下来。 */
function reset() {
  bulkConfirmed.value = false
  interacted.value = false
  selectedSavedGroupId.value = null
  groupAppliedToDraft.value = false
  if (isGroupMode.value) {
    const group = props.group
    editingGroupId.value = group?.id ?? null
    groupName.value = group?.name ?? ''
    groupDescription.value = group?.description ?? ''
    modules.value = [...(group?.permissions.modules ?? [])]
    storeModules.value = [...(group?.permissions.store_modules ?? [])]
    adminModules.value = [...(group?.permissions.admin_modules ?? [])]
    categoryScope.value = group?.permissions.categories.includes(allCategoriesMarker.value) ? 'all' : 'list'
    selectedCategories.value = [...(group?.permissions.categories ?? []).filter((code) => code !== allCategoriesMarker.value)]
    baselined.value = true
    return
  }
  if (!props.users.length || !props.catalog) {
    modules.value = []
    storeModules.value = []
    adminModules.value = []
    categoryScope.value = 'list'
    selectedCategories.value = []
    baselined.value = !props.catalog
    return
  }
  if (isBulk.value) {
    // 批量从空白开始：必须明确选择要给的权限，避免「什么都不选就覆盖成空权限」
    modules.value = []
    storeModules.value = []
    adminModules.value = []
    categoryScope.value = 'list'
    selectedCategories.value = []
    baselined.value = true
    return
  }
  const user = single.value!
  const ordered = orderedKeys(moduleCatalog.value.map((m) => m.key), user.modules ?? [])
  // 从未配置过 → 用生效值回填，管理员看到的就是用户真实能进的东西
  modules.value = user.modules_configured === false ? [...(user.effective_modules ?? ordered)] : ordered
  storeModules.value = orderedKeys(
    storeCatalog.value.map((m) => m.key),
    user.store_modules_configured === false ? (user.effective_store_modules ?? []) : (user.store_modules ?? []),
  )
  // 后台权限没有「未配置走默认」这回事：`*` 展开成全部可下放模块，其余按原值回填
  adminModules.value = orderedKeys(
    adminCatalog.value.map((m) => m.key),
    user.admin_modules_all
      ? adminCatalog.value.filter((m) => !adminOnlyKeys.value.has(m.key)).map((m) => m.key)
      : (user.admin_modules ?? []),
  )
  categoryScope.value = user.categories_all ? 'all' : 'list'
  selectedCategories.value = [...(user.categories ?? [])]
  baselined.value = true
}

watch(
  () => props.modelValue,
  (open) => {
    if (!open) return
    reset()
    if (props.allowGroups && !isGroupMode.value) void loadSavedGroups()
  },
)

async function loadSavedGroups() {
  try {
    savedGroups.value = await getPermissionGroups()
  } catch (error) {
    notifyError(error)
  }
}

async function applySavedGroup(groupId: number | null) {
  const group = savedGroups.value.find((item) => item.id === groupId)
  if (!group) return
  if (dirty.value && !await confirmAction(`载入「${group.name}」会替换当前未保存的权限草稿，继续吗？`, '载入权限组')) return
  const snapshot = group.permissions
  modules.value = orderedKeys(
    moduleCatalog.value.map((item) => item.key),
    snapshot.store_modules.length && !snapshot.modules.includes('store') ? [...snapshot.modules, 'store'] : snapshot.modules,
  )
  storeModules.value = orderedKeys(storeCatalog.value.map((item) => item.key), snapshot.store_modules)
  adminModules.value = orderedKeys(adminCatalog.value.map((item) => item.key), snapshot.admin_modules)
  categoryScope.value = snapshot.categories.includes(allCategoriesMarker.value) ? 'all' : 'list'
  const selectedCodes = snapshot.categories.filter((code) => code !== allCategoriesMarker.value)
  const knownCodes = new Set(props.categories.map((category) => category.code))
  const invalidCodes = selectedCodes.filter((code) => !knownCodes.has(code))
  selectedCategories.value = selectedCodes.filter((code) => knownCodes.has(code))
  interacted.value = true
  groupAppliedToDraft.value = true
  if (invalidCodes.length) notifyWarning(`权限组包含当前不可用的品类，已跳过 ${invalidCodes.length} 项`)
  notifySuccess(`已载入权限组「${group.name}」，保存前仍可继续调整`)
}

const baseline = computed(() => {
  if (isGroupMode.value) {
    const group = props.group
    const groupCategories = group?.permissions.categories ?? []
    return {
      modules: [...(group?.permissions.modules ?? [])],
      storeModules: [...(group?.permissions.store_modules ?? [])],
      adminModules: [...(group?.permissions.admin_modules ?? [])],
      scope: groupCategories.includes(allCategoriesMarker.value) ? 'all' as const : 'list' as const,
      categories: groupCategories.filter((code) => code !== allCategoriesMarker.value),
      storeEnabled: (group?.permissions.modules ?? []).includes('store'),
      name: group?.name ?? '',
      description: group?.description ?? '',
    }
  }
  const user = single.value
  if (!user) return { modules: [] as string[], storeModules: [] as string[], adminModules: [] as string[], scope: 'list' as 'all' | 'list', categories: [] as string[], storeEnabled: false, name: '', description: '' }
  const startModules = user.modules_configured === false ? (user.effective_modules ?? []) : (user.modules ?? [])
  const startSubs = user.store_modules_configured === false ? (user.effective_store_modules ?? []) : (user.store_modules ?? [])
  const startAdmin = user.admin_modules_all
    ? adminCatalog.value.filter((m) => !adminOnlyKeys.value.has(m.key)).map((m) => m.key)
    : (user.admin_modules ?? [])
  return {
    modules: orderedKeys(moduleCatalog.value.map((m) => m.key), startModules),
    storeModules: orderedKeys(storeCatalog.value.map((m) => m.key), startSubs),
    adminModules: orderedKeys(adminCatalog.value.map((m) => m.key), startAdmin),
    scope: user.categories_all ? ('all' as const) : ('list' as const),
    categories: [...(user.categories ?? [])],
    storeEnabled: startModules.includes('store'),
  }
})

const modulesChanged = computed(() => !sameSet(modules.value, baseline.value.modules))
const storeModulesChanged = computed(() => !sameSet(storeModules.value, baseline.value.storeModules))
const adminModulesChanged = computed(() => !sameSet(adminModules.value, baseline.value.adminModules))
const categoriesChanged = computed(() => categoryScope.value !== baseline.value.scope || !sameSet(selectedCategories.value, baseline.value.categories))

const addedCount = computed(() => {
  const before = new Set(baseline.value.modules)
  return modules.value.filter((key) => !before.has(key)).length
})
const removedCount = computed(() => {
  const now = new Set(modules.value)
  return baseline.value.modules.filter((key) => !now.has(key)).length
})

const dirty = computed(() => {
  if (!baselined.value) return false
  if (isGroupMode.value) {
    return modulesChanged.value || storeModulesChanged.value || adminModulesChanged.value || categoriesChanged.value
      || groupName.value.trim() !== baseline.value.name || groupDescription.value.trim() !== baseline.value.description
  }
  if (isBulk.value) return interacted.value
  return modulesChanged.value || storeModulesChanged.value || adminModulesChanged.value || categoriesChanged.value || groupAppliedToDraft.value
})

const canSave = computed(() => {
  if (!props.catalog || saving.value) return false
  if (isGroupMode.value) return dirty.value && !!groupName.value.trim()
  if (isBulk.value) return interacted.value && bulkConfirmed.value
  return dirty.value
})

const activeTemplate = computed(() => {
  if (!props.catalog) return null
  for (const template of templates.value) {
    const wantSubs = template.modules.includes('store') ? template.store_modules : []
    const nowSubs = storeEnabled.value ? storeModules.value : []
    if (sameSet(template.modules, modules.value) && sameSet(wantSubs, nowSubs)) return template.key
  }
  return null
})

function applyTemplate(template: PermissionTemplate) {
  interacted.value = true
  modules.value = orderedKeys(moduleCatalog.value.map((m) => m.key), template.modules)
  storeModules.value = orderedKeys(storeCatalog.value.map((m) => m.key), template.store_modules)
}

function toggleModule(key: string, value: boolean) {
  interacted.value = true
  const next = new Set(modules.value)
  if (value) {
    next.add(key)
    // 打开店铺管理时给二级一个合理默认，避免「开了但里面一页都没有」
    if (key === 'store' && !storeModules.value.length) {
      storeModules.value = storeCatalog.value.map((m) => m.key)
    }
  } else {
    next.delete(key)
    // 细分项**保留**：父模块关掉后它们本来就不生效（入口和接口都被父模块挡住），
    // 误点一下开关不该把细分配置一起丢掉，重新打开父模块就恢复原样。
  }
  modules.value = orderedKeys(moduleCatalog.value.map((m) => m.key), [...next])
}

/** 后台管理权限：`users` / `system` 不可下放（否则等于能给自己提权） */
function toggleAdminModule(key: string) {
  interacted.value = true
  if (adminOnlyKeys.value.has(key)) return
  const next = new Set(adminModules.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  adminModules.value = orderedKeys(adminCatalog.value.map((m) => m.key), [...next])
}

function selectAll() {
  interacted.value = true
  modules.value = moduleCatalog.value.map((m) => m.key)
  storeModules.value = storeCatalog.value.map((m) => m.key)
  adminModules.value = adminCatalog.value.filter((m) => !adminOnlyKeys.value.has(m.key)).map((m) => m.key)
}

function clearAll() {
  interacted.value = true
  modules.value = []
  storeModules.value = []
  adminModules.value = []
}

function toggleCategory(code: string) {
  interacted.value = true
  const next = new Set(selectedCategories.value)
  if (next.has(code)) next.delete(code)
  else next.add(code)
  selectedCategories.value = props.categories.map((c) => c.code).filter((value) => next.has(value))
}

const previewModules = computed(() =>
  moduleCatalog.value.filter(
    (m) => !m.parent && modules.value.includes(m.key) && (m.key !== 'store' || storeModules.value.length),
  ),
)
const previewEmptyStore = computed(() => storeEnabled.value && storeModules.value.length === 0)
const previewCategoryText = computed(() => {
  if (categoryScope.value === 'all') return '全部品类（含以后新增）'
  if (!selectedCategories.value.length) return '未配置 → 品类相关页面都是空的'
  const names = props.categories.filter((c) => selectedCategories.value.includes(c.code)).map((c) => c.name || c.code)
  return names.length ? names.join('、') : selectedCategories.value.join('、')
})
const previewAdminText = computed(() => {
  const tops = adminCatalog.value.filter((m) => !m.parent)
  if (isBulk.value) {
    const count = tops.filter((m) => adminModules.value.includes(m.key)).length
    return count ? `共 ${count} 个后台页面` : '无后台权限'
  }
  const labels = tops.filter((m) => adminModules.value.includes(m.key)).map((m) => m.label)
  return labels.length ? labels.join('、') : '无后台权限'
})
const diffText = computed(() => {
  if (isBulk.value) return interacted.value ? `将覆盖 ${props.users.length} 个用户` : '还没有选择要授予的权限'
  if (!dirty.value) return '没有改动'
  const parts: string[] = []
  if (addedCount.value) parts.push(`+${addedCount.value}`)
  if (removedCount.value) parts.push(`−${removedCount.value}`)
  if (categoriesChanged.value) parts.push('品类有改动')
  if (adminModulesChanged.value) parts.push('后台权限有改动')
  return parts.length ? `未保存：${parts.join(' ')}` : '未保存'
})

async function save() {
  if (!props.catalog || !canSave.value) return
  if (isGroupMode.value) {
    if (!groupName.value.trim()) {
      notifyError(new Error('权限组名称不能为空'))
      return
    }
    saving.value = true
    try {
      const payload = {
        name: groupName.value.trim(),
        description: groupDescription.value.trim(),
        permissions: {
          modules: modules.value,
          store_modules: storeModules.value,
          categories: categoryScope.value === 'all' ? [allCategoriesMarker.value] : selectedCategories.value,
          admin_modules: adminModules.value,
        },
      }
      if (editingGroupId.value) await updatePermissionGroup(editingGroupId.value, payload)
      else await createPermissionGroup(payload)
      notifySuccess(editingGroupId.value ? '权限组已更新' : '权限组已创建')
      emit('saved')
      visible.value = false
    } catch (error) {
      notifyError(error)
    } finally {
      saving.value = false
    }
    return
  }
  // 全关是合法的，但要说清楚后果：这个用户登录后一个功能都进不去
  if (!modules.value.length) {
    const ok = await confirmAction(
      isBulk.value
        ? `这 ${props.users.length} 个用户将没有任何模块权限，登录后进不去任何功能页。确认保存？`
        : '该用户将没有任何模块权限，登录后进不去任何功能页。确认保存？',
      '确认清空模块权限',
    )
    if (!ok) return
  }
  saving.value = true
  try {
    if (isBulk.value) {
      const result = await bulkUpdateAdminUsers({
        user_ids: props.users.map((user) => user.id),
        modules: modules.value,
        store_modules: storeEnabled.value ? storeModules.value : [],
        categories: categoryScope.value === 'all' ? [allCategoriesMarker.value] : selectedCategories.value,
        admin_modules: adminModules.value,
      })
      const revoked = result.store_sessions_revoked || 0
      notifySuccess(`已更新 ${result.updated} 个用户的权限${revoked ? `，强制退出 ${revoked} 个店铺会话` : ''}`)
    } else {
      const user = single.value!
      const payload: Parameters<typeof updateAdminUser>[1] = {}
      if (groupAppliedToDraft.value) {
        payload.modules = modules.value
        payload.store_modules = storeEnabled.value ? storeModules.value : []
        payload.categories = categoryScope.value === 'all' ? [allCategoriesMarker.value] : selectedCategories.value
        payload.admin_modules = adminModules.value
      } else {
        if (modulesChanged.value) payload.modules = modules.value
        // 店铺关掉时不动二级：将来重新开通能恢复原来的勾选
        if (storeEnabled.value && storeModulesChanged.value) payload.store_modules = storeModules.value
        if (categoriesChanged.value) {
          payload.categories = categoryScope.value === 'all' ? [allCategoriesMarker.value] : selectedCategories.value
        }
        if (adminModulesChanged.value) payload.admin_modules = adminModules.value
      }
      await updateAdminUser(user.id, payload)
      notifySuccess('权限已更新')
    }
    emit('saved')
    visible.value = false
  } catch (error) {
    notifyError(error)
  } finally {
    saving.value = false
  }
}

async function requestClose(done: () => void) {
  if (!dirty.value) return done()
  if (await confirmAction('权限有未保存的改动，确定关闭吗？', '放弃修改')) done()
}

function close() {
  void requestClose(() => { visible.value = false })
}

function resetAll() {
  reset()
}
</script>

<template>
  <el-drawer
    v-model="visible"
    class="perm-drawer"
    size="560px"
    :with-header="false"
    :close-on-click-modal="false"
    :before-close="requestClose"
    destroy-on-close
  >
    <div class="perm-sheet">
      <header class="perm-head">
        <div>
          <h3>{{ isGroupMode ? (editingGroupId ? '编辑权限组' : '新建权限组') : isBulk ? '批量设置权限' : '权限设置' }}</h3>
          <p>{{ isGroupMode ? '设置可复用的权限快照；套用后仍可按用户微调' : subtitle }}</p>
        </div>
        <el-button text :icon="Close" aria-label="关闭" @click="close" />
      </header>

      <div class="perm-body">
        <el-alert v-if="!catalog" class="perm-alert" type="error" :closable="false" show-icon title="权限清单没有加载成功，请关闭后重试" />

        <el-alert
          v-if="isGroupMode"
          class="perm-alert"
          type="info"
          :closable="false"
          show-icon
          title="仅保存可下放的后台权限"
          description="用户管理、公司管理和系统设置属于管理员专属能力，不会进入权限组。"
        />
        <el-alert
          v-else-if="isBulk"
          class="perm-alert"
          type="warning"
          :closable="false"
          show-icon
          title="批量设置会覆盖所选用户原有的权限"
          description="保存后这些用户的模块、店铺二级和品类范围完全相同。想保留个人差异，请逐个点「权限」编辑。"
        />
        <el-alert
          v-else-if="showUnconfiguredHint"
          class="perm-alert"
          type="info"
          :closable="false"
          show-icon
          title="该用户还没单独配置过权限"
          description="下面按当前默认策略预填（除店铺外全开）。保存后会固定为勾选结果。"
        />

        <section v-if="!isGroupMode && savedGroups.length" class="perm-block">
          <div class="perm-block-head">
            <div>
              <h4>套用权限组</h4>
              <p>载入为当前草稿；保存用户前还可以继续微调</p>
            </div>
          </div>
          <div class="permission-group-apply">
            <el-select v-model="selectedSavedGroupId" placeholder="选择权限组" clearable>
              <el-option v-for="group in savedGroups" :key="group.id" :label="group.name" :value="group.id" />
            </el-select>
            <el-button type="primary" plain :disabled="!selectedSavedGroupId" @click="applySavedGroup(selectedSavedGroupId)">载入到草稿</el-button>
          </div>
          <p v-if="savedGroups.find((group) => group.id === selectedSavedGroupId)?.description" class="perm-hint">
            {{ savedGroups.find((group) => group.id === selectedSavedGroupId)?.description }}
          </p>
        </section>

        <section v-if="isGroupMode" class="perm-block group-meta">
          <el-form label-position="top">
            <el-form-item label="权限组名称">
              <el-input v-model="groupName" maxlength="80" show-word-limit placeholder="例如：活动运营-法国店" @input="interacted = true" />
            </el-form-item>
            <el-form-item label="说明（可选）">
              <el-input v-model="groupDescription" maxlength="240" show-word-limit placeholder="简单说明这套权限适用的岗位或场景" @input="interacted = true" />
            </el-form-item>
          </el-form>
        </section>

        <section v-if="!isGroupMode" class="perm-block">
          <div class="perm-block-head">
            <div>
              <h4>预设模板</h4>
              <p>点一下套用整组权限，之后还能继续微调</p>
            </div>
          </div>
          <div class="template-grid">
            <button
              v-for="template in templates"
              :key="template.key"
              type="button"
              class="template-card"
              :class="{ active: activeTemplate === template.key }"
              @click="applyTemplate(template)"
            >
              <strong>{{ template.label }}</strong>
              <span>{{ template.desc }}</span>
            </button>
          </div>
        </section>

        <section class="perm-block">
          <div class="perm-block-head">
            <div>
              <h4>功能模块</h4>
              <p>{{ isGroupMode ? '选择此权限组要包含的用户端功能' : '关掉的模块看不到入口，直接输地址也会被拦住' }}</p>
            </div>
            <div class="perm-quick">
              <button type="button" @click="selectAll">全开</button>
              <i>·</i>
              <button type="button" @click="clearAll">全关</button>
            </div>
          </div>

          <ul class="module-list">
            <li v-for="item in topModules" :key="item.key" class="module-row" :class="{ on: modules.includes(item.key) }">
              <div class="module-main">
                <el-switch
                  :model-value="modules.includes(item.key)"
                  size="small"
                  @update:model-value="(value: boolean | string | number) => toggleModule(item.key, Boolean(value))"
                />
                <div class="module-text">
                  <strong>{{ item.label }}</strong>
                  <span>{{ item.desc }}</span>
                </div>
                <!-- 细分权限收进弹窗：一级模块列表保持一屏可读 -->
                <button
                  v-if="businessSubs(item.key).length"
                  type="button"
                  class="sub-entry"
                  :title="`配置「${item.label}」下的细分权限`"
                  @click="openBusinessSubDialog(item.key, item.label)"
                >
                  细分 {{ businessSubs(item.key).filter(isSubGranted).length }}/{{ businessSubs(item.key).length }}
                </button>
                <span class="module-state">{{ modules.includes(item.key) ? '已授权' : '未授权' }}</span>
              </div>
            </li>
          </ul>
        </section>

        <section class="perm-block">
          <div class="perm-block-head">
            <div>
              <h4>品类范围</h4>
              <p>{{ isGroupMode ? '指定此权限组包含的品类范围' : '决定订单 / 库存 / 报名活动里能看到哪些品类' }}</p>
            </div>
          </div>

          <el-radio-group v-model="categoryScope" class="scope-group" @change="interacted = true">
            <el-radio-button value="all">全部品类</el-radio-button>
            <el-radio-button value="list">指定品类</el-radio-button>
          </el-radio-group>

          <p v-if="categoryScope === 'all'" class="perm-hint">包含以后新建的品类，不用回来补勾。</p>
          <template v-else>
            <div v-if="categories.length" class="category-chips">
              <button
                v-for="category in categories"
                :key="category.code"
                type="button"
                class="perm-chip"
                :class="{ on: selectedCategories.includes(category.code) }"
                @click="toggleCategory(category.code)"
              >
                {{ category.name || category.code }}
              </button>
            </div>
            <el-alert v-else class="perm-alert" type="info" :closable="false" show-icon title="还没有品类，先去「品类管理」新建" />
            <p v-if="!selectedCategories.length" class="perm-hint perm-hint--warn">
              一个品类都没选：订单计算、库存、报名活动、头程名单都会是空的。
            </p>
          </template>
        </section>

        <section class="perm-block">
          <div class="perm-block-head">
            <div>
              <h4>后台管理权限</h4>
              <p>{{ isGroupMode ? '权限组中可保存可下放的后台页面权限' : '勾选后这个用户能进 <code>/admin</code> 的对应页面；不勾就是普通工作台用户' }}</p>
            </div>
          </div>

          <div class="admin-chip-groups">
            <div v-for="group in adminGroups" :key="group.name" class="admin-chip-group">
              <span class="admin-chip-group__label">{{ group.name }}</span>
              <div class="module-chips">
                <template v-for="item in group.items" :key="item.key">
                  <button
                    type="button"
                    class="perm-chip"
                    :class="{ on: adminModules.includes(item.key), locked: adminOnlyKeys.has(item.key) }"
                    :title="adminOnlyKeys.has(item.key) ? `${item.desc}（仅管理员，不可下放）` : item.desc"
                    :disabled="adminOnlyKeys.has(item.key)"
                    @click="toggleAdminModule(item.key)"
                  >
                    {{ item.label }}
                    <span v-if="adminOnlyKeys.has(item.key)" class="perm-chip__lock">仅管理员</span>
                  </button>
                  <button
                    v-if="adminSubs(item.key).length"
                    type="button"
                    class="perm-chip perm-chip--sub"
                    :class="{ on: adminSubs(item.key).filter(isSubGranted).length }"
                    :title="`配置「${item.label}」下的细分权限`"
                    @click="openSubDialog(item.key, item.label, 'admin_modules')"
                  >
                    细分 {{ adminSubs(item.key).filter(isSubGranted).length }}/{{ adminSubs(item.key).length }}
                  </button>
                </template>
              </div>
            </div>
          </div>
          <p class="perm-hint">
            {{ isGroupMode ? '用户管理、系统设置等管理员专属页面不会写入权限组。' : '用户管理、系统设置含改权限与清空数据，只留给管理员；其余页面都可以按需下放。' }}
          </p>
          <el-alert
            v-if="!adminModules.length"
            class="perm-alert"
            type="info"
            :closable="false"
            show-icon
            title="没有后台权限：该用户只能用自己的工作台"
          />
        </section>

        <section class="preview-card">
          <h4>生效预览</h4>
          <template v-if="previewModules.length">
            <div class="preview-line">
              <span class="preview-label">可见模块</span>
              <div class="preview-tags">
                <el-tag v-for="item in previewModules" :key="item.key" size="small" effect="plain">{{ item.label }}</el-tag>
              </div>
            </div>
            <div v-if="storeEnabled && storeModules.length" class="preview-line">
              <span class="preview-label">店铺二级</span>
              <div class="preview-tags">
                <el-tag v-for="sub in storeCatalog.filter((s) => storeModules.includes(s.key))" :key="sub.key" size="small" effect="plain" type="info">
                  {{ sub.label }}
                </el-tag>
              </div>
            </div>
            <div class="preview-line">
              <span class="preview-label">后台权限</span>
              <span class="preview-value">{{ previewAdminText }}</span>
            </div>
            <div class="preview-line">
              <span class="preview-label">品类范围</span>
              <span class="preview-value">{{ previewCategoryText }}</span>
            </div>
            <p v-if="previewEmptyStore" class="perm-hint perm-hint--warn">
              店铺管理开着但二级一个都没勾：入口不会出现，等于没开。
            </p>
          </template>
          <p v-else class="preview-empty">该用户登录后看不到任何功能页，只会在「无权限」页面上停住。</p>
        </section>

        <el-checkbox v-if="isBulk" v-model="bulkConfirmed" class="bulk-confirm">
          我确认用这套权限覆盖所选的 {{ users.length }} 个用户
        </el-checkbox>
      </div>

      <footer class="perm-foot">
        <span class="perm-diff" :class="{ active: dirty }">{{ diffText }}</span>
        <div class="perm-actions">
          <el-button :disabled="!dirty || saving" @click="resetAll">重置</el-button>
          <el-button type="primary" :loading="saving" :disabled="!canSave" @click="save">{{ isGroupMode ? (editingGroupId ? '保存权限组' : '创建权限组') : '保存' }}</el-button>
        </div>
      </footer>
    </div>
  </el-drawer>

  <!-- 细分权限弹窗：由父模块那行的「细分」按钮打开 -->
  <el-dialog
    v-model="subDialog.open"
    :title="`${subDialog.title} · 细分权限`"
    width="min(560px, calc(100vw - 32px))"
    append-to-body
    destroy-on-close
    class="perm-sub-dialog"
  >
    <p class="perm-sub-intro">
      「{{ subDialog.title }}」内部的细分权限。关掉后对应标签页与数据都看不到，直接调接口也会被拦住；
      打开细分项会自动把父模块一起勾上。
    </p>
    <ul class="perm-sub-list">
      <li v-for="item in subDialogItems" :key="item.key" class="perm-sub-row">
        <el-switch
          :model-value="isSubGranted(item)"
          size="small"
          @update:model-value="(value: boolean | string | number) => toggleSub(item, Boolean(value))"
        />
        <div class="perm-sub-text">
          <strong>{{ item.label }}</strong>
          <span v-if="item.desc">{{ item.desc }}</span>
        </div>
        <span class="perm-sub-state">{{ isSubGranted(item) ? '已授权' : '未授权' }}</span>
      </li>
    </ul>
    <template #footer>
      <el-button @click="subDialog.open = false">完成（已授权 {{ subDialogGranted }}/{{ subDialogItems.length }}）</el-button>
    </template>
  </el-dialog>
</template>

<style>
/* 抽屉内部是 Element Plus 自己的 DOM，作用域选择器打不进去，统一用 .perm-drawer 前缀限定 */
.perm-drawer .el-drawer__body { padding: 0; }
.perm-drawer { max-width: 100vw; }

/* 一级模块行上的「细分」入口：把细分权限收进弹窗，避免列表被撑长 */
.sub-entry {
  flex: 0 0 auto; padding: 2px 9px; color: var(--primary); background: #fff;
  border: 1px solid var(--border); border-radius: 999px; font-size: 12px; line-height: 18px; cursor: pointer;
  transition: border-color .15s ease, background .15s ease;
}
.sub-entry:hover { border-color: #c7d7f5; background: #f5f9ff; }

/* 后台芯片区里的细分入口（与 perm-chip 并排） */
.perm-drawer .perm-chip--sub { color: var(--primary); border-style: dashed; }
.perm-drawer .perm-chip--sub.on { color: var(--primary); border-color: #c7d7f5; background: #f5f9ff; }

/* 细分权限弹窗（teleport 到 body，不能挂在 .perm-drawer 前缀下） */
.perm-sub-dialog .perm-sub-intro { margin: 0 0 12px; color: var(--text-muted); font-size: 12px; line-height: 1.7; }
.perm-sub-dialog .perm-sub-list { margin: 0; padding: 0; list-style: none; display: flex; flex-direction: column; gap: 8px; }
.perm-sub-dialog .perm-sub-row {
  display: flex; align-items: flex-start; gap: 10px;
  padding: 10px 12px; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 8px;
}
.perm-sub-dialog .perm-sub-text { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.perm-sub-dialog .perm-sub-text strong { font-size: 13px; color: var(--text-strong); }
.perm-sub-dialog .perm-sub-text span { font-size: 12px; color: var(--text-muted); line-height: 1.6; }
.perm-sub-dialog .perm-sub-state { flex: 0 0 auto; font-size: 12px; color: var(--text-muted); }

.perm-sheet { display: flex; flex-direction: column; height: 100%; min-height: 0; background: #fff; }
.perm-drawer .group-meta .el-form-item { margin-bottom: 12px; }
.perm-drawer .group-meta .el-form-item:last-child { margin-bottom: 0; }
.permission-group-apply { display: flex; align-items: center; gap: 8px; }
.permission-group-apply .el-select { flex: 1; min-width: 180px; }

.perm-head {
  display: flex; align-items: flex-start; justify-content: space-between; gap: 12px;
  padding: 18px 20px 14px; border-bottom: 1px solid var(--border);
}
.perm-head h3 { margin: 0; font-size: 16px; color: var(--text-strong); }
.perm-head p { margin: 4px 0 0; font-size: 12px; color: var(--text-muted); }

.perm-body { flex: 1; min-height: 0; overflow-y: auto; padding: 16px 20px 24px; display: flex; flex-direction: column; gap: 18px; }
/* 抽屉正文是可滚动的 flex 列：不加这条，内容超高时 el-alert 会被压扁、文字溢出到下面的块里 */
.perm-body > * { flex: 0 0 auto; }

.perm-alert { margin: 0; }
.perm-block { display: flex; flex-direction: column; gap: 10px; }
.perm-block-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.perm-block-head h4 { margin: 0; font-size: 13px; color: var(--text-strong); }
.perm-block-head p { margin: 3px 0 0; font-size: 12px; color: var(--text-muted); }
.perm-quick { display: flex; align-items: center; gap: 6px; font-size: 12px; color: var(--text-muted); }
.perm-quick button { padding: 0; color: var(--primary); background: none; border: 0; cursor: pointer; font-size: 12px; }
.perm-quick button:hover { text-decoration: underline; }
.perm-quick i { font-style: normal; color: var(--border); }

.template-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
.template-card {
  display: flex; flex-direction: column; gap: 3px; padding: 10px 12px; text-align: left;
  background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 8px; cursor: pointer;
  transition: border-color .15s ease, background .15s ease, box-shadow .15s ease;
}
.template-card strong { font-size: 13px; color: var(--text-strong); }
.template-card span { font-size: 12px; color: var(--text-muted); line-height: 1.45; }
.template-card:hover { border-color: #b6c2d2; }
.template-card.active { border-color: var(--primary); background: #eff4ff; box-shadow: inset 0 0 0 1px var(--primary); }

.module-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.module-row { padding: 9px 12px; border: 1px solid var(--border); border-radius: 8px; transition: border-color .15s ease, background .15s ease; }
.module-row.on { border-color: #c7d7f5; background: #f8fbff; }
.module-main { display: flex; align-items: center; gap: 10px; }
.module-text { display: flex; flex-direction: column; min-width: 0; flex: 1; }
.module-text strong { font-size: 13px; color: var(--text-strong); }
.module-text span { font-size: 12px; color: var(--text-muted); }
.module-state { flex: 0 0 auto; font-size: 12px; color: var(--text-placeholder); }
.module-row.on .module-state { color: var(--success); }

.submodule-row { display: flex; flex-wrap: wrap; gap: 6px; margin: 9px 0 1px 42px; }

.perm-chip {
  padding: 3px 10px; font-size: 12px; color: var(--text-regular);
  background: #fff; border: 1px solid var(--border); border-radius: 999px; cursor: pointer;
  transition: all .15s ease;
}
.perm-chip:hover { border-color: #b6c2d2; }
.perm-chip.on { color: var(--primary); background: #eff4ff; border-color: var(--primary); }
/* 不可下放的后台模块（用户管理 / 系统设置） */
.perm-chip.locked { opacity: .5; cursor: not-allowed; }
.perm-chip.locked:hover { border-color: var(--border); }
.perm-chip__lock { margin-left: 5px; font-size: 10px; color: var(--text-placeholder); }

.admin-chip-groups { display: flex; flex-direction: column; gap: 10px; }
.admin-chip-group { display: flex; gap: 12px; align-items: flex-start; }
.admin-chip-group__label { flex: 0 0 60px; padding-top: 5px; font-size: 12px; color: var(--text-muted); }
.admin-chip-group .module-chips { flex: 1 1 auto; }

.scope-group { align-self: flex-start; }
.category-chips { display: flex; flex-wrap: wrap; gap: 6px; }

.perm-hint { margin: 0; font-size: 12px; color: var(--text-muted); }
.perm-hint--warn { color: #b54708; }

.preview-card { padding: 12px 14px; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 8px; }
.preview-card h4 { margin: 0 0 8px; font-size: 12px; color: var(--text-muted); font-weight: 600; letter-spacing: .02em; }
.preview-line { display: flex; gap: 10px; padding: 3px 0; font-size: 12px; }
.preview-label { flex: 0 0 60px; color: var(--text-placeholder); }
.preview-value { color: var(--text-regular); }
.preview-tags { display: flex; flex-wrap: wrap; gap: 5px; }
.preview-empty { margin: 0; font-size: 12px; color: #b54708; }

.bulk-confirm { align-self: flex-start; }

.perm-foot {
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
  padding: 12px 20px; border-top: 1px solid var(--border); background: #fff;
}
.perm-diff { font-size: 12px; color: var(--text-placeholder); }
.perm-diff.active { color: var(--primary); }
.perm-actions { display: flex; gap: 8px; }

@media (max-width: 560px) {
  .template-grid { grid-template-columns: 1fr; }
  .perm-foot { flex-direction: column; align-items: stretch; }
  .perm-actions { justify-content: flex-end; }
}
</style>
