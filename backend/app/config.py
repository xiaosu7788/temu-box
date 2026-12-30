from __future__ import annotations

import os
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parents[2]
API_HOST = os.environ.get("API_HOST", "127.0.0.1")
API_PORT = int(os.environ.get("API_PORT", "8089"))
DATA_DIR = Path(os.environ.get("TEMUBOX_DATA_DIR", PROJECT_DIR / "data")).resolve()
INVENTORY_DIR = DATA_DIR / "inventories"
TASKS_DIR = DATA_DIR / "tasks"
LOGS_DIR = DATA_DIR / "logs"
ACTIVITY_DIR = DATA_DIR / "activities"
IMAGE_DIR = DATA_DIR / "images"
IMAGE_RESULTS_DIR = IMAGE_DIR / "results"
IMAGE_UPLOADS_DIR = IMAGE_DIR / "uploads"
IMAGE_THUMBNAILS_DIR = IMAGE_DIR / "thumbnails"
PDF_JOBS_DIR = DATA_DIR / "pdf_jobs"
# 按公司分目录存放业务文件：companies/<company_id>/{inventories,caches,...}
# 旧版本的文件留在 DATA_DIR 根下，启动时迁移到默认公司目录（幂等）
COMPANIES_DIR = DATA_DIR / "companies"
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
if not DATABASE_URL:
    DATABASE_URL = f"sqlite:///{(DATA_DIR / 'temubox.db').as_posix()}"
DB_CONNECT_TIMEOUT = max(3, int(os.environ.get("DB_CONNECT_TIMEOUT", "10")))
DB_STATEMENT_TIMEOUT_MS = max(1000, int(os.environ.get("DB_STATEMENT_TIMEOUT_MS", "30000")))

# 生图基础设施：API 与 Worker 共用 PostgreSQL，Redis 只负责唤醒/调度，
# 任务事实始终保存在数据库中。未启用 Worker 时，本地测试回退到进程内线程。
REDIS_URL = os.environ.get("REDIS_URL", "").strip()
IMAGE_WORKER_ENABLED = os.environ.get("IMAGE_WORKER_ENABLED", "false").lower() in {"1", "true", "yes"}
IMAGE_WORKER_POLL_SECONDS = max(1, float(os.environ.get("IMAGE_WORKER_POLL_SECONDS", "2")))
IMAGE_WORKER_LEASE_SECONDS = max(30, int(os.environ.get("IMAGE_WORKER_LEASE_SECONDS", "900")))
IMAGE_STORAGE_MODE = os.environ.get("IMAGE_STORAGE_MODE", "local").strip().lower() or "local"
IMAGE_S3_ENDPOINT = os.environ.get("IMAGE_S3_ENDPOINT", "").strip().rstrip("/")
IMAGE_S3_REGION = os.environ.get("IMAGE_S3_REGION", "us-east-1").strip() or "us-east-1"
IMAGE_S3_BUCKET = os.environ.get("IMAGE_S3_BUCKET", "temubox-images").strip() or "temubox-images"
IMAGE_S3_ACCESS_KEY = os.environ.get("IMAGE_S3_ACCESS_KEY", "").strip()
IMAGE_S3_SECRET_KEY = os.environ.get("IMAGE_S3_SECRET_KEY", "").strip()
IMAGE_S3_PREFIX = os.environ.get("IMAGE_S3_PREFIX", "temubox").strip("/") or "temubox"
IMAGE_S3_PRESIGN_SECONDS = max(60, int(os.environ.get("IMAGE_S3_PRESIGN_SECONDS", "900")))
IMAGE_S3_BACKUP_ENDPOINT = os.environ.get("IMAGE_S3_BACKUP_ENDPOINT", "").strip().rstrip("/")
IMAGE_S3_BACKUP_REGION = os.environ.get("IMAGE_S3_BACKUP_REGION", IMAGE_S3_REGION).strip() or IMAGE_S3_REGION
IMAGE_S3_BACKUP_BUCKET = os.environ.get("IMAGE_S3_BACKUP_BUCKET", "").strip()
IMAGE_S3_BACKUP_ACCESS_KEY = os.environ.get("IMAGE_S3_BACKUP_ACCESS_KEY", "").strip()
IMAGE_S3_BACKUP_SECRET_KEY = os.environ.get("IMAGE_S3_BACKUP_SECRET_KEY", "").strip()
IMAGE_S3_BACKUP_PREFIX = os.environ.get("IMAGE_S3_BACKUP_PREFIX", "temubox-backup").strip("/") or "temubox-backup"
IMAGE_S3_RESTORE_ENDPOINT = os.environ.get("IMAGE_S3_RESTORE_ENDPOINT", "").strip().rstrip("/")
IMAGE_S3_RESTORE_REGION = os.environ.get("IMAGE_S3_RESTORE_REGION", IMAGE_S3_REGION).strip() or IMAGE_S3_REGION
IMAGE_S3_RESTORE_BUCKET = os.environ.get("IMAGE_S3_RESTORE_BUCKET", "").strip()
IMAGE_S3_RESTORE_ACCESS_KEY = os.environ.get("IMAGE_S3_RESTORE_ACCESS_KEY", "").strip()
IMAGE_S3_RESTORE_SECRET_KEY = os.environ.get("IMAGE_S3_RESTORE_SECRET_KEY", "").strip()
IMAGE_S3_RESTORE_PREFIX = os.environ.get("IMAGE_S3_RESTORE_PREFIX", "temubox-restore-drill").strip("/") or "temubox-restore-drill"

