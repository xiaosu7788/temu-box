"""PDF 工具的异步转换任务。"""

from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Sequence

from app.config import PDF_JOBS_DIR
from app.services import pdf_tools, system
from app.services.taskpool import QueueFullError, TaskPool

logger = logging.getLogger("temubox.pdf_jobs")

PDF_JOB_QUEUE_LIMIT = 20
PDF_JOB_RETENTION = timedelta(hours=24)
PDF_JOB_MODES = {"pdf-to-word", "word-to-pdf", "images-to-pdf"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


class PdfJobManager:
    def __init__(self) -> None:
        PDF_JOBS_DIR.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._jobs: dict[str, dict] = {}
        settings = system.get()
        self._pool = TaskPool(
            "pdf-conversion",
            settings.get("pdf_conversion_workers", 2),
            PDF_JOB_QUEUE_LIMIT,
            max_threads=4,
        )
        self._load_existing()

    def apply_settings(self, settings: dict) -> None:
        self._pool.apply(settings.get("pdf_conversion_workers", 2), PDF_JOB_QUEUE_LIMIT)

    def queue_stats(self) -> dict:
        return self._pool.stats()

    def cleanup_expired(self) -> int:
        cutoff = datetime.now(timezone.utc) - PDF_JOB_RETENTION
        removed = 0
        with self._lock:
            expired = [
                job_id
                for job_id, job in self._jobs.items()
                if job.get("status") in {"completed", "failed"}
                and (_parse_time(job.get("finished_at")) or datetime.max.replace(tzinfo=timezone.utc)) < cutoff
            ]
            for job_id in expired:
                shutil.rmtree(self._job_dir(job_id), ignore_errors=True)
                self._jobs.pop(job_id, None)
                removed += 1
        return removed

    def _job_dir(self, job_id: str) -> Path:
        return PDF_JOBS_DIR / job_id

    def _write_locked(self, job: dict) -> None:
        directory = self._job_dir(job["id"])
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / "job.json"
        temporary = directory / "job.json.tmp"
        temporary.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, target)

    def _load_existing(self) -> None:
        for metadata_path in PDF_JOBS_DIR.glob("*/job.json"):
            try:
                job = json.loads(metadata_path.read_text(encoding="utf-8"))
                job_id = str(job.get("id") or "")
                if not job_id or metadata_path.parent != self._job_dir(job_id):
                    continue
                if job.get("status") in {"queued", "running"}:
                    job.update({
                        "status": "failed",
                        "message": "服务重启，转换任务已中断，请重新提交。",
                        "finished_at": _now(),
                    })
                    self._remove_inputs(job)
                    self._write_locked(job)
                elif job.get("status") == "completed" and not (metadata_path.parent / "result").is_file():
                    job.update({
                        "status": "failed",
                        "message": "转换结果文件不存在，请重新提交。",
                        "error": "转换结果文件不存在，请重新提交。",
                        "finished_at": _now(),
                    })
                    self._write_locked(job)
                self._jobs[job_id] = job
            except (OSError, json.JSONDecodeError):
                logger.exception("读取 PDF 转换任务记录失败 path=%s", metadata_path)

    def _remove_inputs(self, job: dict) -> None:
        for item in job.get("inputs", []):
            storage_name = item.get("storage_name")
            if storage_name:
                (self._job_dir(job["id"]) / storage_name).unlink(missing_ok=True)

    def submit(
        self,
        mode: str,
        owner_id: int,
        files: Sequence[tuple[str, bytes]],
        settings: dict,
    ) -> dict:
        if mode not in PDF_JOB_MODES:
            raise ValueError("PDF 转换类型无效。")
        if not files:
            raise ValueError("请至少选择一个文件。")
        self.cleanup_expired()
        if self._pool.full():
            raise QueueFullError("PDF 转换队列已满，请稍后再试。")

        job_id = uuid.uuid4().hex
        job_dir = self._job_dir(job_id)
        inputs = []
        try:
            job_dir.mkdir(parents=True, exist_ok=False)
            for index, (filename, content) in enumerate(files):
                storage_name = f"input-{index}"
                (job_dir / storage_name).write_bytes(content)
                inputs.append({"filename": filename, "storage_name": storage_name})

            job = {
                "id": job_id,
                "owner_id": int(owner_id),
                "mode": mode,
                "status": "queued",
                "message": "转换任务已排队",
                "created_at": _now(),
                "started_at": None,
                "finished_at": None,
                "filename": None,
                "error": None,
                "settings": dict(settings),
                "inputs": inputs,
            }
            with self._lock:
                self._write_locked(job)
                self._jobs[job_id] = job
            try:
                self._pool.submit(lambda: self._run(job_id))
            except QueueFullError:
                with self._lock:
                    self._jobs.pop(job_id, None)
                shutil.rmtree(job_dir, ignore_errors=True)
                raise
            return self.public(job)
        except Exception:
            if job_id not in self._jobs:
                shutil.rmtree(job_dir, ignore_errors=True)
            raise

    def _run(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            job["status"] = "running"
            job["message"] = "正在转换文件"
            job["started_at"] = _now()
            self._write_locked(job)
            snapshot = dict(job)

        try:
            inputs = [
                (item["filename"], (self._job_dir(job_id) / item["storage_name"]).read_bytes())
                for item in snapshot["inputs"]
            ]
            if snapshot["mode"] == "pdf-to-word":
                result = pdf_tools.pdf_to_word(inputs[0][1], snapshot["settings"])
                filename = pdf_tools.output_filename(inputs[0][0], "docx")
            elif snapshot["mode"] == "word-to-pdf":
                result = pdf_tools.word_to_pdf(inputs[0][1], inputs[0][0], snapshot["settings"])
                filename = pdf_tools.output_filename(inputs[0][0], "pdf")
            else:
                result = pdf_tools.images_to_pdf(inputs, snapshot["settings"], wait_for_slot=True)
                filename = pdf_tools.output_filename(inputs[0][0], "pdf") if len(inputs) == 1 else "图片合集.pdf"

            if len(result) > snapshot["settings"]["output_limit_bytes"]:
                limit_mb = snapshot["settings"]["output_limit_bytes"] // (1024 * 1024)
                raise pdf_tools.PdfToolError(f"转换后的文件超过 {limit_mb} MB。", 413)

            output = self._job_dir(job_id) / "result"
            temporary = self._job_dir(job_id) / "result.upload"
            temporary.write_bytes(result)
            os.replace(temporary, output)
            self._finish(job_id, "completed", "转换完成，可以下载文件。", filename=filename)
        except pdf_tools.PdfToolError as exc:
            self._finish(job_id, "failed", str(exc), error=str(exc))
        except Exception as exc:
            logger.exception("PDF 转换任务失败 job=%s mode=%s", job_id, snapshot["mode"])
            message = "转换失败，请检查文件或稍后重试。"
            self._finish(job_id, "failed", message, error=message)
        finally:
            with self._lock:
                job = self._jobs.get(job_id)
                if job:
                    self._remove_inputs(job)

    def _finish(self, job_id: str, status: str, message: str, *, filename: str | None = None, error: str | None = None) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            job.update({
                "status": status,
                "message": message,
                "filename": filename,
                "error": error,
                "finished_at": _now(),
            })
            self._write_locked(job)

    def get(self, job_id: str, owner_id: int) -> dict | None:
        self.cleanup_expired()
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or job.get("owner_id") != int(owner_id):
                return None
            return self.public(job)

    def result_path(self, job_id: str, owner_id: int) -> tuple[Path, str] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or job.get("owner_id") != int(owner_id) or job.get("status") != "completed":
                return None
            path = self._job_dir(job_id) / "result"
            if not path.is_file():
                return None
            return path, str(job.get("filename") or "converted.pdf")

    def public(self, job: dict) -> dict:
        return {
            "id": job["id"],
            "mode": job["mode"],
            "status": job["status"],
            "message": job["message"],
            "created_at": job["created_at"],
            "started_at": job.get("started_at"),
            "finished_at": job.get("finished_at"),
            "filename": job.get("filename"),
            "error": job.get("error"),
            "download_ready": job.get("status") == "completed",
        }


pdf_job_manager = PdfJobManager()
