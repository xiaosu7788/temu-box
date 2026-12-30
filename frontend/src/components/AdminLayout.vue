<script setup lang="ts">
/**
 * 后台统一外壳。
 *
 * 信息架构从「12 个平铺菜单 + 一个孤立分组」重排为 5 个业务域；
 * 顶栏只放面包屑与全局操作，页面标题回到内容区，不再上下重复两遍。
 * 新增 Ctrl/⌘+K 命令面板，跨页面跳转不用再逐层展开侧栏。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { canAdminModule, firstAllowedPath, isAdminUser } from '../permissions'
import {
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  Box,
  Clock,
  Expand,
  Fold,
  Location,
  Menu as MenuIcon,
  Monitor,
  OfficeBuilding,
  PriceTag,
  Picture,
  Search,
  Setting,
  SetUp,
  Tickets,
  Tools,
  Upload,
  UserFilled,
} from '@element-plus/icons-vue'
import type { Component } from 'vue'
import type { User } from '../types'
import CompanySwitcher from './CompanySwitcher.vue'
import { getVersion } from '../api'
import VersionDialog from './VersionDialog.vue'
import CommandPalette, { type CommandItem } from './CommandPalette.vue'
import { sidebarCollapsed, toggleSidebarCollapsed } from '../sidebarState'

const props = defineProps<{ user: User; online?: boolean }>()
const emit = defineEmits<{ 'sign-out': [] }>()

const route = useRoute()
const router = useRouter()
const mobileMenu = ref(false)
const paletteOpen = ref(false)
const showVersion = ref(false)
const version = ref('')

const pageTitle = computed(() => String(route.meta.title || '后台管理'))
const inventoryPage = computed(() => route.path === '/admin/inventory')
const displayName = computed(() => props.user.display_name || props.user.username)
const avatarText = computed(() => [...displayName.value][0]?.toUpperCase() || '管')

type NavLeaf = { path: string; label: string; icon: Component; keywords?: string; module: string; adminOnly?: boolean }
type NavGroup = { key: string; label: string; icon: Component; children: NavLeaf[] }

// `module` 对应后端 permissions.ADMIN_MODULES 的 key，导航按当前用户的后台权限过滤
const navGroups: NavGroup[] = [
  {
    key: 'overview',
    label: '概览',
    icon: Monitor,
    children: [
      { path: '/admin/monitoring', label: '系统监控', icon: Monitor, keywords: '磁盘 内存 队列 健康', module: 'monitoring' },
      { path: '/admin/tasks', label: '任务记录', icon: Clock, keywords: '订单 活动 结果 下载', module: 'tasks' },
    ],
  },
  {
    key: 'access',
    label: '用户与权限',
    icon: UserFilled,
    children: [
      { path: '/admin/companies', label: '公司管理', icon: OfficeBuilding, keywords: '公司 分组 数据域 归属', module: 'companies' },
      { path: '/admin/users', label: '用户管理', icon: UserFilled, keywords: '账号 权限 品类 角色', module: 'users' },
      { path: '/admin/permission-groups', label: '权限组', icon: UserFilled, keywords: '角色 预设 权限模板', module: 'permission_groups', adminOnly: true },
      { path: '/admin/store-users', label: '店铺用户', icon: UserFilled, keywords: '会员 店铺账号 准入', module: 'store_users' },
    ],
  },
  {
    key: 'business',
    label: '业务配置',
    icon: SetUp,
    children: [
      { path: '/admin/regions', label: '区域设置', icon: Location, keywords: '站点 国家 币种', module: 'regions' },
      { path: '/admin/settings', label: '成本参数', icon: SetUp, keywords: '头程 操作费 利润', module: 'settings' },
      { path: '/admin/activity-settings', label: '活动设置', icon: PriceTag, keywords: '报名 SKC 规则', module: 'activity' },
      { path: '/admin/inventory', label: '库存管理', icon: Box, keywords: '库存表 上传 明细', module: 'inventory' },
      { path: '/admin/image', label: '生图运维', icon: Picture, keywords: '生图 任务 渠道 模型 结果', module: 'image' },
      { path: '/admin/tools', label: '工具管理', icon: Tools, keywords: '工具 泛欧 定价 参数', module: 'tools' },
    ],
  },
  {
    key: 'audit',
    label: '日志与审计',
    icon: Tickets,
    children: [
      { path: '/admin/store-center', label: '店铺日志与审计', icon: Tickets, keywords: '登录 客服 会话 操作记录', module: 'store_center' },
    ],
  },
  {
    key: 'system',
    label: '系统',
    icon: Tools,
    children: [
      { path: '/admin/system', label: '系统设置', icon: Tools, keywords: '并发 队列 清理 开关', module: 'system' },
    ],
  },
]

/** 只保留当前用户有权限的后台页面；组内empty的整组隐藏。 */
const visibleGroups = computed<NavGroup[]>(() =>
  navGroups
    .map((group) => ({ ...group, children: group.children.filter((leaf) => canAdminModule(leaf.module) && (!leaf.adminOnly || isAdminUser.value)) }))
    .filter((group) => group.children.length > 0),
)

