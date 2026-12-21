import threading
import time
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.config import ACTIVITY_DIR, TASKS_DIR
from app.database import create_activity_job, create_user, get_activity_job, load_task_records, update_activity_job
from app.main import app
from app.services import system
from app.services.activity_tasks import ActivityTaskManager, activity_task_manager
from app.services.auth import hash_password
from app.services.cleanup import run_once
from app.services.taskpool import QueueFullError, TaskPool
from app.services.tasks import task_manager


def _drain(pool: TaskPool, timeout: float = 10) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline and pool.stats()["queued"] > 0:
        time.sleep(0.02)


def test_task_pool_enforces_queue_limit():
    pool = TaskPool("test-limit", 1, 2, max_threads=4)
    release = threading.Event()
    try:
        pool.submit(lambda: release.wait(5))
        pool.submit(lambda: release.wait(5))
        with pytest.raises(QueueFullError):
            pool.submit(lambda: None)
    finally:
        release.set()
        _drain(pool)


def test_task_pool_respects_concurrency_and_hot_reconfigure():
    pool = TaskPool("test-conc", 2, 10, max_threads=8)
    active = 0
    peak = 0
    lock = threading.Lock()

    def work():
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.05)
        with lock:
            active -= 1

    for _ in range(6):
        pool.submit(work)
    _drain(pool)
    assert peak <= 2

    pool.apply(4, 20)
    stats = pool.stats()
    assert stats["workers"] == 4
    assert stats["queue_limit"] == 20


def test_activity_manager_rejects_create_when_queue_full():
    system.update({"activity_workers": 1, "activity_queue_limit": 1})
    activity_task_manager.apply_pool_settings(system.get())
    release = threading.Event()
    try:
        activity_task_manager._pool.submit(lambda: release.wait(5))
        with pytest.raises(QueueFullError):
            activity_task_manager.create("demo.xlsx", 1, b"x", None)
    finally:
        release.set()
        _drain(activity_task_manager._pool)
    system.update({"activity_workers": 2, "activity_queue_limit": 50})
    activity_task_manager.apply_pool_settings(system.get())


def test_activity_jobs_are_requeued_after_restart():
    snapshot = {"region": {"code": "US", "name": "美国区"}, "versions": {"activity": 1}, "settings": {"activity": {"headcost": 5}}}
    job = create_activity_job("recover-running", "demo.xlsx", 1, snapshot)
    update_activity_job(job["id"], status="running", progress=50, message="处理中")
    job_dir = ACTIVITY_DIR / job["id"]
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "input.xlsx").write_bytes(b"not-an-excel")

    ActivityTaskManager()  # 模拟服务重启

    deadline = time.time() + 10
    current = get_activity_job(job["id"])
    while time.time() < deadline and current["status"] not in {"failed", "completed"}:
        time.sleep(0.1)
        current = get_activity_job(job["id"])
    # 输入文件无效：任务被重新执行后失败，而不是永远卡在 running
    assert current["status"] == "failed"


def test_activity_jobs_without_input_marked_failed_after_restart():
    snapshot = {"region": {"code": "US", "name": "美国区"}, "versions": {"activity": 1}, "settings": {"activity": {"headcost": 5}}}
    job = create_activity_job("recover-missing", "demo.xlsx", 1, snapshot)
    update_activity_job(job["id"], status="queued", progress=5, message="任务已进入处理队列")

    ActivityTaskManager()  # 模拟服务重启（input.xlsx 不存在）

    current = get_activity_job(job["id"])
    assert current["status"] == "failed"
    assert "无法恢复" in current["message"]


