# PROJECT_INDEX：任务 → 该看哪里

Temu-Box 是 Temu 订单成本计算、库存管理和批量报名活动处理的内部 Web 应用
（FastAPI + Vue 3）。本文件只做**条件路由**：按当前任务找到该读的文件和章节，
不复制正文，也不是「必读清单」。

## 接手项目时的最小入口

1. [`AGENTS.md`](AGENTS.md) —— 适用规则、项目事实、业务约束（**先读，按章节取用**）
2. [`NOW.md`](NOW.md) —— 当前进展、阻塞与下一步
3. 需要动手时再按下表定位

## 路由表

| 我要做的事 | 去哪看 |
|---|---|
| 了解项目用途、技术栈、功能清单 | [`README.md`](README.md) |
| 查看目录职责、关键文件位置 | [`AGENTS.md`](AGENTS.md)「目录与关键文件」 |
| 本地启动、验证、排障 | [`docs/context/RUNBOOK.md`](docs/context/RUNBOOK.md) |
| 端口、配置来源、数据位置、版本来源 | [`docs/context/MAP.md`](docs/context/MAP.md) |
| 部署、域名、容器、更新流程 | [`DEPLOYMENT.md`](DEPLOYMENT.md) |
| 改成本计算公式 | [`AGENTS.md`](AGENTS.md)「其他领域」→ `backend/app/services/orders.py` |
| 改 SKC 识别规则 | [`AGENTS.md`](AGENTS.md)「SKC 识别规则」→ `backend/app/services/activity.py` |
| 改活动价格逻辑 | [`AGENTS.md`](AGENTS.md)「活动价格计算」→ `backend/app/services/activity.py` |
| 改库存映射与缓存 | [`AGENTS.md`](AGENTS.md)「其他领域」→ `backend/app/services/inventory.py` |
| 改店铺管理（登录、客服、商品） | [`AGENTS.md`](AGENTS.md)「店铺管理模块」→ `backend/app/services/store_*.py` |
| 改 bridge（上游 Node 服务） | [`bridge/README.md`](bridge/README.md)（补丁清单）+ [`AGENTS.md`](AGENTS.md)「店铺管理模块」 |
| 加数据库字段 / 改表结构 | [`docs/context/DECISIONS.md`](docs/context/DECISIONS.md) D3 → [`docs/context/RISKS.md`](docs/context/RISKS.md) R5 → `backend/migrations/versions/` |
| 改用户/后台权限 | [`AGENTS.md`](AGENTS.md)「其他领域」→ `backend/app/services/permissions.py`；公司数据域见 `backend/app/services/auth.py` |
| 改前端页面或组件 | `frontend/src/views/`、`frontend/src/components/` |
| 改前端反馈（消息/确认框） | `frontend/src/feedback.ts`（`check:feedback` 会拦截裸 `confirm`） |
| 跑测试 | [`AGENTS.md`](AGENTS.md)「常用命令」 |
| 发版、改版本号 | [`AGENTS.md`](AGENTS.md)「版本号与更新日志」→ `VERSION`、`CHANGELOG.md` |
| 追查已知问题与风险 | [`docs/context/RISKS.md`](docs/context/RISKS.md) |
| 追溯历史事件 | [`docs/context/history/README.md`](docs/context/history/README.md) |

## 明确不在这里的东西

- 环境变量键名清单：以 `.env.docker.example` 与 `backend/app/config.py` 为准。
- 版本级变更明细：`CHANGELOG.md`。
- 密钥、主机名、IP、证书路径：不入库，也不写入任何文档。

## 待核实

- 生产环境当前版本与迁移状态：详见 [`docs/context/RISKS.md`](docs/context/RISKS.md) 的「验证缺口」。