const allLeaves = computed(() => visibleGroups.value.flatMap((group) => group.children))
const commandItems = computed<CommandItem[]>(() =>
  allLeaves.value.map((leaf) => {
    const group = visibleGroups.value.find((item) => item.children.includes(leaf))!
    return { path: leaf.path, label: leaf.label, group: group.label, keywords: leaf.keywords }
  }),
)

const currentGroup = computed(() => visibleGroups.value.find((group) => group.children.some((leaf) => leaf.path === route.path)))
const currentLeaf = computed(() => {
  const exact = allLeaves.value.find((leaf) => leaf.path === route.path)
  if (exact) return exact
  // 子页面（如 /admin/tools/:code）没有自己的导航项，回退到最长的父路径，侧栏才有选中态
  return allLeaves.value
    .filter((leaf) => route.path.startsWith(leaf.path + '/'))
    .sort((left, right) => right.path.length - left.path.length)[0]
})

const NAV_STATE_KEY = 'temubox.admin.expanded-groups'
function loadExpanded(): string[] {
  try {
    const raw = localStorage.getItem(NAV_STATE_KEY)
    if (raw) {
      const parsed = JSON.parse(raw)
      if (Array.isArray(parsed)) return parsed.filter((key) => typeof key === 'string')
    }
  } catch { /* 本地存储不可用就用默认值 */ }
  return ['overview']
}

const expandedGroups = ref<string[]>(loadExpanded())
watch(
  expandedGroups,
  (value) => {
    try { localStorage.setItem(NAV_STATE_KEY, JSON.stringify(value)) } catch { /* 忽略 */ }
  },
  { deep: true },
)

// 深链接或重定向进到某个页面时，自动展开它所在的业务域
watch(
  () => route.path,
  (path) => {
    const group = visibleGroups.value.find((item) => item.children.some((leaf) => leaf.path === path))
    if (group && !expandedGroups.value.includes(group.key)) {
      expandedGroups.value = [...expandedGroups.value, group.key]
    }
  },
  { immediate: true },
)

function toggleGroup(key: string) {
  expandedGroups.value = expandedGroups.value.includes(key)
    ? expandedGroups.value.filter((item) => item !== key)
    : [...expandedGroups.value, key]
}

function handleNavGroupClick(key: string) {
  if (sidebarCollapsed.value) {
    sidebarCollapsed.value = false
    if (!expandedGroups.value.includes(key)) expandedGroups.value = [...expandedGroups.value, key]
    return
  }
  toggleGroup(key)
}

function navigate(path: string) {
  router.push(path)
  mobileMenu.value = false
}

function backToWorkspace() {
  // 只有后台权限的账号没有业务首页，退回「无可用权限」而不是硬跳 /orders
  const home = firstAllowedPath()
  navigate(home && home !== '/' ? home : '/no-access')
}

function handleUserCommand(command: string) {
  if (command === 'version') showVersion.value = true
  if (command === 'logout') emit('sign-out')
}

function onGlobalKeydown(event: KeyboardEvent) {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
    event.preventDefault()
    paletteOpen.value = true
  }
}

onMounted(async () => {
  window.addEventListener('keydown', onGlobalKeydown)
  try {
    version.value = (await getVersion()).version
  } catch {
    version.value = ''
  }
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onGlobalKeydown)
})
</script>

