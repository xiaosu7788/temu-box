# NOW：当前状态

最后更新：2026-11-29。

## 当前目标

四轮改版已上线（`0.20.0`），店铺登录 40002 已修复并上线（`0.20.1`）。等待业务侧验收。

## 最近完成

| 事项 | 版本 | 证据 |
|---|---|---|
| **库存表解析容忍 sheet 改名 + 手工项保护** | 0.21.3 | `pytest` 242 通过（新增 4 项）；11.19 表实测 `J仓` 解析 247 个、`加拿大1仓（纽约仓）` 14 个（修复前 0），3 条手工项进入 `protected`；生产 health 0.21.3、catalog 仍为 1008 |
| **生产部署 0.20.1 → 0.21.1**（含 admin_modules 迁移） | 0.21.1 | health 报 0.21.1；`alembic current` = `20261129_01 (head)`；`users` 四列齐全；管理员登录 HTTP 200 |
| **后台管理权限（按页下放）** | 0.21.0 | `pytest` 233 通过（新增 13 项）；浏览器实测：授权「库存管理」后该用户侧边栏出现后台入口、后台导航只剩库存管理、直连 `/admin/users` 被重定向、接口 403 带模块名 |
| **修复店铺登录 40002「账号异常」** | 0.20.1 | 清理过期会话文件后同一账号 `2***@qq.com` 于 16:20:29 登录成功，`temu_sessions.status=active`；`node test/smoke.js` 20 项通过 |
| **生产部署 0.15.2 → 0.20.0**（含缺失迁移） | 0.20.0 | 服务器 `/var/www/temu-box`；health 报版本；`alembic current` = `20261127_01 (head)` |
| 订单计算首页重排（规则默认收起 + 步骤引导 + 两列上传） | 0.20.0 | 浏览器隔离实例实测（步骤变绿、就绪卡片、提交提示） |
| 用户侧：订单计算提交确认 + 日志窗口重做 + 任务记录状态卡 | 0.19.4 | 浏览器隔离实例实测（确认弹窗列出区域/品类/文件、取消不建任务） |
| 按数据特征改造任务/区域/系统设置三页 | 0.19.3 | 浏览器隔离实例实测（区域操作列 350→150px、保存按钮禁用） |
| 用户管理指标卡 + 快捷筛选 + 用户头像 | 0.19.2 | 浏览器隔离实例实测（点「未配品类」卡 → 表格只剩对应行） |
| 内容区统一：页头/筛选栏组件 + 健康摘要 + 未保存状态 | 0.19.1 | 浏览器隔离实例实测（品类/监控/审计/成本参数） |
| 后台外壳重做：业务域分组导航 + 面包屑 + `Ctrl/⌘K` 命令面板 + 账号菜单 | 0.19.0 | 浏览器隔离实例实测（桌面/移动/深链接/状态持久化） |
| 权限面板重做（模板 / 模块矩阵 / 品类范围 / 生效预览 / 批量授权） | 0.18.0 | `pytest` 220 项通过，`npm run build` 通过 |
| 权限语义统一：模块全关 = 显式无权限（哨兵 `["none"]`），品类支持 `["*"]` | 0.18.0 | `backend/tests/test_permissions_admin.py`（10 项） |
| 路由守卫补上 + 无权限落地页 | 0.18.0 | 浏览器实测：深链接 `/activities` → 跳 `/orders`；零模块账号 → `/no-access` |
| 登录响应补权限快照（修普通用户导航栏全空） | 0.17.4 | `a27a874` 已推送；`pytest` 210 项通过 |
| 品类权限语义改为「空 = 无权限」 | 0.16.5 | `bbe8ded` 已推送 |

## 当前运行状态

**生产**（甲骨文 ARM4H24G，`/var/www/temu-box`，外部 PostgreSQL）：

- 版本 `0.21.3`，`GET /api/health` → `{"status":"ok","version":"0.21.3","database":{"status":"ok","dialect":"postgresql"}}`
- 迁移 `20261129_01 (head)`；`users` 四个权限列齐全（modules / store_modules / categories / admin_modules）
- 现有账号的后台权限均为空（管理员 1 个、普通用户 12 个，品类均为 `["A"]`），尚未授权任何人
- 库存 catalog 1008 个 SKU（其中「手动维护」26 条，上传新表时自动保留）
- 容器：backend(healthy) / frontend / bridge(healthy) / updater(healthy)
- 备份：`backups/temu-box-db-20261130-*.dump`（每次部署前都做）、
  `backups/temu-box-data-20261129-155421.tar.gz`；被删的过期会话在 `/root/temu-box-session-backup-20261129-161917/`；
  镜像有 `:previous` 标签可回滚

