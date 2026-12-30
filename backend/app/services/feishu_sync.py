from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone

from app.database import get_feishu_inventory_snapshot
from app.services import feishu_inventory, feishu_tables, system


logger = logging.getLogger("temubox.feishu_sync")


class FeishuSyncScheduler:
    def __init__(self) -> None:
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.last_run_at: str | None = None
        self.last_result: dict | None = None
        self.last_error = ""

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name="feishu-inventory-sync",
            daemon=True,
        )
        self._thread.start()

    def status(self) -> dict:
        return {
            "running": bool(self._thread and self._thread.is_alive()),
            "last_run_at": self.last_run_at,
            "last_result": self.last_result,
            "last_error": self.last_error,
        }

    @staticmethod
    def _is_due(company_id: int, interval_hours: int) -> bool:
        snapshot = get_feishu_inventory_snapshot(company_id)
        if not snapshot:
            return True
        try:
            synced_at = datetime.fromisoformat(str(snapshot.get("synced_at") or ""))
        except ValueError:
            return True
        if synced_at.tzinfo is None:
            synced_at = synced_at.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) - synced_at >= timedelta(hours=interval_hours)

    def run_once(self, *, force: bool = False) -> dict:
        settings = system.get()
        if not settings.get("feishu_sync_enabled", True):
            self.last_result = {"skipped": True, "reason": "disabled"}
            self.last_error = ""
            return self.last_result
        if not feishu_inventory.is_configured():
            self.last_result = {"skipped": True, "reason": "credentials_not_configured"}
            self.last_error = "飞书凭证未配置"
            return self.last_result

        interval_hours = max(1, int(settings.get("feishu_sync_interval_hours", 24)))
        sources = [
            source for source in feishu_tables.list_enabled_sources()
            if str(source.get("wiki_url") or "").strip()
        ]
        if not sources:
            self.last_result = {"skipped": True, "reason": "no_bound_company"}
            self.last_error = ""
            return self.last_result

        synced: dict[str, int] = {}
        errors: list[str] = []
        for source in sources:
            if feishu_tables.is_syncing(int(source["id"])):
                continue
            if not force and not feishu_tables.source_due(source, interval_hours):
                continue
            try:
                result = feishu_tables.sync_source(int(source["id"]), force=True)
                synced[f"{source['company_id']}:{source['id']}"] = int(
                    result.get("record_count") or result.get("sku_count") or 0
                )
            except Exception as exc:  # noqa: BLE001 - 单家公司失败不阻断其它公司
                errors.append(f"{source.get('name') or source.get('id')}: {exc}")
                logger.exception(
                    "飞书数据表定时同步失败，company_id=%s source_id=%s",
                    source.get("company_id"),
                    source.get("id"),
                )

        self.last_run_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.last_error = "；".join(errors)
        self.last_result = {
            "synced": synced,
            "interval_hours": interval_hours,
            "error_count": len(errors),
        }
        return self.last_result

    def _loop(self) -> None:
        self._stop.wait(5)
        while not self._stop.is_set():
            try:
                self.run_once()
            except Exception as exc:  # noqa: BLE001 - 后台线程不能因单次异常退出
                self.last_error = str(exc)
                logger.exception("飞书库存定时同步线程异常")
            self._stop.wait(60)


feishu_sync_scheduler = FeishuSyncScheduler()