<template>
  <div class="app-shell admin-shell" :class="{ 'is-sidebar-collapsed': sidebarCollapsed }">
    <aside id="app-sidebar" class="sidebar" :class="{ open: mobileMenu, 'is-collapsed': sidebarCollapsed }">
      <div class="brand">
        <div class="brand-mark"><el-icon><Setting /></el-icon></div>
        <div class="brand-copy">
          <strong>后台管理</strong>
          <span>Admin Console</span>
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

      <nav class="nav-list admin-nav-list" aria-label="后台导航">
        <template v-for="group in visibleGroups" :key="group.key">
          <button
            class="nav-item nav-item--group"
            :class="{ active: currentGroup?.key === group.key }"
            :title="group.label"
            type="button"
            :aria-expanded="expandedGroups.includes(group.key)"
            @click="handleNavGroupClick(group.key)"
          >
            <el-icon><component :is="group.icon" /></el-icon>
            <span class="nav-item__label">{{ group.label }}</span>
            <el-icon class="nav-arrow" :class="{ open: expandedGroups.includes(group.key) }">
              <ArrowRight />
            </el-icon>
          </button>
          <div v-show="expandedGroups.includes(group.key)" class="nav-children">
            <button
              v-for="leaf in group.children"
              :key="leaf.path"
              class="nav-child"
              :class="{ active: currentLeaf?.path === leaf.path }"
              :title="leaf.label"
              type="button"
              :aria-current="currentLeaf?.path === leaf.path ? 'page' : undefined"
              @click="navigate(leaf.path)"
            >
              <el-icon><component :is="leaf.icon" /></el-icon>
              <span class="nav-item__label">{{ leaf.label }}</span>
            </button>
          </div>
        </template>
      </nav>

      <div class="sidebar-footer">
        <button class="nav-item admin-back" type="button" title="返回工作台" @click="backToWorkspace">
          <el-icon><ArrowLeft /></el-icon><span class="nav-item__label">返回工作台</span>
        </button>
        <div class="sidebar-status">
          <span class="status-dot" :class="{ online: props.online }" />
          <span class="sidebar-status-text">{{ props.online ? 'API 正常' : 'API 离线' }}</span>
        </div>
      </div>
    </aside>

    <div class="workspace">
      <header class="topbar admin-topbar">
        <el-button class="menu-button" :icon="MenuIcon" circle aria-label="打开后台导航" aria-controls="app-sidebar" :aria-expanded="mobileMenu" @click="mobileMenu = !mobileMenu" />

        <nav class="admin-breadcrumb" aria-label="当前位置">
            <span class="breadcrumb-root">后台管理</span>
            <template v-if="currentGroup">
              <el-icon class="breadcrumb-sep"><ArrowRight /></el-icon>
              <button type="button" class="breadcrumb-group" @click="toggleGroup(currentGroup.key)">
                {{ currentGroup.label }}
              </button>
              <el-icon class="breadcrumb-sep"><ArrowRight /></el-icon>
            </template>
            <strong class="breadcrumb-current">{{ currentLeaf?.label || pageTitle }}</strong>
          </nav>

          <div class="admin-topbar-actions">
            <CompanySwitcher />
            <button class="admin-search-trigger" type="button" @click="paletteOpen = true">
              <el-icon><Search /></el-icon>
              <span>搜索页面</span>
              <kbd>Ctrl K</kbd>
            </button>
            <button v-if="version" class="admin-version-chip" type="button" :title="`当前版本 v${version}，点击查看更新说明`" @click="showVersion = true">
              v{{ version }}
            </button>
            <el-dropdown trigger="click" @command="handleUserCommand">
              <button class="admin-user-button" type="button" :aria-label="`${displayName} 的账号菜单`">
                <span class="admin-avatar">{{ avatarText }}</span>
                <span class="admin-user-name">{{ displayName }}</span>
                <el-icon class="admin-user-caret"><ArrowDown /></el-icon>
              </button>
              <template #dropdown>
                <el-dropdown-menu>
                  <!-- 「返回工作台」侧边栏底部已有独立按钮（移动端抽屉里也在），这里不重复 -->
                  <!-- 「版本与更新」桌面端靠顶栏版本胶囊进入，下拉项只在移动端（胶囊被隐藏）出现 -->
                  <el-dropdown-item command="version" class="admin-version-item">版本与更新</el-dropdown-item>
                  <el-dropdown-item command="logout">退出登录</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </div>
      </header>

      <main
        id="main-content"
        class="page-content admin-page-content"
        :class="{ 'page-content--fixed': inventoryPage, 'page-content--admin-inventory': inventoryPage }"
      >
        <slot />
      </main>
    </div>

    <button v-if="mobileMenu" class="sidebar-backdrop" type="button" @click="mobileMenu = false" />
    <VersionDialog v-model="showVersion" />
    <CommandPalette v-model="paletteOpen" :items="commandItems" @navigate="navigate" />
  </div>
</template>
