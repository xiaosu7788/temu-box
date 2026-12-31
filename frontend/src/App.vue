<script setup lang="ts">
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import type { Component } from 'vue'
import {
  ArrowDown,
  ArrowRight,
  Box,
  Calendar,
  Clock,
  Expand,
  Fold,
  SetUp,
  Collection,
  DataAnalysis,
  Menu as MenuIcon,
  OfficeBuilding,
  Picture,
  Search,
  Setting,
  Shop,
} from '@element-plus/icons-vue'
import { getMe, getStatus, isUnauthorizedError, logout } from './api'
import type { User } from './types'
import { applyPermissions, allowedModules as permModules, allowedStoreModules as permStoreModules, canVisit, canVisitAdmin, firstAllowedAdminPath, firstAllowedPath, hasAnyAdminAccess, isAdminUser } from './permissions'
import AuthView from './views/AuthView.vue'
import RegionPicker from './components/RegionPicker.vue'
import AdminLayout from './components/AdminLayout.vue'
import CommandPalette, { type CommandItem } from './components/CommandPalette.vue'
import CompanySwitcher from './components/CompanySwitcher.vue'
import FloatingTaskCenter from './components/FloatingTaskCenter.vue'
import { regionOptionsLoaded, regionOptionsLoading, selectedRegionCode } from './regionState'
import { clearActiveCompany, homeCompanyName, setHomeCompany } from './companyState'
import { applyStoreFeature, storeFeatureEnabled } from './storeState'
import { sidebarCollapsed, toggleSidebarCollapsed } from './sidebarState'

const route = useRoute()
const router = useRouter()
const online = ref(false)
/** 用户端顶栏是否显示公司标签：由「系统设置 → 通用设置 → 显示所属公司」控制 */
const showCompanyBadge = ref(true)
const mobileMenu = ref(false)
const authLoading = ref(true)
const user = ref<User | null>(null)
const backendUnavailable = ref(false)
const backendRetrying = ref(false)
let reconnectTimer: number | undefined
let reconnectInFlight = false
const pageTitle = computed(() => String(route.meta.title || '工作台'))
const paletteOpen = ref(false)
const displayName = computed(() => user.value?.display_name || user.value?.username || '')
const avatarText = computed(() => [...displayName.value][0]?.toUpperCase() || '用')
const fixedDataPage = computed(() => route.path === '/inventory')
const imageWorkbenchPage = computed(() => route.path === '/image' || route.path.startsWith('/image/'))
const showRegionPicker = computed(() => route.path === '/orders' || route.path === '/activities')
const regionModule = computed<'orders' | 'activities' | undefined>(() => route.path === '/orders' ? 'orders' : route.path === '/activities' ? 'activities' : undefined)
watch(regionModule, (module, previous) => {
  if (module && module !== previous) {
    selectedRegionCode.value = ''
    regionOptionsLoaded.value = false
    regionOptionsLoading.value = true
  }
})
const inventoryPage = computed(() => route.path === '/inventory')
// 后台管理是独立页面：/admin 路由下整体切换为 AdminLayout 外壳
const isAdminRoute = computed(() => route.path.startsWith('/admin'))

interface NavChild {
  path: string
  label: string
}

interface NavItem {
  path: string
  label: string
  icon?: Component
  children?: NavChild[]
}

// 权限的唯一真值在 permissions.ts（路由守卫也用同一份）
const allowedModules = permModules
const allowedStoreModules = permStoreModules

const baseMenuItems: NavItem[] = [
  { path: '/orders', label: '订单计算', icon: DataAnalysis },
  { path: '/inventory', label: '库存管理', icon: Box },
  { path: '/activities', label: '批量报名活动', icon: Calendar },
  { path: '/tasks', label: '任务记录', icon: Clock },
  { path: '/tools', label: '工具箱', icon: SetUp },
  { path: '/image', label: '生图工作台', icon: Picture },
]

