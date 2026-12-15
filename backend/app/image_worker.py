"""独立生图 Worker 入口。

生产启动：`python -m app.image_worker`。任务事实在 PostgreSQL，Redis 只负责唤醒。
"""
from __future__ import annotations

import logging
import time

from app.services import image_queue, image_studio

logger = logging.getLogger("temubox.image_worker")


def run() -> None:
    logger.info("image worker started")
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
            time.sleep(0.2)
            continue
        claimed = image_queue.claim(job_id)
        if claimed is None:
            continue
        try:
            image_studio._run_job(job_id, claimed=True)
        except Exception:  # noqa: BLE001
            logger.exception("image worker job failed: %s", job_id)


if __name__ == "__main__":
    run()
