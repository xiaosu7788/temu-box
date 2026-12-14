/** 当前用户的模块权限快照（供路由守卫使用，App.vue 登录后写入）。 */

import { ref } from 'vue'

export const ALL_MODULES = ['orders', 'inventory', 'activities', 'tasks', 'tools', 'image', 'store'] as const
export const ALL_STORE_MODULES = ['goods', 'create', 'kefu', 'actions'] as const
/** 后台模块：与后端 permissions.ADMIN_MODULES 一一对应（顺序也保持一致）。 */
export const ALL_ADMIN_MODULES = [
  'monitoring',
  'tasks',
  'inventory',
  'image',
  'half_headcost',
  'weight_headcost',
  'regions',
  'settings',
  'activity',
  'tools',
  'store_users',
  'store_center',
  'companies',
  'users',
  'system',
] as const

export const allowedModules = ref<string[]>([])
export const allowedStoreModules = ref<string[]>([])
/** 当前用户被授予的后台模块（管理员恒全量）。 */
export const allowedAdminModules = ref<string[]>([])
export const isAdminUser = ref(false)

/**
 * 权限快照的加载状态。
 *
 * 路由守卫只在 `ready` 时才拦：首次进站时 App 的 bootstrap 还没回来，
 * 此时按空权限判断会把已授权的用户全踢到「无权限」页。
 */
export const permissionState = ref<'unknown' | 'anonymous' | 'ready'>('unknown')

/**
 * 权限就绪信号：路由守卫 `await` 它，避免整页刷新 / 深链接时
 * 在 getMe 还没回来之前就放行进了一个没权限的地址。
 */
let markReady: () => void = () => {}
export const permissionsReady = new Promise<void>((resolve) => { markReady = resolve })

export function applyPermissions(user: {
  role?: string
  modules?: string[]
  store_modules?: string[]
  admin_modules?: string[]
} | null) {
  if (!user) {
    allowedModules.value = []
    allowedStoreModules.value = []
    allowedAdminModules.value = []
    isAdminUser.value = false
    permissionState.value = 'anonymous'
    markReady()
    return
  }
  const admin = user.role === 'admin'
  isAdminUser.value = admin
  if (admin) {
    allowedModules.value = [...ALL_MODULES]
    allowedStoreModules.value = [...ALL_STORE_MODULES]
    allowedAdminModules.value = [...ALL_ADMIN_MODULES]
    permissionState.value = 'ready'
    markReady()
    return
  }
  allowedModules.value = Array.isArray(user.modules) ? user.modules : []
  // 后端已经过滤过非法 key 与「不可下放」模块，这里只做类型兜底；
  // 不要再用 ALL_ADMIN_MODULES 二次过滤，否则后端新增后台页面时前端会静默丢掉权限。
  allowedAdminModules.value = Array.isArray(user.admin_modules) ? [...user.admin_modules] : []
  const sm = Array.isArray(user.store_modules) ? user.store_modules : []
  // 有 store 权限但没配二级时默认全开（与后端一致）
  allowedStoreModules.value = sm.length
    ? sm
    : allowedModules.value.includes('store')
      ? [...ALL_STORE_MODULES]
      : []
  permissionState.value = 'ready'
  markReady()
}

/** 路径 → 需要的一级模块 */
const PATH_MODULE: Array<[RegExp, string]> = [
  [/^\/orders/, 'orders'],
  [/^\/inventory/, 'inventory'],
  [/^\/activities/, 'activities'],
  [/^\/tasks/, 'tasks'],
  [/^\/tools/, 'tools'],
  [/^\/image/, 'image'],
  [/^\/store/, 'store'],
]

/** 店铺路径 → 需要的二级模块 */
const STORE_PATH_MODULE: Array<[RegExp, string]> = [
  [/^\/store\/goods/, 'goods'],
  [/^\/store\/create/, 'create'],
  [/^\/store\/kefu/, 'kefu'],
  [/^\/store\/actions/, 'actions'],
]