// 店铺管理入口按模块准入动态渲染（管理员在「用户管理」里逐个开通）；
// 开通后是「我的店铺」可展开分组，子菜单对应三个二级页面。
const menuItems = computed<NavItem[]>(() => {
  const [orders, inventory, activities, tasks, tools, image] = baseMenuItems
  // 上一版这里有个 `if (!storeFeatureEnabled.value) return baseMenuItems` 的提前返回，
  // 会把权限过滤整个绕过（店铺功能一关就是全员全菜单）。店铺开关只影响店铺分组。
  const allowed = allowedModules.value
  const storeAllowed = allowedStoreModules.value

  const storeChildren = [
    { path: '/store/goods', label: '商品查询', key: 'goods' },
    { path: '/store/create', label: '创建商品', key: 'create' },
    { path: '/store/kefu', label: '客服自助', key: 'kefu' },
    { path: '/store/actions', label: '操作记录', key: 'actions' },
  ]
    .filter((x) => storeAllowed.includes(x.key))
    .map(({ path, label }) => ({ path, label }))

  const entries: NavItem[] = []
  if (allowed.includes('orders')) entries.push(orders)
  if (allowed.includes('inventory')) entries.push(inventory)
  if (allowed.includes('activities')) entries.push(activities)
  if (storeFeatureEnabled.value && allowed.includes('store') && storeChildren.length) {
    entries.push({ path: '/store', label: '店铺管理', icon: Shop, children: storeChildren })
  }
  if (allowed.includes('tasks')) entries.push(tasks)
  if (allowed.includes('tools')) entries.push(tools)
  if (allowed.includes('image')) entries.push(image)
  return entries
})

// 顶栏搜索面板（Ctrl K）：与后台同一套交互，条目跟随当前可见菜单
const commandItems = computed<CommandItem[]>(() =>
  menuItems.value.flatMap((item) =>
    item.children
      ? item.children.map((child) => ({ path: child.path, label: child.label, group: item.label }))
      : [{ path: item.path, label: item.label, group: '工作台' }],
  ),
)

const expandedGroups = ref<string[]>([])
function isGroupOpen(path: string): boolean {
  return expandedGroups.value.includes(path)
}

function toggleGroup(path: string): void {
  expandedGroups.value = isGroupOpen(path)
    ? expandedGroups.value.filter((item) => item !== path)
    : [...expandedGroups.value, path]
}

function handleGroupClick(path: string): void {
  if (sidebarCollapsed.value) {
    sidebarCollapsed.value = false
    if (!isGroupOpen(path)) expandedGroups.value = [...expandedGroups.value, path]
    return
  }
  toggleGroup(path)
}

function isActive(item: NavItem): boolean {
  return item.children ? route.path.startsWith(item.path) : route.path === item.path || route.path.startsWith(`${item.path}/`)
}

// 进入店铺任一子页时自动展开分组
watch(
  () => route.path,
  (path) => {
    if (path.startsWith('/store') && !isGroupOpen('/store')) {
      expandedGroups.value = [...expandedGroups.value, '/store']
    }
  },
  { immediate: true },
)

async function checkHealth() {
  if (!user.value) return
  try {
    const status = await getStatus()
    online.value = true
    // 系统设置里的开关：关掉后用户端不显示公司标签
    showCompanyBadge.value = status.show_company_badge !== false
  } catch {
    online.value = false
  }
}

/**
 * 权限加载完之后校正落地页：
 * 深链接进到一个没权限的地址，或者账号被收回了全部模块，都别停在空页面上。
 */
function ensureLanding() {
  if (!user.value) return
  if (route.path.startsWith('/admin')) {
    if (canVisitAdmin(route.path)) return
    const adminHome = firstAllowedAdminPath()
    const bizHome = firstAllowedPath()
    router.replace(adminHome || (bizHome && bizHome !== '/' ? bizHome : '/no-access'))
    return
  }
  if (canVisit(route.path)) return
  const fallback = firstAllowedPath()
  if (fallback && fallback !== '/') {
    router.replace(fallback)
    return
  }
  // 没有业务模块、但有后台权限的账号（例如只被授予「库存管理」后台）：落到后台首页
  router.replace(firstAllowedAdminPath() || '/no-access')
}