INVENTORY_PATH = Path(
    os.environ.get("INVENTORY_PATH", INVENTORY_DIR / "库存统计表.xlsx")
).resolve()
PRICE_CACHE_PATH = Path(
    os.environ.get("PRICE_CACHE_PATH", DATA_DIR / "price_cache.json")
).resolve()
HALF_HEADCOST_PATH = Path(
    os.environ.get("HALF_HEADCOST_PATH", DATA_DIR / "half_headcost_skus.json")
).resolve()
HALF_HEADCOST_SEED_PATH = Path(
    os.environ.get("HALF_HEADCOST_SEED_PATH", DATA_DIR / "头程减半初始名单.xlsx")
).resolve()

MAX_UPLOAD_BYTES = int(os.environ.get("MAX_UPLOAD_BYTES", 512 * 1024 * 1024))
TASK_WORKERS = max(1, int(os.environ.get("TASK_WORKERS", "2")))
TASK_HISTORY_LIMIT = max(20, int(os.environ.get("TASK_HISTORY_LIMIT", "100")))
CLEANUP_INTERVAL_SECONDS = max(600, int(os.environ.get("CLEANUP_INTERVAL_SECONDS", "21600")))
_DEFAULT_AUTH_SECRET = "change-this-secret-in-production"
AUTH_SECRET = os.environ.get("AUTH_SECRET", _DEFAULT_AUTH_SECRET)
# 裸跑（不走 docker-compose）时如果没有设置 AUTH_SECRET，会话 cookie 用的是公开的默认密钥，
# 任何人都能伪造 {uid}.{exp}.{hmac}。compose 里用 ${AUTH_SECRET:?...} 拦住了，裸跑没有。
AUTH_SECRET_IS_DEFAULT = AUTH_SECRET == _DEFAULT_AUTH_SECRET
ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "admin").strip()
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "").strip()
SESSION_COOKIE_NAME = "temubox_session"
SESSION_MAX_AGE = max(3600, int(os.environ.get("SESSION_MAX_AGE", "604800")))
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "false").lower() in {"1", "true", "yes"}

# 一键热更新：真正的更新动作由 compose ops profile 里的运维边车执行
# （docker/updater/server.py），后端只负责管理员鉴权 + 代理，不引入额外 HTTP 依赖。
UPDATER_URL = os.environ.get("UPDATER_URL", "http://updater:8899").rstrip("/")
UPDATER_TOKEN = os.environ.get("UPDATER_TOKEN", "").strip()
UPDATER_STATUS_TIMEOUT = max(3, int(os.environ.get("UPDATER_STATUS_TIMEOUT", "60")))
UPDATER_ACTION_TIMEOUT = max(3, int(os.environ.get("UPDATER_ACTION_TIMEOUT", "20")))

