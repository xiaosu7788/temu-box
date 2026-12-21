# Temu-Box

Temu-Box 是用于 Temu 订单成本计算、库存管理和批量报名活动处理的 Web 应用。

## 技术架构

- 前端：Vue 3、TypeScript、Vite、Element Plus
- 后端：FastAPI、SQLAlchemy、Alembic、openpyxl
- 数据库：本地默认 SQLite（`data/temubox.db`），生产用 PostgreSQL（Docker Compose）

## 文档入口

按需要取用，不必全读：

- [AGENTS.md](AGENTS.md) —— 项目规则、目录职责、核心业务逻辑约束（**改动前先看对应章节**）
- [PROJECT_INDEX.md](PROJECT_INDEX.md) —— 按任务找该读哪个文件
- [NOW.md](NOW.md) —— 当前进展、阻塞与下一步
- [docs/context/RUNBOOK.md](docs/context/RUNBOOK.md) —— 本地启动、验证、故障排查
- [docs/context/MAP.md](docs/context/MAP.md) —— 端口、配置来源、数据位置
- [docs/context/DECISIONS.md](docs/context/DECISIONS.md) / [RISKS.md](docs/context/RISKS.md) —— 已确认决策、已知风险
- [DEPLOYMENT.md](DEPLOYMENT.md) —— 服务器部署、域名、更新与备份
- [CHANGELOG.md](CHANGELOG.md) —— 每个版本改了什么
- 部署：Docker Compose、Nginx

## 功能

- 用户注册、管理员审核和权限隔离
- 多区域成本参数与活动价格配置
- 订单成本计算和结果下载
- 库存上传、缓存重建、SKU 查询和明细管理
- 头程减半名单管理
- 批量报名活动、默认及自定义 SKC 识别规则
- 工具箱文件转换：PDF 转 Word、Word 转 PDF、图片合并为 PDF
- 用户任务记录和管理员任务管理
- 后台一键热更新（可选）：在网页后台直接「拉代码 → 拉镜像 → 重启 → 健康检查」，见 [DEPLOYMENT.md](DEPLOYMENT.md) 第 7 节方式 C
- 版本号与更新日志：`VERSION` 记录版本号、`CHANGELOG.md` 记录每个版本改了什么，后台「版本更新」弹窗可查看

## 项目结构

```text
temu-box/
├── backend/                 FastAPI 后端、迁移与测试
├── frontend/                Vue 前端
├── docker/                  容器镜像与 Nginx 配置
├── scripts/                 开发和部署脚本
├── data/                    Excel、任务文件及生成结果
├── docker-compose.yml       生产编排配置
├── VERSION                  版本号（唯一来源）
├── CHANGELOG.md             更新日志（每个版本一节）
├── .env.docker.example      生产环境变量模板
└── DEPLOYMENT.md            完整部署手册
```

## 部署

全新服务器部署、宝塔域名配置、版本更新、日志、备份和故障排查请阅读 [DEPLOYMENT.md](DEPLOYMENT.md)。

快速开始：

```bash
git clone https://github.com/xiaosu7788/temu-box.git
cd temu-box
chmod +x scripts/docker-deploy.sh
./scripts/docker-deploy.sh
```

默认访问地址：`http://服务器IP:8089`

## Windows 本地开发

安装后端依赖：

```powershell
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

安装前端依赖：

```powershell
cd ..\frontend
npm install
cd ..
```

运行开发环境：

```powershell
# 一次启动前后端
pwsh -ExecutionPolicy Bypass -File .\scripts\dev.ps1

# 或分别启动（店铺管理需要 bridge，dev.ps1 不含它）
.\scripts\dev-bridge-local.ps1     # bridge，8898
.\scripts\dev-backend-local.ps1    # 后端，8089（可选 -Port 换端口）
.\scripts\dev-image-worker-local.ps1 # 生图 Worker（Redis 可用时启用）
cd frontend; npm run dev           # 前端，5173
```

- 前端：`http://127.0.0.1:5173`
- API：`http://127.0.0.1:8089`
- API 文档：`http://127.0.0.1:8089/api/docs`

生图模块本地默认使用进程内 fake 渠道闭环。需要验证独立 Worker 时，先配置 `REDIS_URL`，
再运行 `dev-image-worker-local.ps1`。生产 Docker Compose 会启动 Redis 与 `image-worker`，
任务事实保存在 PostgreSQL，图片可通过 `IMAGE_STORAGE_MODE=s3` 切换到 MinIO / R2 等 S3 兼容存储。

PDF 工具的 Word 转 PDF 依赖 LibreOffice Writer。Docker 镜像会安装该组件，本地 Windows 开发环境需单独安装 LibreOffice 并将 `soffice` 加入 `PATH`。

启动脚本都会读根部 `.env` 注入环境变量。具体的前置条件、验证方式和已知陷阱见
[docs/context/RUNBOOK.md](docs/context/RUNBOOK.md)。

## 数据说明

PostgreSQL 保存用户、区域配置、库存明细和任务记录。`data/` 保存库存 Excel、用户上传文件及处理结果。生产备份必须同时包含 PostgreSQL 和 `data/`。

## 验证

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -q

cd ..\frontend
npm run build
```