function clearReconnectTimer() {
  if (reconnectTimer !== undefined) {
    window.clearTimeout(reconnectTimer)
    reconnectTimer = undefined
  }
}

function scheduleReconnect() {
  clearReconnectTimer()
  if (user.value || !backendUnavailable.value) return
  reconnectTimer = window.setTimeout(() => {
    void retryBackendConnection()
  }, 3000)
}

async function retryBackendConnection() {
  if (reconnectInFlight || user.value) return
  reconnectInFlight = true
  backendRetrying.value = true
  try {
    const nextUser = await getMe()
    backendUnavailable.value = false
    clearReconnectTimer()
    authenticated(nextUser)
  } catch (error) {
    if (isUnauthorizedError(error)) {
      backendUnavailable.value = false
      clearReconnectTimer()
      user.value = null
      applyStoreFeature(null)
      applyPermissions(null)
      setHomeCompany('')
    } else if (backendUnavailable.value) {
      scheduleReconnect()
    }
  } finally {
    reconnectInFlight = false
    backendRetrying.value = false
  }
}

async function bootstrap() {
  try {
    const nextUser = await getMe()
    backendUnavailable.value = false
    authenticated(nextUser)
  } catch (error) {
    user.value = null
    applyStoreFeature(null)
    applyPermissions(null)
    setHomeCompany('')
    if (isUnauthorizedError(error)) {
      backendUnavailable.value = false
    } else {
      backendUnavailable.value = true
      scheduleReconnect()
    }
  } finally {
    authLoading.value = false
  }
}

function authenticated(nextUser: User) {
  backendUnavailable.value = false
  clearReconnectTimer()
  user.value = nextUser
  applyStoreFeature(nextUser)
  applyPermissions(nextUser)
  setHomeCompany(nextUser.company_name || '')
  ensureLanding()
  checkHealth()
}

async function signOut() {
  await logout()
  backendUnavailable.value = false
  clearReconnectTimer()
  user.value = null
  applyPermissions(null)
  applyStoreFeature(null)
  // 清掉公司视角，避免下一个登录的账号继承上一个人的数据域
  clearActiveCompany()
  router.replace('/orders')
}

function navigate(path: string) {
  router.push(path)
  mobileMenu.value = false
}

function handleUserCommand(command: string) {
  if (command === 'logout') void signOut()
}

function onGlobalKeydown(event: KeyboardEvent) {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
    event.preventDefault()
    paletteOpen.value = true
  }
}

onMounted(() => {
  void bootstrap()
  window.addEventListener('keydown', onGlobalKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onGlobalKeydown)
  clearReconnectTimer()
})
</script>

