import time

import json

from app.database import ImageJob, SessionLocal, create_user
from app.services.auth import hash_password
from app.services import image_queue, image_studio


def test_image_request_validation():
    try:
        image_studio.normalize_request({})
    except image_studio.ImageStudioError as exc:
        assert exc.code == "IMAGE_PROMPT_REQUIRED"
    else:
        raise AssertionError("空提示词必须被拒绝")

    payload = image_studio.normalize_request(
        {"prompt": "一张蓝色产品图", "size": "1:1", "quality": "high", "output_format": "png", "count": 2}
    )
    assert payload["count"] == 2
    assert payload["size"] == "1:1"


def test_fake_image_job_round_trip():
    user = create_user(
        "image_round_trip_user",
        hash_password("ImageRoundTrip12345"),
        status="approved",
    )
    channel = image_studio.save_channel(
        {"name": "测试 Fake 渠道", "provider": "fake", "model": "test-model", "priority": 1}
    )
    try:
        job = image_studio.create_job(
            user["id"],
            {"prompt": "测试任务", "size": "1:1", "output_format": "png", "count": 2},
        )
        for _ in range(30):
            current = image_studio.get_job(job["id"], user["id"])
            if current and current["status"] in {"succeeded", "failed"}:
                break
            time.sleep(0.05)
        assert current is not None
        assert current["status"] == "succeeded"
        assert len(current["assets"]) == 2
    finally:
        image_studio.delete_job(job["id"], user["id"]) if "job" in locals() else None
        image_studio.delete_channel(channel["id"])


def test_worker_claims_and_runs_a_persisted_job():
    user = create_user("image_worker_claim_user", hash_password("ImageWorkerClaim12345"), status="approved")
    channel = image_studio.save_channel({"name": "Worker Fake 渠道", "provider": "fake", "model": "worker-model", "priority": 1})
    job_id = "worker-claim-test"
    try:
        with SessionLocal.begin() as session:
            session.add(ImageJob(
                id=job_id,
                owner_id=user["id"],
                request_key="worker-claim-key",
                prompt="Worker 持久化任务",
                negative_prompt="",
                params_json=json.dumps({"prompt": "Worker 持久化任务", "size": "1:1", "quality": "auto", "output_format": "png", "count": 1}),
                provider="fake",
                channel_id=channel["id"],
                model="worker-model",
                requested_images=1,
                status="queued",
            ))
        claimed = image_queue.claim(job_id)
        assert claimed is not None
        image_studio._run_job(job_id, claimed=True)
        current = image_studio.get_job(job_id, user["id"])
        assert current is not None
        assert current["status"] == "succeeded"
        assert len(current["assets"]) == 1
    finally:
        image_studio.delete_job(job_id, user["id"])
        image_studio.delete_channel(channel["id"])
