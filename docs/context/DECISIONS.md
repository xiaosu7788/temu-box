# DECISIONS：已确认的决策

只记录**已经确认并落地**的决策。尚未确认的想法、猜测和改进建议写进
[`RISKS.md`](RISKS.md) 或对话，不要写在这里。

格式：决策 → 理由 → 影响范围 → 来源。

---

## D1. 品类权限：空数组表示「无权限」，不再表示「全部」

**决策**：`users.categories` 为空时，该用户没有任何品类可访问；管理员不受限（内部用 `None` 表示不限）。

**理由**：运营要求「没权限的用户看不到这个品类的内容」，而不是悄悄给全部权限。空数组当成「全部」会让漏配权限变成越权。

**范围**：`/api/categories` 返回空 → 前端品类选择器显示「未配置品类」且不可选；订单计算、库存、批量报名、头程名单因拿不到品类而显示为空；`guard_category` / `guard_inventory_category` 无品类时返回 403。

**副作用（必须知道）**：升级后所有未配品类的普通用户会看到空页面，需要管理员重新配置。

**来源**：0.16.5（`CHANGELOG.md`），用户明确要求。

---

## D2. 登录接口与 `/api/auth/me` 返回同构的权限快照

**决策**：`POST /api/auth/login` 与 `GET /api/auth/me` 都返回 `public_user(user)` 合并 `permissions.apply_to_form(user)`。

**理由**：前端登录后直接用登录响应刷新菜单。登录响应缺 `modules` 会让 `allowedModules` 为空，普通用户登录后左侧导航全空；管理员因前端对其恒全开而看不出问题，且刷新页面会自愈，所以极难发现。

**范围**：`backend/app/main.py` 的 `login`；回归测试 `test_login_returns_permission_snapshot`（`backend/tests/test_auth.py`）。

**来源**：0.17.4，用户截图反馈「只给了一个品类权限，左侧导航栏全不见了」。

---

## D3. 数据库补列用通用补列器，不再逐个手写

**决策**：`database.py` 的 `_ensure_all_columns()` 在启动时对比 `Base.metadata` 与实际表结构，自动补齐缺失的列；只做 `ALTER TABLE ADD COLUMN` 能表达的事（普通列 + 默认值）。

**理由**：`Base.metadata.create_all()` 只建新表、不给已有表加列。每次给模型加字段，本地老库都会缺列，表现为查询 `no such column` 或写入被静默丢弃。此前已因此出过两次问题。

**范围**：仅 `TEMUBOX_AUTO_CREATE_TABLES != 0` 的环境（本地开发）。生产由 Alembic 负责。主键、唯一列、无默认值的 `NOT NULL`、类型变更一律跳过并写日志。

**来源**：0.16.7，用户同意「可以做」。

---

## D4. `.env` 只用 PowerShell 正则解析

**决策**：所有本地启动脚本读 `.env` 时使用 `-match '^\s*([A-Za-z_]\w*)\s*=\s*(.*?)\s*$'`，不使用 cmd 的 `for /f "delims=="`。

**理由**：`CREDENTIAL_KEY` 是 base64，结尾带 `=` 填充。`delims==` 会把它截成 43 字符，base64 解码失败，`credential_cipher.enabled()` 返回 `False`，前端报「服务端未配置 CREDENTIAL_KEY」。配置从来没缺过，是被截断了。

**范围**：`scripts/dev-backend-local.ps1`、`scripts/dev-bridge-local.ps1`、`scripts/dev.ps1`。

**来源**：0.17.1。

---

## D5. 不主动连接服务器，部署命令交给用户执行

**决策**：没有用户当轮的明确指示，不执行任何 SSH / MCP 远程命令，包括查容器状态、看日志、查数据库、`git pull`、`docker compose pull/up`。改完代码只做到「本地改 → commit → push」。

**理由**：用户明确要求过多次；远程操作不可逆且难以复现，本地验证才是可信证据。

**范围**：所有运维与排障工作流。

**来源**：`AGENTS.md`「工作约定」，用户在会话中明确纠正。

---

## D6. 线上改动只走「提交 → CI 镜像 → 服务器拉取」一条路

**决策**：禁止在服务器上用 `docker exec ... sed -i` 热改容器内文件，也禁止 `sed -i` 改服务器源码。

**理由**：这类改动不进 git、不可追溯，下次 `--force-recreate` 会被镜像覆盖，排查时会误判线上跑的是哪份代码。