<template>
  <el-config-provider :locale="zhCn">
  <a v-if="user" class="skip-link" href="#main-content">跳到主要内容</a>
  <div v-if="!authLoading && !user && backendUnavailable" class="auth-shell backend-reconnect-shell">
    <section class="backend-reconnect-card">
      <div class="backend-reconnect-mark">API</div>
      <h1>后端服务暂时不可用</h1>
      <p>登录状态仍保留。服务恢复后会自动重新连接，无需重新登录。</p>
      <button
        type="button"
        class="backend-reconnect-button"
        :disabled="backendRetrying"
        @click="retryBackendConnection"
      >
        {{ backendRetrying ? '正在重连…' : '立即重试' }}
      </button>
    </section>
  </div>
  <AuthView v-else-if="!authLoading && !user" @authenticated="authenticated" />
  <AdminLayout v-else-if="user && isAdminRoute" :user="user" :online="online" @sign-out="signOut">
    <router-view />
  </AdminLayout>
  <div v-else-if="user" class="app-shell" :class="{ 'is-sidebar-collapsed': sidebarCollapsed }">
    <aside id="app-sidebar" class="sidebar" :class="{ open: mobileMenu, 'is-collapsed': sidebarCollapsed }">
      <div class="brand">
        <div class="brand-mark"><el-icon><Collection /></el-icon></div>
        <div class="brand-copy">
          <strong>Temu-Box</strong>
          <span>Operations Console</span>
        </div>
      </div>
      <button
        type="button"
        class="sidebar-collapse-button"
        :aria-label="sidebarCollapsed ? '展开左侧导航' : '收起左侧导航'"
        :title="sidebarCollapsed ? '展开左侧导航' : '收起左侧导航'"
        :aria-expanded="!sidebarCollapsed"
        @click="toggleSidebarCollapsed"
      >
        <el-icon><Expand v-if="sidebarCollapsed" /><Fold v-else /></el-icon>
      </button>
      <nav class="nav-list">
        <template v-for="item in menuItems" :key="item.path">
          <button
            v-if="!item.children"
            class="nav-item"
            :class="{ active: isActive(item) }"
            :title="item.label"
            type="button"
            :aria-current="isActive(item) ? 'page' : undefined"
            @click="navigate(item.path)"
          >
            <el-icon><component :is="item.icon" /></el-icon>
            <span class="nav-item__label">{{ item.label }}</span>
          </button>

          <template v-else>
            <button
              class="nav-item nav-item--group"
              :class="{ active: isActive(item) }"
              :title="item.label"
              type="button"
              :aria-expanded="isGroupOpen(item.path)"
              @click="handleGroupClick(item.path)"
            >
              <el-icon><component :is="item.icon" /></el-icon>
              <span class="nav-item__label">{{ item.label }}</span>
              <el-icon class="nav-caret" :class="{ 'is-open': isGroupOpen(item.path) }"><ArrowRight /></el-icon>
            </button>
            <div v-show="isGroupOpen(item.path)" class="nav-children">
              <button
                v-for="child in item.children"
                :key="child.path"
                class="nav-item nav-item--child"
                :class="{ active: route.path === child.path }"
                type="button"
                :aria-current="route.path === child.path ? 'page' : undefined"
                @click="navigate(child.path)"
              >
                <span class="nav-item__label">{{ child.label }}</span>
              </button>
            </div>
          </template>
        </template>
      </nav>
      <div class="sidebar-footer">
        <button v-if="hasAnyAdminAccess()" class="nav-item sidebar-admin" :class="{ active: route.path.startsWith('/admin') }" title="后台管理" type="button" :aria-current="route.path.startsWith('/admin') ? 'page' : undefined" @click="navigate(firstAllowedAdminPath() || '/admin')">
          <el-icon><Setting /></el-icon><span class="nav-item__label">后台管理</span>
        </button>
        <div class="sidebar-status">
          <span class="status-dot" :class="{ online }" />
          <span class="sidebar-status-text">{{ online ? 'API 正常' : 'API 离线' }}</span>
        </div>
      </div>
    </aside>

    <div class="workspace">
      <header class="topbar">
        <el-button class="menu-button" :icon="MenuIcon" circle aria-label="打开导航菜单" aria-controls="app-sidebar" :aria-expanded="mobileMenu" @click="mobileMenu = !mobileMenu" />
        <nav class="admin-breadcrumb" aria-label="当前位置">
          <span class="breadcrumb-root">Temu-Box</span>
          <el-icon class="breadcrumb-sep"><ArrowRight /></el-icon>
          <strong class="breadcrumb-current">{{ pageTitle }}</strong>
          <!-- 公司名属于「账号归属」这类展示信息，放面包屑这行；顶栏右侧留给业务操作 -->
          <span
            v-if="!isAdminUser && showCompanyBadge && homeCompanyName"
            class="breadcrumb-company"
            :title="`当前账号所属公司：${homeCompanyName}`"
          >
            <el-icon><OfficeBuilding /></el-icon>{{ homeCompanyName }}
          </span>
        </nav>
        <div class="admin-topbar-actions">
          <!-- 管理员的公司切换是操作，留在功能区 -->
          <CompanySwitcher />
          <RegionPicker v-if="showRegionPicker" v-model="selectedRegionCode" :module="regionModule" compact />
          <div id="store-topbar-target" class="store-topbar-target"></div>
          <button class="admin-search-trigger" type="button" @click="paletteOpen = true">
            <el-icon><Search /></el-icon>
            <span>搜索页面</span>
            <kbd>Ctrl K</kbd>
          </button>
          <el-dropdown trigger="click" @command="handleUserCommand">
            <button class="admin-user-button" type="button" :aria-label="`${displayName} 的账号菜单`">
              <span class="admin-avatar">{{ avatarText }}</span>
              <span class="admin-user-name">{{ displayName }}</span>
              <el-icon class="admin-user-caret"><ArrowDown /></el-icon>
            </button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="logout">退出登录</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </header>
      <main id="main-content" class="page-content" :class="{ 'page-content--fixed': fixedDataPage, 'page-content--inventory': inventoryPage, 'page-content--image': imageWorkbenchPage }">
        <!-- 页面本身按权限渲染，不再整页替换（无权限的地址由路由守卫处理） -->
        <router-view />
      </main>
    </div>
    <button v-if="mobileMenu" class="sidebar-backdrop" type="button" @click="mobileMenu = false" />
  </div>
  <FloatingTaskCenter v-if="user" />
  <CommandPalette v-model="paletteOpen" :items="commandItems" @navigate="navigate" />
  </el-config-provider>
