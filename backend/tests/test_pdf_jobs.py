from __future__ import annotations

import time
import threading

from app.services import pdf_jobs
from app.services.taskpool import TaskPool


def test_pdf_job_returns_before_conversion_finishes_and_download_is_owner_scoped(tmp_path, monkeypatch):
    monkeypatch.setattr(pdf_jobs, "PDF_JOBS_DIR", tmp_path / "pdf-jobs")
    manager = pdf_jobs.PdfJobManager()
    manager._pool = TaskPool("pdf-job-test", 1, 4)
    entered = threading.Event()
    release = threading.Event()

    def convert(_content, _settings):
        entered.set()
        release.wait(timeout=5)
        return b"PK-test-docx"

    monkeypatch.setattr(pdf_jobs.pdf_tools, "pdf_to_word", convert)
    settings = pdf_jobs.pdf_tools.runtime_settings()
    try:
        job = manager.submit("pdf-to-word", 12, [("source.pdf", b"%PDF-test")], settings)
        assert job["status"] in {"queued", "running"}
        assert entered.wait(timeout=2)
        assert manager.get(job["id"], 13) is None
        assert manager.result_path(job["id"], 12) is None

        release.set()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            current = manager.get(job["id"], 12)
            if current and current["status"] == "completed":
                break
            time.sleep(0.02)

        assert current["status"] == "completed"
        path, filename = manager.result_path(job["id"], 12)
        assert filename == "source.docx"
        assert path.read_bytes() == b"PK-test-docx"
        assert not list((tmp_path / "pdf-jobs" / job["id"]).glob("input-*"))
    finally:
        release.set()


def test_pdf_job_records_conversion_errors_and_removes_input(tmp_path, monkeypatch):
    monkeypatch.setattr(pdf_jobs, "PDF_JOBS_DIR", tmp_path / "pdf-jobs")
    manager = pdf_jobs.PdfJobManager()

    def fail(_content, _settings):
        raise pdf_jobs.pdf_tools.PdfToolError("输入 PDF 无法读取。", 422)

    monkeypatch.setattr(pdf_jobs.pdf_tools, "pdf_to_word", fail)
    job = manager.submit("pdf-to-word", 12, [("source.pdf", b"%PDF-invalid")], pdf_jobs.pdf_tools.runtime_settings())
    deadline = time.monotonic() + 3
    current = manager.get(job["id"], 12)
    while current and current["status"] in {"queued", "running"} and time.monotonic() < deadline:
        time.sleep(0.02)
        current = manager.get(job["id"], 12)

    assert current["status"] == "failed"
    assert current["error"] == "输入 PDF 无法读取。"
    assert manager.result_path(job["id"], 12) is None
    assert not list((tmp_path / "pdf-jobs" / job["id"]).glob("input-*"))
