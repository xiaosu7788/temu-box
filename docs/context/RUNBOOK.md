# RUNBOOK：可重复的操作与验证

只记录有依据的步骤。**命令存在不等于已经执行成功**；每条注明本仓库当前的验证状态。
最后核验：2026-11-28。

## 本地开发启动（Windows）

三个服务相互独立，按顺序启动。每个脚本都会先读根部 `.env` 注入进程环境变量。

```powershell
cd <仓库根目录>

# 1) bridge（店铺管理上游，8898）
.\scripts\dev-bridge-local.ps1

# 2) 后端（8089）
.\scripts\dev-backend-local.ps1             # 前台运行，换端口：-Port 8091
.\scripts\dev-backend-local.ps1 -Background # 后台常驻，不占当前终端

# 3) 前端（5173，代理到 8089）
cd frontend
npm run dev
```

也可以一次起前后端：`pwsh -ExecutionPolicy Bypass -File .\scripts\dev.ps1`
（后端与前端都在后台启动，日志写入 `data/logs/`；改完代码后重新执行脚本即可重启后端；
默认不启用 Windows 下不稳定的 `--reload`）。
（该脚本不含 bridge，店铺管理需另外启动）。

**验证状态**：三个脚本本轮均已实际启动并通过 `GET /api/health` 检查。

启动后端时终端应打印：

```
配置：CREDENTIAL_KEY 长度=44（44 表示正常）, bridge=http://127.0.0.1:8898
```

`CREDENTIAL_KEY` 长度为 44 才说明 base64 密钥被完整读到。不是 44 就去看 `.env` 的解析方式（见下文「已知陷阱」）。

### 前置条件

- `backend/.venv` 已创建并安装 `backend/requirements-dev.txt`
- `frontend/node_modules` 已安装
- `data/` 目录存在（首次启动会自动创建需要的子目录）
- bridge 零依赖，无需 `npm install`

## 验证

```powershell
# 后端全部测试（conftest 强制临时数据目录，不碰真实库）
cd backend
.\.venv\Scripts\python.exe -m pytest -q

# 前端类型检查
cd frontend
npx vue-tsc -b --force

# 前端完整构建（含 check:feedback 校验，改过前端组件后再跑）
npm run build
```

**验证状态**：`pytest` 210 项通过（本轮）；`vue-tsc` 通过（本轮）；`npm run build` 在更早的提交中通过，本轮前端未改动。

接口存活检查：

```powershell
Invoke-WebRequest http://127.0.0.1:8089/api/health
```

返回 `{"status":"ok","version":...,"database":{...}}` 即后端与数据库均可用。

## 故障排查

### 端口被占用且杀不掉

```powershell
.\scripts\kill-backend-port.ps1      # 建议管理员权限
```

脚本会清理 8089 / 8090 / 8091 / 5173。

若 `wmic` 也返回 `No Instance(s)`，说明占用进程在提权会话里，**只能重启操作系统**。
本轮实测过一次：`netstat` 显示 PID 存在、`taskkill` 与 `wmic` 均报找不到，重启后释放。

### 改了代码但行为没变

`uvicorn --reload` 只应监控 `app/` 目录（脚本已加 `--reload-dir app`）。
如果行为没更新，先确认端口上是**新进程**而不是残留 worker：

```powershell
netstat -ano | Select-String ":8089\s.*LISTENING"
```

`uvicorn --reload` 在 Windows 上被杀父进程后，`multiprocessing` 的 worker 会继续占端口，
新实例静默启动失败、旧代码继续响应。用 `kill-backend-port.ps1` 清干净再启动。

### 登录（或任何用到 users 的接口）报 500

典型日志：`sqlite3.OperationalError: no such column: users.xxx` 或
`psycopg.errors.UndefinedColumn: column users.xxx does not exist`。

原因是**模型新增了列，但数据库表还没有**——SQLAlchemy 的 SELECT 会带上新列，缺列直接抛错，
登录、用户列表、权限检查全部 500。`user_dict()` 里的 `getattr(row, "xxx", None)` 挡不住：
SQLAlchemy 的属性访问会触发懒加载，抛出的是数据库异常而不是 `AttributeError`。

处理方式：

```powershell
# 本地：重启后端即可，init_database() 里的通用补列器会自动 ALTER TABLE 补列
# （启动日志有「已补列 users.xxx」）
cd backend; .\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8089

# 生产：容器 CMD 是 `alembic upgrade head && uvicorn ...`，重建容器就会执行迁移
docker compose --env-file .env.docker up -d --force-recreate backend
```

**不要**手工 `ALTER TABLE` 了事——本地会被补列器覆盖、生产会与 Alembic 版本号不一致。

### 店铺管理报「服务未配置」或「暂不可用」

两种情况要分开看：

- **「未配置」**（`bridge_configured=false`）：后端没读到 `STORE_BRIDGE_URL` / `STORE_BRIDGE_TOKEN`。
- **「暂不可用」**：配置读到了，但 bridge 没在跑（8898 无监听）。

排查顺序：

```powershell
# 1) bridge 是否在跑
netstat -ano | Select-String ":8898\s.*LISTENING"

# 2) 后端读到的配置
#    看后端启动日志里的「配置：...」行

# 3) 直接问 bridge
#    带 X-Bridge-Token 请求 /health，200 即正常
```

### 「记住密码」报未配置 CREDENTIAL_KEY

`CREDENTIAL_KEY` 必须是 base64 编码的 32 字节（44 字符）。两条常见原因：

1. `.env` 解析时值被截断（见「已知陷阱」）
2. 密钥被换过 → 旧密文解不开，报的是「解密失败」而不是「未配置」，用户需重新保存一次

## 已知陷阱（Windows）

| 现象 | 原因 | 处理 |
|---|---|---|
| `.env` 的值少几个字符 | 用 cmd 的 `for /f "delims=="` 解析，值里的 `=` 被当分隔符 | 用 PowerShell 正则解析，`dev*.ps1` 已统一 |
| 脚本中文显示为乱码 | Windows PowerShell 5.1 按 ANSI 读 UTF-8 无 BOM 文件 | 脚本保存为 UTF-8 with BOM |
| 脚本刷一屏红色 CIM 错误 | `Get-NetTCPConnection` 无匹配结果时抛异常，`-ErrorAction SilentlyContinue` 挡不住 | 改用 `netstat -ano \| Select-String` |
| 改代码后后端退出、页面回到登录页 | Windows 上 uvicorn WatchFiles reloader 在文件变化后可能直接退出 | 默认关闭 `--reload`，改完代码重新运行 `dev-backend-local.ps1 -Background`；前端会自动重连并保留登录态 |
| 后端日志写入失败 | 固定文件名被上一个实例占用 | 日志按天分文件 `data/logs/dev-backend-YYYYMMDD.log` |

## 生产部署

**本仓库的部署由用户执行**，AI 不主动连接服务器。完整步骤见
[`DEPLOYMENT.md`](../../DEPLOYMENT.md)：

- 首次部署：`scripts/docker-deploy.sh`
- 日常更新：`scripts/docker-update-pull.sh`（拉取 GHCR 预构建镜像）
- 后台一键热更新：`scripts/enable-updater.sh` 启用，改动 `docker/updater/**` 后需重跑该脚本才生效

**验证状态**：本轮未执行任何部署或远程操作。