</template>

<style scoped>

.backend-reconnect-card {
  width: min(420px, 100%);
  padding: 36px 32px;
  border: 1px solid #dde4ec;
  border-radius: 20px;
  background: #fff;
  box-shadow: 0 18px 48px rgba(15, 23, 42, 0.1);
  text-align: center;
}

.backend-reconnect-mark {
  display: grid;
  width: 52px;
  height: 52px;
  margin: 0 auto 16px;
  place-items: center;
  border-radius: 15px;
  background: #1f2937;
  color: #fff;
  font-size: 14px;
  font-weight: 800;
  letter-spacing: 0.04em;
}

.backend-reconnect-card h1 {
  margin: 0 0 10px;
  color: #17212f;
  font-size: 22px;
}

.backend-reconnect-card p {
  margin: 0 0 24px;
  color: #667085;
  line-height: 1.7;
}

.backend-reconnect-button {
  min-width: 140px;
  height: 42px;
  border: 0;
  border-radius: 10px;
  background: #2563eb;
  color: #fff;
  font-size: 14px;
  font-weight: 600;
  cursor: pointer;
}

.backend-reconnect-button:disabled {
  cursor: wait;
  opacity: 0.65;
}

.store-topbar-target {
  display: flex;
  align-items: center;
  min-width: 0;
}

/* 「我的店铺」可展开分组：父项占满宽度并带右向箭头，子项缩进显示 */
.nav-item--group .nav-item__label {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.nav-caret {
  font-size: 13px !important;
  opacity: 0.6;
  transition: transform 0.18s cubic-bezier(.22, 1, .36, 1), opacity 0.12s ease;
}

.nav-caret.is-open {
  transform: rotate(90deg);
  opacity: 0.95;
}

.nav-children {
  display: grid;
  gap: 2px;
  margin: 2px 0 6px 18px;
  padding-left: 10px;
  border-left: 1px solid rgba(148, 163, 184, 0.18);
}

.nav-item--child {
  height: 32px;
  padding: 0 10px;
  font-size: 12.5px;
  color: #98a2b3;
  border-radius: 7px;
  transition: color 0.12s ease, background-color 0.12s ease;
}

.nav-item--child:hover {
  color: #fff;
  background: rgba(148, 163, 184, 0.08);
}

.nav-item--child.active {
  color: #fff;
  background: rgba(59, 130, 246, 0.16);
  font-weight: 600;
}


</style>
