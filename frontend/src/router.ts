import { createRouter, createWebHistory } from 'vue-router'
import { canVisit, canVisitAdmin, firstAllowedAdminPath, firstAllowedPath, isAdminUser, permissionState, permissionsReady } from './permissions'

const OrderWorkspace = () => import('./views/OrderWorkspace.vue')
const InventoryManage = () => import('./views/InventoryManage.vue')
const BulkActivity = () => import('./views/BulkActivity.vue')
const StoreConsole = () => import('./views/StoreConsole.vue')
const TaskHistory = () => import('./views/TaskHistory.vue')
const AdminUsers = () => import('./views/AdminUsers.vue')
const AdminPermissionGroups = () => import('./views/AdminPermissionGroups.vue')
const AdminCompanies = () => import('./views/AdminCompanies.vue')
const AdminRegions = () => import('./views/AdminRegions.vue')
const AdminSettings = () => import('./views/AdminSettings.vue')
const AdminActivitySettings = () => import('./views/AdminActivitySettings.vue')
const AdminInventory = () => import('./views/AdminInventory.vue')
const AdminTasks = () => import('./views/AdminTasks.vue')
const AdminStoreCenter = () => import('./views/AdminStoreCenter.vue')
const AdminStoreUsers = () => import('./views/AdminStoreUsers.vue')
const AdminStoreLogs = () => import('./views/AdminStoreLogs.vue')
const AdminKefuActions = () => import('./views/AdminKefuActions.vue')
const AdminSystemSettings = () => import('./views/AdminSystemSettings.vue')
const AdminAuditLogs = () => import('./views/AdminAuditLogs.vue')
const AdminMonitoring = () => import('./views/AdminMonitoring.vue')
const NoAccess = () => import('./views/NoAccess.vue')
const Tools = () => import('./views/Tools.vue')
const ImageStudio = () => import('./views/ImageStudio.vue')
const AgentImageStudio = () => import('./views/AgentImageStudio.vue')
const EcommerceImageStudio = () => import('./views/EcommerceImageStudio.vue')
const ToolDetail = () => import('./views/ToolDetail.vue')
const AdminTools = () => import('./views/AdminTools.vue')
const AdminToolConfig = () => import('./views/AdminToolConfig.vue')

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/no-access', component: NoAccess, meta: { title: '无可用权限' } },
    { path: '/', redirect: '/orders' },
    { path: '/orders', component: OrderWorkspace, meta: { title: '订单计算' } },
    { path: '/sku', redirect: '/inventory' },
    { path: '/inventory', component: InventoryManage, meta: { title: '库存管理' } },
    { path: '/half-headcost', redirect: '/inventory?tab=half-headcost' },
    { path: '/weight-headcost', redirect: '/inventory?tab=weight-headcost' },
    { path: '/activities', component: BulkActivity, meta: { title: '批量报名活动' } },
    // 店铺管理：模块准入由管理员按用户开通（store_access），页面内二次校验。
    // 子路由对应左侧「我的店铺」展开后的三个菜单。
    {
      path: '/store',
      component: StoreConsole,
      redirect: '/store/goods',
      meta: { title: '我的店铺', requiresStore: true },
      children: [
        { path: 'goods', component: () => import('./components/StoreGoodsPanel.vue'), meta: { title: '商品查询' } },
        { path: 'create', component: () => import('./components/StoreProductCreate.vue'), meta: { title: '创建商品' } },
        { path: 'kefu', component: () => import('./components/StoreKefuPanel.vue'), meta: { title: '客服自助' } },
        { path: 'actions', component: () => import('./components/StoreRecordsPanel.vue'), meta: { title: '操作记录' } },
      ],
    },
    { path: '/tasks', component: TaskHistory, meta: { title: '任务记录' } },
    { path: '/tools', component: Tools, meta: { title: '工具箱' } },
    { path: '/image', component: ImageStudio, meta: { title: '生图工作台' } },
    { path: '/image/agent', component: AgentImageStudio, meta: { title: 'Agent生图' } },
    { path: '/image/ecom', component: EcommerceImageStudio, meta: { title: '电商生图' } },
    { path: '/tools/:code', component: ToolDetail, meta: { title: '工具' } },
    { path: '/admin', redirect: '/admin/monitoring' },
    { path: '/admin/companies', component: AdminCompanies, meta: { title: '公司管理' } },
    { path: '/admin/users', component: AdminUsers, meta: { title: '用户管理' } },
    { path: '/admin/permission-groups', component: AdminPermissionGroups, meta: { title: '权限组', adminOnly: true } },
    { path: '/admin/regions', component: AdminRegions, meta: { title: '区域设置' } },
    { path: '/admin/settings', component: AdminSettings, meta: { title: '成本参数' } },
    { path: '/admin/activity-settings', component: AdminActivitySettings, meta: { title: '批量报活动设置' } },
    { path: '/admin/tools', component: AdminTools, meta: { title: '工具管理' } },
    { path: '/admin/tools/:code', component: AdminToolConfig, meta: { title: '工具参数' } },
    { path: '/admin/inventory', component: AdminInventory, meta: { title: '库存管理' } },
    { path: '/admin/image', component: () => import('./views/AdminImageStudio.vue'), meta: { title: '生图运维' } },
    { path: '/admin/tasks', component: AdminTasks, meta: { title: '任务记录' } },
    { path: '/admin/store-users', component: AdminStoreUsers, meta: { title: '用户管理' } },
    { path: '/admin/store-sessions', redirect: '/admin/store-users' },
    { path: '/admin/store-center', component: AdminStoreCenter, meta: { title: '店铺日志与审计' } },
    { path: '/admin/store-logs', redirect: '/admin/store-center?tab=logs' },
    { path: '/admin/kefu-actions', redirect: '/admin/store-center?tab=kefu' },
    { path: '/admin/system', component: AdminSystemSettings, meta: { title: '系统设置' } },
    { path: '/admin/audit-logs', redirect: '/admin/store-center?tab=audit' },
    { path: '/admin/monitoring', component: AdminMonitoring, meta: { title: '系统监控' } },
  ],
})

