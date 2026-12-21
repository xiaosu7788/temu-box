import pytest

from app.database import ImageJobAttempt, ImageJobBatch, ImageJobOutput, SessionLocal, create_user
from app.services import image_studio
from app.services.auth import hash_password


def test_active_limit_and_batch_scheduling_work_without_daily_job_cap(monkeypatch):
    user = create_user("image_quota_user", hash_password("ImageQuotaUser12345"), status="approved")
    channel = image_studio.save_channel({"name": "额度 Fake 渠道", "provider": "fake", "model": "quota-model", "priority": 0})
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    monkeypatch.setattr(image_studio, "IMAGE_ACTIVE_JOB_LIMIT", 1)
    batch_id = None
    job_ids = []
    try:
        first_job = image_studio.create_job(user["id"], {"prompt": "占用唯一并发名额"})
        job_ids.append(first_job["id"])

        with pytest.raises(image_studio.ImageStudioError) as active_error:
            image_studio.create_job(user["id"], {"prompt": "并发数超限"})
        assert active_error.value.code == "IMAGE_CONCURRENCY_LIMIT"

        batch = image_studio.create_batch(user["id"], {"prompts": ["批次提示词一", "批次提示词二"]})
        batch_id = batch["id"]
        assert batch["created_jobs"] == 0
        assert batch["next_index"] == 0
        current_usage = image_studio.usage(user["id"])
        assert current_usage["daily_used"] == 1
        assert current_usage["daily_limit"] is None
        assert current_usage["active_jobs"] == 1

        cancelled = image_studio.cancel_job(first_job["id"], user["id"])
        assert cancelled["status"] == "cancelled"
        resumed = image_studio.get_batch(batch_id, user["id"])
        assert resumed["created_jobs"] == 1
        assert resumed["next_index"] == 1
        job_ids.extend(job["id"] for job in resumed["jobs"])

        with pytest.raises(image_studio.ImageStudioError) as active_error:
            image_studio.create_job(user["id"], {"prompt": "仍受并发上限限制"})
        assert active_error.value.code == "IMAGE_CONCURRENCY_LIMIT"

        cancelled_batch = image_studio.control_batch(batch_id, user["id"], "cancel")
        assert cancelled_batch["status"] == "cancelled"

        # 超过旧规则的 20 个单日任务也应继续允许提交。
        for index in range(21):
            job = image_studio.create_job(user["id"], {"prompt": f"无限额验证 {index}"})
            job_ids.append(job["id"])
            image_studio.cancel_job(job["id"], user["id"])
        final_usage = image_studio.usage(user["id"])
        assert final_usage["daily_used"] == 23
        assert final_usage["daily_limit"] is None
    finally:
        if batch_id:
            image_studio.control_batch(batch_id, user["id"], "cancel")
            current_batch = image_studio.get_batch(batch_id, user["id"])
            if current_batch:
                job_ids.extend(job["id"] for job in current_batch["jobs"])
        for job_id in set(job_ids):
            image_studio.delete_job(job_id, user["id"])
        with SessionLocal.begin() as session:
            if job_ids:
                session.query(ImageJobOutput).filter(ImageJobOutput.job_id.in_(set(job_ids))).delete(synchronize_session=False)
                session.query(ImageJobAttempt).filter(ImageJobAttempt.job_id.in_(set(job_ids))).delete(synchronize_session=False)
            if batch_id:
                row = session.get(ImageJobBatch, batch_id)
                if row:
                    session.delete(row)
        image_studio.delete_channel(channel["id"])


def test_result_storage_quota_is_checked_when_saving_outputs(monkeypatch):
    user = create_user("image_storage_quota_user", hash_password("ImageStorageQuota12345"), status="approved")
    channel = image_studio.save_channel({"name": "存储额度 Fake 渠道", "provider": "fake", "model": "storage-quota-model", "priority": 0})
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    monkeypatch.setattr(image_studio, "IMAGE_MAX_STORAGE_BYTES_PER_USER", 1)
    job_id = None
    try:
        job = image_studio.create_job(user["id"], {"prompt": "结果超出存储额度"})
        job_id = job["id"]
        image_studio._run_job(job_id)
        result = image_studio.get_job(job_id, user["id"])
        assert result["status"] == "failed"
        assert result["error_code"] == "IMAGE_STORAGE_QUOTA"
        assert result["outputs"][0]["status"] == "failed"
        assert result["assets"] == []
    finally:
        if job_id:
            image_studio.delete_job(job_id, user["id"])
            with SessionLocal.begin() as session:
                session.query(ImageJobOutput).filter(ImageJobOutput.job_id == job_id).delete(synchronize_session=False)
                session.query(ImageJobAttempt).filter(ImageJobAttempt.job_id == job_id).delete(synchronize_session=False)
        image_studio.delete_channel(channel["id"])