# 店铺管理模块：所有 Temu 上游请求都经内网 bridge（bridge/server.js）转发
STORE_BRIDGE_URL = os.environ.get("STORE_BRIDGE_URL", "").rstrip("/")
STORE_BRIDGE_TOKEN = os.environ.get("STORE_BRIDGE_TOKEN", "").strip()
STORE_BRIDGE_TIMEOUT = max(5, int(os.environ.get("STORE_BRIDGE_TIMEOUT", "30")))
PI_AGENT_URL = os.environ.get("PI_AGENT_URL", "").strip().rstrip("/")
PI_AGENT_TOKEN = os.environ.get("PI_AGENT_TOKEN", "").strip()
PI_AGENT_TIMEOUT = max(30, int(os.environ.get("PI_AGENT_TIMEOUT", "600")))
# 登录链路要跑 anti-content + 换码，实测 0.2~3.4s，偶发慢，给足超时
STORE_LOGIN_TIMEOUT = max(10, int(os.environ.get("STORE_LOGIN_TIMEOUT", "120")))
# 「记住密码」的 AES-GCM 密钥（base64 32 字节）；留空则该功能关闭
CREDENTIAL_KEY = os.environ.get("CREDENTIAL_KEY", "").strip()
# 会话有效期兜底（bridge 侧实测 22h+，这里只用于界面倒计时）
STORE_SESSION_HOURS = max(1, int(os.environ.get("STORE_SESSION_HOURS", "22")))

# 飞书 Wiki 多维表格库存源。目标公司通过公司 code 绑定，避免影响淼龙的 Excel 库存。
FEISHU_APP_ID = os.environ.get("FEISHU_APP_ID", "").strip()
FEISHU_APP_SECRET = os.environ.get("FEISHU_APP_SECRET", "").strip()
FEISHU_USER_ACCESS_TOKEN = os.environ.get("FEISHU_USER_ACCESS_TOKEN", "").strip()
FEISHU_REFRESH_TOKEN = os.environ.get("FEISHU_REFRESH_TOKEN", "").strip()
FEISHU_USER_TOKEN_EXPIRES_AT = max(0, int(os.environ.get("FEISHU_USER_TOKEN_EXPIRES_AT", "0") or "0"))
FEISHU_WIKI_URL = os.environ.get("FEISHU_WIKI_URL", "").strip()
FEISHU_OAUTH_REDIRECT_URI = os.environ.get(
    "FEISHU_OAUTH_REDIRECT_URI",
    f"http://127.0.0.1:{API_PORT}/api/admin/feishu-oauth/callback",
).strip()
FEISHU_INVENTORY_COMPANY_CODE = os.environ.get("FEISHU_INVENTORY_COMPANY_CODE", "").strip().lower()
FEISHU_INVENTORY_SOURCE_NAME = os.environ.get("FEISHU_INVENTORY_SOURCE_NAME", "SKU基础信息表").strip() or "SKU基础信息表"
FEISHU_MAX_RECORDS = max(1, int(os.environ.get("FEISHU_MAX_RECORDS", "20000")))
FEISHU_TOKEN_FILE = Path(
    os.environ.get("FEISHU_TOKEN_FILE", DATA_DIR / "feishu_oauth_token.json")
).resolve()


def ensure_directories() -> None:
    for path in (DATA_DIR, INVENTORY_DIR, TASKS_DIR, LOGS_DIR, ACTIVITY_DIR, IMAGE_DIR, IMAGE_RESULTS_DIR, IMAGE_UPLOADS_DIR, IMAGE_THUMBNAILS_DIR, PDF_JOBS_DIR):
        path.mkdir(parents=True, exist_ok=True)