def test_admin_can_view_and_update_system_settings_with_live_pool_apply():
    create_user("system_settings_admin", hash_password("adminpass123"), role="admin", status="approved")
    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "system_settings_admin", "password": "adminpass123"}).status_code == 200
        current = client.get("/api/admin/system-settings")
        assert current.status_code == 200
        payload = current.json()["settings"]
        payload["task_workers"] = 3
        payload["task_queue_limit"] = 77
        saved = client.put("/api/admin/system-settings", json=payload)
        assert saved.status_code == 200
        assert saved.json()["settings"]["task_queue_limit"] == 77
        # 并发/队列上限热更新立即生效
        assert task_manager.pool_stats()["queue_limit"] == 77
        assert task_manager.pool_stats()["workers"] == 3
        # Pydantic 边界校验
        bad = dict(payload)
        bad["task_workers"] = 99
        assert client.put("/api/admin/system-settings", json=bad).status_code == 422
    system.update({"task_workers": 2, "task_queue_limit": 50})
    task_manager.apply_pool_settings(system.get())


def test_admin_can_update_pdf_tool_limits_and_apply_conversion_concurrency():
    from app.services import pdf_tools

    original = system.get()
    original_pdf = {key: original[key] for key in pdf_tools.PUBLIC_SETTINGS_KEYS}
    password = "pdfsettingspass"
    create_user("pdf_settings_admin", hash_password(password), role="admin", status="approved")
    try:
        with TestClient(app) as client:
            login = client.post(
                "/api/auth/login",
                json={"username": "pdf_settings_admin", "password": password},
            )
            assert login.status_code == 200

            payload = client.get("/api/admin/tools/pdf-tools/settings").json()
            payload.update({
                "pdf_upload_limit_mb": 80,
                "pdf_max_pages": 240,
                "pdf_max_images": 45,
                "pdf_image_dpi": 300,
                "pdf_conversion_workers": 1,
            })
            saved = client.put("/api/admin/tools/pdf-tools/settings", json=payload)

            assert saved.status_code == 200
            assert saved.json()["pdf_image_dpi"] == 300
            assert client.get("/api/tools/pdf-tools/settings").json()["pdf_upload_limit_mb"] == 80
            assert pdf_tools._CONVERSION_LIMITER.acquire(wait=False)
            assert not pdf_tools._CONVERSION_LIMITER.acquire(wait=False)
            pdf_tools._CONVERSION_LIMITER.release()

            invalid = dict(payload)
            invalid["pdf_image_dpi"] = 40
            assert client.put("/api/admin/tools/pdf-tools/settings", json=invalid).status_code == 422
    finally:
        settings = system.update(original_pdf)
        pdf_tools.apply_settings(settings)


def test_show_company_badge_setting_persists():
    """界面开关必须能存进去。

    回归点：SystemSettingsPayload 若不声明字段，Pydantic 会静默丢弃，
    表现为「保存成功但值没变」——之前新增设置项踩过一次。
    """
    create_user("badge_admin", hash_password("adminpass123"), role="admin", status="approved")
    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "badge_admin", "password": "adminpass123"}).status_code == 200
        payload = client.get("/api/admin/system-settings").json()["settings"]
        payload["show_company_badge"] = False
        saved = client.put("/api/admin/system-settings", json=payload)
        assert saved.status_code == 200
        assert saved.json()["settings"]["show_company_badge"] is False
        # 再读一次，确认落库而不是只在响应里
        assert client.get("/api/admin/system-settings").json()["settings"]["show_company_badge"] is False
        # 用户端 /api/status 下发给前端
        assert client.get("/api/status").json()["show_company_badge"] is False
    # 还原，避免影响其它用例
    system.update({"show_company_badge": True})


