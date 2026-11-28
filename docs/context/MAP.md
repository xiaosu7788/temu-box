# MAP：目录、端口、配置与部署位置

本文件只记录「改哪里 / 跑在哪个端口 / 配置从哪来」这类映射关系。
目录职责的权威描述在 [`AGENTS.md`](../../AGENTS.md) 的「目录与关键文件」一节，此处不重复展开。

最后核验：2026-11-28，范围为本仓库工作副本。

## 端口

| 端口 | 服务 | 说明 |
|---|---|---|
| 5173 | 前端 Vite 开发服务器 | 开发时访问入口，通过代理转发 `/api` |
| 8089 | 后端 FastAPI | `API_PORT` 默认值；前端代理目标 |
| 8898 | bridge（店铺管理上游） | Node 服务，仅内网；后端用 `STORE_BRIDGE_URL` 访问 |

生产环境对外端口见 [`DEPLOYMENT.md`](../../DEPLOYMENT.md) 的服务器与 Nginx 章节（`WEB_PORT`，默认 8089）。

## 配置来源

| 配置 | 存放位置 | 谁读取 |
|---|---|---|
| 本地开发变量 | 仓库根部 `.env`（不入库） | `scripts/dev*.ps1` 启动时注入进程环境 |
| 生产变量 | 服务器上的 `.env.docker`（不入库） | `docker-compose.yml` |
| 后端全部环境变量 | `backend/app/config.py` | 后端进程 |

`.env` / `.env.docker` 的键名不在此处枚举，避免与模板文件形成第二权威；
以 `.env.docker.example` 和 `backend/app/config.py` 为准。

## 数据位置

| 数据 | 位置 | 说明 |
|---|---|---|
| 本地数据库 | `data/temubox.db`（SQLite） | `DATABASE_URL` 未设置时的默认值 |
| 生产数据库 | PostgreSQL 容器 | 由 `DATABASE_URL` 指向 |
| 运行时文件 | `data/` 下各子目录 | 库存 Excel、任务与活动结果、日志 |
| bridge 会话 | `bridge/runtime/` | Temu 登录会话文件，删除等于所有店铺需重新登录 |

## 版本

`VERSION` 是版本号唯一来源；`CHANGELOG.md` 按版本分节记录改动。
镜像标签与「版本更新」弹窗都依赖它，见 [`AGENTS.md`](../../AGENTS.md) 的「版本号与更新日志」。

## 部署位置

生产部署在服务器目录下，由 Docker Compose 编排；具体路径、域名、证书与更新流程见
[`DEPLOYMENT.md`](../../DEPLOYMENT.md)。本仓库不保存任何环境私有的主机名、IP 或密钥路径。

## 待核实

- 生产环境当前运行的版本号：没有本轮证据，未写入。