**范围**：部署与热修流程。唯一例外是 `.env.docker` 这类不入库的配置。

**来源**：`AGENTS.md`「工作约定」。

---

## D7. 每次推送都改版本号

**决策**：每次推送都修改 `VERSION` 并在 `CHANGELOG.md` 顶部加一节（补丁级 +0.0.1）。

**理由**：运维边车的更新检测、镜像标签、回滚定位都依赖版本号；只推代码不动版本号会导致线上无法判断实际运行的是哪一版。

**范围**：所有提交。

**来源**：`AGENTS.md`「版本号与更新日志」。

---

## D8. 前端后端端口可覆盖

**决策**：`vite.config.ts` 的代理目标读 `VITE_API_PORT`（默认 8089）；`dev-backend-local.ps1` 接受 `-Port` 参数。

**理由**：本机 8089 可能被提权会话里的残留进程占用且无法结束，需要能在不重启系统的情况下继续开发。

**范围**：本地开发。生产端口仍由 Compose 与 Nginx 决定。

**来源**：0.17.0。

---

## D9. 权限面板：模板 + 模块矩阵 + 品类范围 + 生效预览

**决策**：权限编辑从「用户资料弹窗里的三组勾选框」搬到独立右侧抽屉，结构固定为
预设模板 → 功能模块（店铺管理就地展开二级）→ 品类范围（全部 / 指定）→ 生效预览 + 未保存差异；
列表页增加权限摘要列、检索筛选与批量设置权限。

**理由**：原实现一次要在一个 520px 弹窗里改账号资料和三类权限，且「模块权限」与「品类权限」的
空值语义相反（前者空 = 默认全开、后者空 = 无权限），管理员无法判断自己保存后会产生什么效果。
参考 Grafana 的三档角色、Casdoor/RuoYi 的菜单树、Keycloak 的 effective roles：
**模板负责常见配置一键套用，矩阵负责精调，预览负责自证结果**，三者叠加才不用背规则。

**范围**：`components/PermissionEditor.vue`（新）、`views/AdminUsers.vue`、
`services/permissions.py` 的 `TEMPLATES` / `catalog()`、`main.py` 的用户列表与单/批量更新接口。
模块名与说明由 `GET /api/permissions` 下发，新增模块只改 `permissions.py` 一处。

**语义（同批定稿，与 D1 对齐）**：
- `[]`（空数组）= **未配置**，仍按默认策略生效（除店铺外全开），兼容历史数据；
- 模块全部关掉是合法状态，写入哨兵 `["none"]`，生效值为空 → 后端 403、前端落「无权限」页；
- 写入一律走 `modules_for_storage` / `store_modules_for_storage`，API 调用方传空数组即表示全关，
  不需要知道哨兵；
- 品类 `["*"]` = 全部品类（含以后新增），空数组仍是「没有任何品类」。

**副作用**：显式全关是老数据里没有的状态，`store_access` 继续作为 `modules` 里 `store` 的同步别名。

**来源**：0.18.0，用户要求「重新设计权限管理的 UI 和交互逻辑」。

---

## D10. 路由守卫在权限快照就绪后再判断

**决策**：`router.ts` 的 `beforeEach` 先 `await permissionsReady`（`applyPermissions` 完成时 resolve），
再按 `canVisit` / `firstAllowedPath` 决定放行、跳首个有权限页或跳 `/no-access`。

**理由**：`canVisit` / `firstAllowedPath` 早就写好却没有挂守卫（只 import 未使用），
菜单隐藏了但地址栏照样能进没权限的页面，页面靠接口 403 空掉，用户看到的是「坏了」。
直接同步判断又会在首次进站 `getMe` 未返回时把已授权用户踢走，所以必须等就绪信号。
一个模块都没有的账号（0.18.0 才可达）需要一个落地页，否则会停在重定向循环里。

**范围**：`permissions.ts`（`permissionState` / `permissionsReady`）、`router.ts`、
`views/NoAccess.vue`、`App.vue` 的 `ensureLanding`（登录后校正落地页）。

**来源**：0.18.0。

---

## D11. 后台外壳：业务域导航 + 面包屑 + 命令面板

**决策**：后台侧栏按 5 个业务域分组（概览 / 用户与权限 / 业务配置 / 日志与审计 / 系统），
顶栏只放面包屑与全局操作（搜索、版本、账号菜单），页面标题回到内容区；
新增 `Ctrl/⌘ + K` 命令面板作为跨页跳转入口。