def test_client_ip_prefers_proxy_headers():
    """审计/店铺登录日志要记真实来源 IP，不能只记 nginx 后面的 Docker 内网地址。"""
    from starlette.requests import Request

    from app.services.audit import client_ip

    def make(headers, peer="172.21.0.5"):
        raw = [(k.lower().encode(), v.encode()) for k, v in headers]
        return Request({"type": "http", "headers": raw, "client": (peer, 1234)})

    # XFF 有多跳时取第一跳（最靠近客户端的那段）
    assert client_ip(make([("X-Forwarded-For", "203.0.113.9, 70.41.3.18, 150.172.238.178")])) == "203.0.113.9"
    # 只有 X-Real-IP 时用它
    assert client_ip(make([("X-Real-IP", "198.51.100.7")])) == "198.51.100.7"
    # 都没有才退回 socket 对端地址
    assert client_ip(make([], peer="172.21.0.5")) == "172.21.0.5"
    assert client_ip(None) == ""


def test_regular_user_cannot_access_system_admin_endpoints():
    create_user("system_reader", hash_password("readerpass123"), status="approved")
    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "system_reader", "password": "readerpass123"}).status_code == 200
        assert client.get("/api/admin/system-settings").status_code == 403
        assert client.get("/api/admin/audit-logs").status_code == 403
        assert client.get("/api/admin/monitoring").status_code == 403


def test_cleanup_removes_expired_task_records_and_directories():
    task = task_manager.create("old-sales.xlsx", "old-delivery.xlsx", None, 1)
    task_manager._update(task["id"], status="completed", progress=100, message="处理完成")
    old_text = (datetime.now() - timedelta(days=400)).strftime("%Y-%m-%d %H:%M:%S")
    with task_manager._lock:
        task_manager._tasks[task["id"]]["created_at"] = old_text
        task_manager._write(task_manager._tasks[task["id"]])

    recent = task_manager.create("new-sales.xlsx", "new-delivery.xlsx", None, 1)
    task_manager._update(recent["id"], status="completed", progress=100, message="处理完成")

    system.update({"cleanup_enabled": True, "cleanup_retention_days": 30})
    result = run_once()

    assert result["removed_task_dirs"] >= 1
    assert task["id"] not in {record["id"] for record in load_task_records()}
    assert not (TASKS_DIR / task["id"]).exists()
    assert task_manager.get(task["id"]) is None
    # 未过期的任务不受影响
    assert recent["id"] in {record["id"] for record in load_task_records()}


def test_cleanup_respects_enabled_toggle():
    system.update({"cleanup_enabled": False})
    assert run_once()["skipped"] is True
    system.update({"cleanup_enabled": True})


def test_audit_log_records_login_and_admin_operations():
    create_user("audit_admin", hash_password("auditpass123"), role="admin", status="approved")
    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "audit_admin", "password": "auditpass123"}).status_code == 200
        logs = client.get("/api/admin/audit-logs")
        assert logs.status_code == 200
        actions = {item["action"] for item in logs.json()["items"]}
        assert "auth.login" in actions
        assert logs.json()["actions"]  # 动作清单用于筛选下拉

        # 失败登录也会被审计
        client.post("/api/auth/logout")
        assert client.post("/api/auth/login", json={"username": "audit_admin", "password": "wrong-password"}).status_code == 401
        client.post("/api/auth/login", json={"username": "audit_admin", "password": "auditpass123"})
        failed = client.get("/api/admin/audit-logs", params={"action": "auth.login_failed"}).json()
        assert failed["total"] >= 1

        keyword = client.get("/api/admin/audit-logs", params={"keyword": "登录成功"}).json()
        assert keyword["total"] >= 1


def test_monitoring_endpoint_exposes_runtime_metrics():
    create_user("monitor_admin", hash_password("monitorpass123"), role="admin", status="approved")
    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "monitor_admin", "password": "monitorpass123"}).status_code == 200
        data = client.get("/api/admin/monitoring").json()
        assert 0 <= data["disk"]["percent"] <= 100
        assert data["disk"]["total"] > 0
        assert data["task_pools"]["orders"]["workers"] >= 1
        assert data["task_pools"]["activities"]["workers"] >= 1
        assert "orders" in data["task_counts"]
        assert data["database"]["status"] == "ok"
        assert "tasks_size" in data["storage"]