export function firstAllowedPath(): string {
  const map: Record<string, string> = {
    orders: '/orders',
    inventory: '/inventory',
    activities: '/activities',
    tasks: '/tasks',
    tools: '/tools',
    image: '/image',
    store: '/store/goods',
  }
  for (const key of ALL_MODULES) {
    if (allowedModules.value.includes(key)) {
      if (key === 'store') {
        const sub = ALL_STORE_MODULES.find((s) => allowedStoreModules.value.includes(s))
        if (sub) return map.store.replace('goods', sub)
        continue
      }
      return map[key]
    }
  }
  return '/'
}

/** 业务模块权限（管理员恒开）。用于页面内的细分开关，如库存管理的两个头程标签页。 */
export function hasModule(key: string): boolean {
  if (isAdminUser.value) return true
  return allowedModules.value.includes(key)
}

/** 该路径当前用户能否访问 */
export function canVisit(path: string): boolean {
  if (isAdminUser.value) return true
  const hit = PATH_MODULE.find(([re]) => re.test(path))
  if (!hit) return true
  if (!allowedModules.value.includes(hit[1])) return false
  if (hit[1] !== 'store') return true
  const sub = STORE_PATH_MODULE.find(([re]) => re.test(path))
  if (!sub) return true
  return allowedStoreModules.value.includes(sub[1])
}

/** 后台路径 → 需要的后台模块 */
const ADMIN_PATH_MODULE: Array<[RegExp, string]> = [
  [/^\/admin\/monitoring/, 'monitoring'],
  [/^\/admin\/tasks/, 'tasks'],
  [/^\/admin\/inventory/, 'inventory'],
  [/^\/admin\/image/, 'image'],
  [/^\/admin\/regions/, 'regions'],
  [/^\/admin\/settings/, 'settings'],
  [/^\/admin\/activity-settings/, 'activity'],
  [/^\/admin\/tools/, 'tools'],
  [/^\/admin\/store-users/, 'store_users'],
  [/^\/admin\/store-sessions/, 'store_users'],
  [/^\/admin\/store-center/, 'store_center'],
  [/^\/admin\/store-logs/, 'store_center'],
  [/^\/admin\/kefu-actions/, 'store_center'],
  [/^\/admin\/audit-logs/, 'store_center'],
  [/^\/admin\/users/, 'users'],
  [/^\/admin\/system/, 'system'],
]

const ADMIN_MODULE_PATH: Record<string, string> = {
  monitoring: '/admin/monitoring',
  tasks: '/admin/tasks',
  inventory: '/admin/inventory',
  image: '/admin/image',
  regions: '/admin/regions',
  settings: '/admin/settings',
  activity: '/admin/activity-settings',
  tools: '/admin/tools',
  store_users: '/admin/store-users',
  store_center: '/admin/store-center',
  companies: '/admin/companies',
  users: '/admin/users',
  system: '/admin/system',
}

export function canAdminModule(key: string): boolean {
  if (isAdminUser.value) return true
  return allowedAdminModules.value.includes(key)
}

/** 后台路径 → 需要的后台模块；不是后台路径返回 null */
export function adminModuleOfPath(path: string): string | null {
  const hit = ADMIN_PATH_MODULE.find(([re]) => re.test(path))
  return hit ? hit[1] : null
}

/** 能否进入该后台页面。非后台路径一律交给 canVisit。 */
export function canVisitAdmin(path: string): boolean {
  if (isAdminUser.value) return true
  const key = adminModuleOfPath(path)
  if (!key) return false
  return allowedAdminModules.value.includes(key)
}

/** 第一个可访问的后台页面；没有后台权限返回空串 */
export function firstAllowedAdminPath(): string {
  for (const key of ALL_ADMIN_MODULES) {
    if (allowedAdminModules.value.includes(key)) return ADMIN_MODULE_PATH[key]
  }
  return ''
}

/** 是否拥有任意后台权限 */
export function hasAnyAdminAccess(): boolean {
  return isAdminUser.value || allowedAdminModules.value.length > 0
}