**理由**：原来 12 个平铺菜单里「用户管理」出现两次，店铺相关的用户/日志/审计混在一处，
顶栏标题与页面内标题上下重复；页面多了以后只能靠逐层展开侧栏找东西。
参考 Vercel / Linear / Grafana 的后台：分组导航负责结构，面包屑负责定位，
命令面板负责快速跳转，三者各管一件事，互不重复。

**范围**：`components/AdminLayout.vue`（重写）、`components/CommandPalette.vue`（新）、
`styles.css` 的 `.admin-*` 全局类、`views/AdminUsers.vue` 筛选栏。
分组折叠状态存 `localStorage['temubox.admin.expanded-groups']`，深链接自动展开所在分组。
库存管理页继续用自带的 topbar slot，不套面包屑（它有独立的标题与操作区）。

**来源**：0.19.0，用户要求「整个后台管理 UI 和交互逻辑再优化」。

---

## D12. 内容区统一：页头组件、筛选栏、健康摘要与未保存状态

**决策**：后台内容区抽出 `AdminPageHeader` / `AdminFilterBar` 两个基础组件，
先把用户管理、品类管理、审计日志、系统监控四个代表页切过去；监控页加「一眼健康摘要」；
成本参数页用 `JSON.stringify` 做 dirty 判断并阻止未保存时切换区域/品类。