/**
 * 路由守卫：没有模块权限的地址直接跳到第一个有权限的页面。
 *
 * 之前这里只 import 了 canVisit / firstAllowedPath 却没挂守卫，菜单隐藏了但地址栏照样能进，
 * 页面靠接口 403 自然空掉 —— 用户看到的是「坏了」而不是「没权限」。
 * 后端中间件始终是真正的边界，这里只负责别让用户走进空页面。
 */
router.beforeEach(async (to) => {
  // 等权限快照回来再判断：整页刷新 / 深链接时 getMe 还没返回就被放行，
  // 会让普通用户直接进到一个没权限的地址（页面靠接口 403 空掉）。
  await permissionsReady
  if (permissionState.value !== 'ready') return true
  if (to.path === '/no-access') return true
  // 后台：按「后台管理权限」逐页判定，不再一律放行
  if (to.path.startsWith('/admin')) {
    if ((to.meta.adminOnly || to.path.startsWith('/admin/permission-groups')) && !isAdminUser.value) return { path: '/no-access' }
    if (canVisitAdmin(to.path)) return true
    const adminFallback = firstAllowedAdminPath()
    if (adminFallback && adminFallback !== to.path) return { path: adminFallback }
    const home = firstAllowedPath()
    return { path: !home || home === '/' ? '/no-access' : home }
  }
  if (canVisit(to.path)) return true
  const fallback = firstAllowedPath()
  if (fallback && fallback !== '/' && fallback !== to.path) return { path: fallback }
  // 没有业务模块、但有后台权限的账号（例如只被授予「库存管理」后台）：直接进后台
  const adminFallback = firstAllowedAdminPath()
  if (adminFallback) return { path: adminFallback }
  return { path: '/no-access' }
})