**本地**：后端 8089（0.21.1）、前端 5173、bridge 8898 均在运行。

## 2026-11-30 登录 500 复盘（已修复）

**现象**：本地登录报 `Request failed with status code 500`。

**根因**：0.21.0 给 `users` 加了 `admin_modules` 列，但本地 SQLite 还没这列。SQLAlchemy 的 SELECT
会带上模型里声明的所有列，缺列直接抛 `no such column` → 登录、用户列表、权限检查全部 500。
`user_dict()` 里的 `getattr(row, "admin_modules", None)` 挡不住：SQLAlchemy 属性访问会懒加载，
抛的是数据库异常而不是 `AttributeError`。

**处置**：重启后端，`init_database()` 的通用补列器自动 `ALTER TABLE users ADD COLUMN admin_modules`；
实测管理员登录 200。生产部署时由容器启动的 `alembic upgrade head` 应用 `20261129_01`，已验证列存在、登录 200。

**教训**：改 `database.py` 的模型字段后，本地必须重启后端（不能只依赖 `--reload`），
启动日志出现「已补列 users.xxx」才算到位。已写入 [`RUNBOOK.md`](docs/context/RUNBOOK.md)。

## 2026-11-29 店铺登录故障复盘（已修复）

**现象**：登录店铺报「Temu 账号异常，无法登录」，本地正常、服务器不行。

**根因**：`bridge/lib/glo_client.js` 的 `loadKjCookies()` 只要 `session_*.json` 存在就复用其中的
cookie，**不看是否过期**。11-27 登录成功写入的会话在两天后失效，但文件仍留在 `bridge_data` 卷里；
11-29 重新登录时带着这份失效 cookie 请求，Temu 判定账号异常并返回 `errorCode=40002`。
本地能登是因为退出过店铺（`logout` 会硬清理文件），服务器上没人清。

**处置**：

1. 备份并删除过期会话文件，重启 bridge → 同一账号 16:20 登录成功。
2. 代码修复（0.20.1）：登录前 `kj_local.dropSession(account)`；登录失败且错误含 `40001/40002` 时再清一次。
   失败后不自动重试——40002 多为平台风控，连试只会更糟。
   补丁清单见 [`bridge/README.md`](bridge/README.md) 第 20 条。

**注意**：`server.js` 里的 `logout()` 只在内存里存在 `state.ops` 时才被调用；bridge 重启后内存清空，
旧文件就没人清了。这正是本次要补的洞。

## 部署时做的两处补救（需要业务确认）

1. **补齐迁移**：后端镜像 CMD 会在启动时 `alembic upgrade head`，本次自动应用了缺失的 `20261127_01_user_categories`。
2. **品类权限兜底**：12 个普通用户原本 `categories` 为空，按新语义（空 = 无权限）会看不到任何品类数据。
   已把他们的 `categories` 统一设为 `["*"]`（全部品类，含以后新增），**等价于升级前的可见范围**，不是提权。

## 待用户确认

1. 浏览器 `Ctrl+F5` 强刷后验收：后台导航、权限面板、订单首页步骤引导。
2. **11.19 库存表核对**：那 120 个只在旧 `Sheet1` 里存在的 SKU，如果实际还有库存，
   说明这张表导出不全（旧表 423 行 vs 新表 223 行），需要重新导出；如果确实清仓，直接确认应用即可。
3. 12 个用户品类均为 `["A"]`：给某人开后台库存权限后他只能管 A 类目，需要 B/C 的先调整品类范围。
4. 后台管理权限已上线但还没授权任何人。

## 下一步

1. 决定授予谁哪个后台页面（建议从「库存管理」「任务记录」这类只影响业务数据的页面开始；
   `users` / `system` 不可下放）。
2. 按实际运营需要收敛品类权限（默认给 `["*"]` 是权宜之计）。
3. 建议给本地 `.env` 补一个随机的 `AUTH_SECRET`（见 [`RISKS.md`](docs/context/RISKS.md) R1）。

## 证据入口

- 决策与理由：[`docs/context/DECISIONS.md`](docs/context/DECISIONS.md)（D9 权限面板、D10 路由守卫、D11 后台外壳、D12 内容区、D13 首页规则收起）
- 风险与验证缺口：[`docs/context/RISKS.md`](docs/context/RISKS.md)
- 启动与排障：[`docs/context/RUNBOOK.md`](docs/context/RUNBOOK.md)
- 版本明细：[`CHANGELOG.md`](CHANGELOG.md)
