from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Dict, Optional

from app.config import TASK_HISTORY_LIMIT, TASKS_DIR
from app.database import delete_task_record, load_task_records, save_task_record
from app.services import system
from app.services.categories import default_category_id
from app.services.regions import region_snapshot
from app.services.half_headcost import load_entries, merge_upload
from app.services.weight_headcost import load_entries as load_weight_entries
from app.services.inventory import load_price_catalog
from app.services.orders import build_delivery_sku_map, generate_summary
from app.services.taskpool import QueueFullError, TaskPool


logger = logging.getLogger("temubox.tasks")


def now_text() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


class TaskManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tasks: Dict[str, dict] = {}
        settings = system.get()
        self._pool = TaskPool("sales-task", settings["task_workers"], settings["task_queue_limit"])
        self._load_existing()

    def apply_pool_settings(self, settings: dict) -> None:
        self._pool.apply(settings["task_workers"], settings["task_queue_limit"])

    def pool_stats(self) -> dict:
        return self._pool.stats()

    def queue_full(self) -> bool:
        return self._pool.full()

    def _load_existing(self) -> None:
        TASKS_DIR.mkdir(parents=True, exist_ok=True)
        for task in load_task_records():
            if task.get("id"):
                self._tasks[task["id"]] = task
        for metadata_path in TASKS_DIR.glob("*/task.json"):
            try:
                task = json.loads(metadata_path.read_text(encoding="utf-8"))
                if task.get("status") in {"queued", "running"}:
                    task.update({
                        "status": "failed",
                        "message": "服务重启，任务已中断",
                        "finished_at": now_text(),
                    })
                    self._write(task)
                self._tasks[task["id"]] = task
                save_task_record(task)
            except (OSError, json.JSONDecodeError, KeyError):
                logger.exception("Cannot load task metadata: %s", metadata_path)

    def _task_dir(self, task_id: str) -> Path:
        return TASKS_DIR / task_id

    def _write(self, task: dict) -> None:
        task_dir = self._task_dir(task["id"])
        task_dir.mkdir(parents=True, exist_ok=True)
        target = task_dir / "task.json"
        temp = task_dir / "task.json.tmp"
        temp.write_text(json.dumps(task, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, target)
        save_task_record(task)

    def create(self, sales_name: str, delivery_name: str, half_name: Optional[str], owner_id: Optional[int], snapshot: Optional[dict] = None, company_id: Optional[int] = None) -> dict:
        task_id = uuid.uuid4().hex
        snapshot = snapshot or region_snapshot(company_id=company_id)
        task = {
            "id": task_id,
            "owner_id": owner_id,
            # 公司随任务一起落库：后台任务列表按公司过滤，执行时也用它取参数
            "company_id": company_id or snapshot.get("company_id"),
            "status": "preparing",
            "progress": 0,
            "message": "正在接收文件",
            "created_at": now_text(),
            "started_at": None,
            "finished_at": None,
            "stats": {},
            "logs": [],
            "files": {
                "sales": sales_name,
                "delivery": delivery_name,
                "half_headcost": half_name,
            },
            "result_file": None,
            "region_code": snapshot["region"]["code"],
            "region_name": snapshot["region"]["name"],
            "category_code": snapshot.get("category", {}).get("code", ""),
            "category_name": snapshot.get("category", {}).get("name", ""),
            "config_version": snapshot["versions"]["order"],
            "config_snapshot": snapshot,
        }
        with self._lock:
            self._tasks[task_id] = task
            self._write(task)
        return self.public(task)

    def file_path(self, task_id: str, file_kind: str) -> Path:
        names = {"sales": "sales.xlsx", "delivery": "delivery.xlsx", "half_headcost": "half_headcost.xlsx"}
        return self._task_dir(task_id) / names[file_kind]

    def queue(self, task_id: str) -> None:
        self._update(task_id, status="queued", progress=5, message="任务已进入处理队列")
        try:
            self._pool.submit(lambda: self._run(task_id))
        except QueueFullError as exc:
            self._update(task_id, status="failed", progress=100, finished_at=now_text(), message=f"任务提交失败：{exc}")

    def _update(self, task_id: str, **values) -> dict:
        with self._lock:
            task = self._tasks[task_id]
            task.update(values)
            self._write(task)
            return dict(task)

    def _log(self, task_id: str, message: str, progress: Optional[int] = None) -> None:
        line = f"{time.strftime('%H:%M:%S')}  {message}"
        with self._lock:
            task = self._tasks[task_id]
            task["logs"] = (task.get("logs", []) + [line])[-100:]
            task["message"] = message
            if progress is not None:
                task["progress"] = progress
            self._write(task)
        logger.info("task=%s %s", task_id, message)

    def _run(self, task_id: str) -> None:
        try:
            self._update(task_id, status="running", started_at=now_text())
            task = self._tasks[task_id]
            snapshot0 = task.get("config_snapshot", {})
            category0 = snapshot0.get("category", {}) or {}
            # 公司来自创建时的快照：执行期间管理员切公司也不会串到别家公司的库存
            company_id = snapshot0.get("company_id") or (category0 or {}).get("company_id")
            # 按品类绑定的库存类目取价目表（未绑定 = A）
            bound = (category0 or {}).get("inventory_category") or "A"
            self._log(task_id, f"正在加载库存数据（{bound}类目）", 15)
            catalog = load_price_catalog(category=bound, log=lambda message: self._log(task_id, message, 35), company_id=company_id)
            task = self._tasks[task_id]
            snapshot = task.get("config_snapshot", {})
            category = snapshot.get("category", {})
            category_id = category.get("id") or default_category_id(company_id)
            half_path = self.file_path(task_id, "half_headcost")
            if task["files"].get("half_headcost") and half_path.exists():
                result = merge_upload(half_path, category_id, bound)
                self._log(
                    task_id,
                    f"头程减半名单已合并（{bound}类目）：新增 {result['added']} 个，当前 {result['total']} 个",
                    45,
                )
            half_entries = load_entries(category_id, bound)
            weight_entries = load_weight_entries(category_id, bound)
            if weight_entries:
                self._log(task_id, f"克重计算头程名单已加载（{bound}类目）：{len(weight_entries)} 个编号", 50)
            settings = snapshot.get("settings") or region_snapshot(task.get("region_code"), task.get("category_code"), company_id=company_id)["settings"]
            self._log(task_id, "正在解析派送订单", 55)
            po_map = build_delivery_sku_map(
                self.file_path(task_id, "delivery"),
                log=lambda message: self._log(task_id, message, 65),
            )
            self._log(task_id, "正在匹配销售订单并计算成本", 75)
            result_path = self._task_dir(task_id) / "销售订单汇总表.xlsx"
            stats = generate_summary(
                self.file_path(task_id, "sales"),
                catalog,
                po_map,
                result_path,
                half_entries,
                log=lambda message: self._log(task_id, message, 95),
                settings=settings,
                weight_headcost_skus=weight_entries,
            )
            self._update(
                task_id,
                status="completed",
                progress=100,
                message="处理完成",
                finished_at=now_text(),
                stats=stats,
                result_file=result_path.name,
            )
        except Exception as exc:
            logger.exception("Task failed: %s", task_id)
            self._log(task_id, f"处理失败：{exc}")
            self._update(
                task_id,
                status="failed",
                finished_at=now_text(),
                message=f"处理失败：{exc}",
            )

    def get(self, task_id: str, owner_id: Optional[int] = None) -> Optional[dict]:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task or (owner_id is not None and task.get("owner_id") != owner_id):
                return None
            return self.public(task)

    def list(self, limit: int = 30, owner_id: Optional[int] = None, company_id: Optional[int] = None):
        with self._lock:
            tasks = sorted(
                (task for task in self._tasks.values()
                 if (owner_id is None or task.get("owner_id") == owner_id)
                 and (company_id is None or task.get("company_id") == company_id)),
                key=lambda item: item["created_at"], reverse=True
            )[: min(limit, TASK_HISTORY_LIMIT)]
            return [self.public(task) for task in tasks]

    def result_path(self, task_id: str, owner_id: Optional[int] = None) -> Optional[Path]:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task or (owner_id is not None and task.get("owner_id") != owner_id) or task.get("status") != "completed" or not task.get("result_file"):
                return None
            path = self._task_dir(task_id) / task["result_file"]
            return path if path.exists() else None

    def delete(self, task_id: str, owner_id: Optional[int]) -> str:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task or (owner_id is not None and task.get("owner_id") != owner_id):
                return "not_found"
            if task.get("status") in {"preparing", "queued", "running"}:
                return "active"
            self._tasks.pop(task_id)
            delete_task_record(task_id, owner_id)
        task_dir = self._task_dir(task_id)
        if task_dir.exists():
            shutil.rmtree(task_dir)
        return "deleted"

    def drop(self, task_id: str) -> None:
        """仅移除内存缓存（磁盘与数据库记录由清理服务负责）。"""
        with self._lock:
            self._tasks.pop(task_id, None)

    @staticmethod
    def public(task: dict) -> dict:
        return {
            "id": task["id"],
            "owner_id": task.get("owner_id"),
            "status": task["status"],
            "progress": task.get("progress", 0),
            "message": task.get("message", ""),
            "created_at": task["created_at"],
            "started_at": task.get("started_at"),
            "finished_at": task.get("finished_at"),
            "stats": task.get("stats", {}),
            "logs": task.get("logs", []),
            "download_ready": bool(task.get("result_file") and task.get("status") == "completed"),
            "region_code": task.get("region_code", "US"),
            "region_name": task.get("region_name", "美国区"),
            "category_code": task.get("category_code", ""),
            "category_name": task.get("category_name", ""),
            "config_version": task.get("config_version", 1),
        }


task_manager = TaskManager()