**理由**：15 个 admin 页每页都在重复标题行和筛选栏，操作按钮堆在标题旁，
审计页有四种筛选触发方式，品类页四个平铺 link 挤在 330px 里，成本参数保存按钮一直亮着。
参考 [Grafana 仪表盘最佳实践](https://grafana.com/docs/grafana/latest/visualizations/dashboards/build-dashboards/best-practices/)
的两条原则——「先回答一个问题」「降低认知负荷，保持一致」——先统一结构再谈美化。

**范围**：`components/AdminPageHeader.vue`、`components/AdminFilterBar.vue`（新）、
`views/AdminUsers.vue`、`views/AdminCategories.vue`、`views/AdminAuditLogs.vue`、
`views/AdminMonitoring.vue`、`views/AdminSettings.vue`、`styles.css` 的 `.admin-*` 全局类。
其余 11 个页面仍是老结构，但全局样式已让它们受益；下次改到哪个页面就顺手替换。

**来源**：0.19.1。

---

## D13. 用户端首页：规则默认收起，操作区优先

**决策**：`CostRules` 的折叠状态默认改为「已收起」（本地存过用户选择则尊重用户），
订单计算页在规则条和上传区之间加一条 `①上传销售 → ②上传派送 → ③开始计算` 的步骤引导，
两个上传卡改为两列并排、隐藏自带标题行（`FileUploadCard` 新增 `compact` 属性）。

**理由**：用户反馈「优化完没啥变化」，实际检查发现他每天用的订单计算首页几乎没有改动：
首屏被一大块成本规则表格占掉，真正要操作的「上传 + 计算」被压到下半屏。
规则是「需要时核对」的低频信息，不该占据首屏；步骤引导负责回答「还差什么才能开始」。

**范围**：`components/CostRules.vue`（默认值）、`views/OrderWorkspace.vue`（步骤条 + 两列 + 提示）、
`components/FileUploadCard.vue`（`compact`）。批量报名活动页共用 `CostRules`，
因此活动页的规则也默认收起，行为一致。

**副作用**：老用户若从未手动切换过折叠，会首次看到规则收起；点「展开完整规则」后记住选择。

**来源**：0.20.0，用户第三次反馈「感觉没啥变化」，定位到高频页面未被改造。

---

## D14. 店铺登录前必须清理会话文件

**决策**：`bridge/server.js` 的登录流程在进入 `booting` 之前调用 `kj_local.dropSession(account)`；
登录失败且错误码/消息含 `40001`/`40002` 时再清一次。**不自动重试**。

**理由**：`GloClient.loadKjCookies()` 只要 `session_*.json` 存在就返回其中的 cookie，不看是否过期。
会话过期后文件仍留在 `bridge_data` 卷，下次登录带着失效 cookie 请求，Temu 返回 `errorCode=40002`
（前端显示「Temu 账号异常，无法登录」）。而 `logout()` 只在内存里存在 `state.ops` 时才被调用，
bridge 重启后内存清空，旧文件就没人清理——这是 2026-11-29 线上故障的直接原因。
走到登录接口本就是重建会话，旧文件没有保留价值，因此清理是安全的。

**范围**：`bridge/server.js` 两处（登录前、失败后）。同步 `bridge/README.md` 补丁清单第 20 条。

**不自动重试的理由**：40002 多为平台风控信号，连续重试会加重限制并刷新 54001 冷却计时；
清理后让用户手动重试一次，比在服务端循环重试安全。

**验证**：`node test/smoke.js` 20 项通过；线上清理后同一账号即时登录成功。

**来源**：0.20.1，线上 40002 故障。

---

## D15. 后台管理权限按页面下放，`users` / `system` 不下放

**决策**：新增第四类权限 `users.admin_modules`（JSON 数组），管理员可把 `/admin/*` 的**单个页面**
授予普通用户。判定方式：`admin_access` 依赖读请求路径 → 映射到后台模块 → 检查该用户是否被授权。
`users`（改别人权限）与 `system`（清空数据、升级回滚）**不允许下放**，只留给 `role=admin`。

**理由**：运营侧存在「只想让某个人维护库存表」这类需求，而原来后台边界是 `role == 'admin'` 一刀切，
给管理员账号又等于把所有后台能力（含改权限、清空历史）一起交出去。按页授权能把边界收到刚好够用。

**实现要点**：

- 映射表 `permissions.ADMIN_PATH_MODULES`：60+ 个 `/api/admin/*` 路由不用逐个改依赖，
  新增路由只要登记一条前缀；**未登记的路径一律 403**，宁可误拒也不默认放行。
- 语义与业务模块**故意不同**：业务模块未配置时给默认值（否则加校验会把老用户全挡住），
  而后台权限默认就是「没有」，空数组即无权限，不用哨兵。
- `["*"]` = 全部**可下放**模块，以后新增后台页面自动包含；`normalize_admin_modules` 永远过滤
  `ADMIN_ONLY_KEYS`，API 传了也存不进去。
- 前端：路由守卫按 `adminModuleOfPath` 判定并回落到第一个可用后台页；后台导航按模块过滤，
  空组隐藏；只有后台权限的账号，工作台落地页指向后台而不是 `/no-access`。

**已知取舍**：

- 后台页仍会调用少量用户端只读接口（如 `/api/inventory/categories`），已把这类「无业务数据」的
  接口加进公共白名单；新增后台页时要顺带检查它调了哪些业务接口，否则只给后台权限的账号会 403。
- 「按页授权」不区分读写：给了「库存管理」就能上传/删除库存记录。需要只读能力时得另做维度。

**来源**：0.21.0，用户要求在权限模块新增后台管理权限（举例：库存管理）。

---

## D16. 后台库存管理按品类收口

**决策**：后台 `inventory` 模块权限只决定「能不能进库存管理页」，**能操作哪些库存类目**由
`users.categories` 决定：`Category.inventory_category` 把业务品类映射成库存类目，
`guard_inventory_category()` 在每个库存/头程接口上校验，越界 403。
库存类目**定义**（增删改）属于全局配置，只有 `unrestricted_categories`（管理员或 `["*"]`）能维护。

**理由**：只给某个人「库存管理」后台权限，本意通常是让他维护自己那一摊品类，而不是接管全部库存。
不做这层收口，后台权限等于绕开了品类边界。

**实现要点**：

- 复用现有 `users.categories`，不新增字段：一个用户对品类的可见范围全局一致，
  业务端能看 A、后台也才能管 A，避免两套口径打架。
- 后台库存页的上传/预览/重建、头程导入/删除走的是**不带 `admin` 前缀的老路径**
  （`/api/inventory/*`、`/api/half-headcost/*`），已登记进 `ADMIN_PATH_MODULES`；
  漏登记会让被授权用户被当成「未登记路径」403。
- `allowed_inventory_categories()` 返回值必须是**三态**：`None` = 不限、`[]` = 无权限、列表 = 指定。
  曾经用 `[]` 同时表示「不限」和「无权限」，导致勾了「全部品类」的普通用户被误判 403。
- 前端选择器只列可操作的库存类目（由 `GET /api/categories` 按品类权限推导）；
  没有任何品类授权时给出明确提示。后端才是真正的边界。

**已知取舍**：

- 仍然不区分读写：给了某品类的库存权限就能上传/删除该品类的 SKU。
- 「未传库存类目」会回落到第一个有权限的类目（不越权），而不是报错——沿用用户端既有行为。

**来源**：0.21.2，用户反馈「只希望他能管自己授权的类目」。
