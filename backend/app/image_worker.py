"""独立生图 Worker 入口。

生产启动：`python -m app.image_worker`。任务事实在 PostgreSQL，Redis 只负责唤醒。
"""
from __future__ import annotations

import logging
import time

from app.services import image_queue, image_studio

logger = logging.getLogger("temubox.image_worker")
BACKUP_RECONCILE_SECONDS = 15 * 60


def _reconcile_missing_backups() -> None:
    try:
        result = image_studio.backup_missing_image_assets(limit=20)
    except Exception:  # noqa: BLE001
        logger.exception("image backup reconciliation failed")
        return
    if result.get("configured") and (result.get("backed_up") or result.get("failed")):
        logger.info(
            "image backup reconciliation checked=%s missing=%s copied=%s failed=%s",
            result.get("checked"), result.get("missing"), result.get("backed_up"), result.get("failed"),
        )


def run() -> None:
    logger.info("image worker started")
    next_backup_reconcile = time.monotonic() + BACKUP_RECONCILE_SECONDS
    while True:
        job_id = image_queue.pop(timeout=2)
        if job_id is None:
            for due_id in image_queue.scan_due(limit=10):
                claimed = image_queue.claim(due_id)
                if claimed is not None:
                    try:
                        image_studio._run_job(due_id, claimed=True)
                    except Exception:  # noqa: BLE001
                        logger.exception("image worker database-scan job failed: %s", due_id)
            image_queue.recover_expired()
        else:
            claimed = image_queue.claim(job_id)
            if claimed is not None:
                try:
                    image_studio._run_job(job_id, claimed=True)
                except Exception:  # noqa: BLE001
                    logger.exception("image worker job failed: %s", job_id)

        if time.monotonic() >= next_backup_reconcile:
            _reconcile_missing_backups()
            next_backup_reconcile = time.monotonic() + BACKUP_RECONCILE_SECONDS


if __name__ == "__main__":
    run()
