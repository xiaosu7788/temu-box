import time

from app.database import create_user
from app.services.auth import hash_password
from app.services import image_studio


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
