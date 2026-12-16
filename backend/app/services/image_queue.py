"""Redis 唤醒层与 PostgreSQL 任务租约。

Redis 丢失不会丢任务，Worker 会继续扫描 PostgreSQL。Redis 只用于减少空轮询和
让 API 提交后尽快唤醒 Worker。
"""
from __future__ import annotations

import json
import logging
import socket
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import and_, or_, select

from app.config import IMAGE_WORKER_LEASE_SECONDS, IMAGE_WORKER_POLL_SECONDS, REDIS_URL
from app.database import ImageJob, ImageJobAttempt, SessionLocal

logger = logging.getLogger("temubox.image_queue")
QUEUE_KEY = "temubox:image:jobs"
WORKER_ID = f"{socket.gethostname()}:{uuid.uuid4().hex[:8]}"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _redis_client():
    if not REDIS_URL:
        return None
    try:
        import redis

        return redis.Redis.from_url(REDIS_URL, decode_responses=True)
    except Exception:  # noqa: BLE001
        logger.warning("Redis 客户端初始化失败，Worker 将依赖 PostgreSQL 扫描", exc_info=True)
        return None


def enqueue(job_id: str) -> None:
    client = _redis_client()
    if client is None:
        return
    try:
        client.lpush(QUEUE_KEY, job_id)
    except Exception:  # noqa: BLE001
        logger.warning("Redis 入队失败，任务仍保留在 PostgreSQL：%s", job_id)


def pop(timeout: int = 2) -> Optional[str]:
    client = _redis_client()
    if client is None:
        time.sleep(max(0.2, IMAGE_WORKER_POLL_SECONDS))
        return None
    try:
        item = client.brpop(QUEUE_KEY, timeout=timeout)
        return item[1] if item else None
    except Exception:  # noqa: BLE001
        logger.warning("Redis 出队失败，Worker 将回退数据库扫描", exc_info=True)
        time.sleep(max(0.2, IMAGE_WORKER_POLL_SECONDS))
        return None


def claim(job_id: str) -> Optional[dict]:
    """用 PostgreSQL 行锁领取任务，避免多个 Worker 重复执行。"""
    now = _now()
    lease = now + timedelta(seconds=IMAGE_WORKER_LEASE_SECONDS)
    with SessionLocal.begin() as session:
        row = session.scalar(select(ImageJob).where(ImageJob.id == job_id).with_for_update(skip_locked=True))
        if row is None:
            return None
        if row.deleted_at or row.status not in {"queued", "running"}:
            return None
        lease_until = _as_utc(row.lease_until)
        next_run_at = _as_utc(row.next_run_at)
        if row.status == "running" and lease_until and lease_until > now and row.worker_id != WORKER_ID:
            return None
        if row.status == "running" and row.lease_until is None and next_run_at and next_run_at > now:
            return None
        row.status = "running"
        row.progress = max(int(row.progress or 0), 10)
        row.worker_id = WORKER_ID
        row.lease_until = lease
        row.next_run_at = None
        row.last_heartbeat_at = now
        row.started_at = row.started_at or now
        row.updated_at = now
        return {"id": row.id, "owner_id": row.owner_id, "channel_id": row.channel_id, "params_json": row.params_json, "provider": row.provider, "model": row.model}


def heartbeat(job_id: str) -> bool:
    now = _now()
    with SessionLocal.begin() as session:
        row = session.scalar(select(ImageJob).where(ImageJob.id == job_id, ImageJob.worker_id == WORKER_ID).with_for_update())
        if row is None or row.deleted_at or row.status != "running":
            return False
        row.lease_until = now + timedelta(seconds=IMAGE_WORKER_LEASE_SECONDS)
        row.last_heartbeat_at = now
        row.updated_at = now
        return True


def scan_due(limit: int = 20) -> list[str]:
    now = _now()
    with SessionLocal.begin() as session:
        rows = session.scalars(
            select(ImageJob.id)
            .where(
                ImageJob.deleted_at.is_(None),
                or_(
                    ImageJob.status == "queued",
                    and_(
                        ImageJob.status == "running",
                        or_(
                            and_(ImageJob.lease_until.is_not(None), ImageJob.lease_until <= now),
                            and_(
                                ImageJob.lease_until.is_(None),
                                or_(ImageJob.next_run_at.is_(None), ImageJob.next_run_at <= now),
                            ),
                        ),
                    ),
                ),
            )
            .order_by(ImageJob.created_at)
            .limit(max(1, min(limit, 100)))
        ).all()
        return list(rows)


def recover_expired() -> int:
    now = _now()
    with SessionLocal.begin() as session:
        rows = session.scalars(select(ImageJob).where(
            ImageJob.status == "running",
            ImageJob.lease_until.is_not(None),
            ImageJob.deleted_at.is_(None),
        )).all()
        rows = [row for row in rows if (_as_utc(row.lease_until) or now) <= now]
        for row in rows:
            attempt = session.scalar(
                select(ImageJobAttempt)
                .where(ImageJobAttempt.job_id == row.id)
                .order_by(ImageJobAttempt.attempt_no.desc())
                .limit(1)
                .with_for_update()
            )
            row.worker_id = None
            row.lease_until = None
            row.last_heartbeat_at = None
            row.updated_at = now
            if attempt and attempt.status == "running" and attempt.provider_task_id:
                attempt.next_poll_at = now
                attempt.updated_at = now
                row.next_run_at = now
            elif attempt is None:
                row.status = "queued"
                row.next_run_at = None
            else:
                row.status = "needs_review"
                row.progress = 95
                row.error_code = "IMAGE_WORKER_INTERRUPTED"
                row.error_message = "Worker 在提交阶段中断，无法确认上游是否已创建任务，需要管理员核对。"
                row.finished_at = None
                row.next_run_at = None
                if attempt and attempt.status == "running":
                    attempt.status = "needs_review"
                    attempt.error_code = row.error_code
                    attempt.error_message = row.error_message
                    attempt.last_upstream_status = "unknown"
                    attempt.next_poll_at = None
                    attempt.finished_at = None
                    attempt.updated_at = now
        return len(rows)
