import json
from datetime import timedelta

import pytest

from app.database import ImageJob, SessionLocal, create_user
from app.services.auth import hash_password
from app.services import image_studio


def test_image_job_history_uses_stable_cursor_pages():
    user = create_user(
        "image_history_cursor_user",
        hash_password("ImageHistoryCursor12345"),
        status="approved",
    )
    base_time = image_studio.now()
    job_ids = [f"history-cursor-{index}" for index in range(5)]
    try:
        with SessionLocal.begin() as session:
            for index, job_id in enumerate(job_ids):
                session.add(ImageJob(
                    id=job_id,
                    owner_id=user["id"],
                    status="succeeded",
                    prompt=f"历史任务 {index}",
                    negative_prompt="",
                    params_json=json.dumps({"prompt": f"历史任务 {index}", "count": 1}),
                    provider="fake",
                    model="test-model",
                    requested_images=1,
                    created_at=base_time + timedelta(seconds=index),
                    updated_at=base_time + timedelta(seconds=index),
                ))

        first = image_studio.list_jobs(user["id"], limit=2)
        assert first["total"] == 5
        assert [item["id"] for item in first["items"]] == [job_ids[4], job_ids[3]]
        assert first["next_cursor"]

        second = image_studio.list_jobs(user["id"], limit=2, cursor=first["next_cursor"])
        assert [item["id"] for item in second["items"]] == [job_ids[2], job_ids[1]]
        assert second["next_cursor"]

        final = image_studio.list_jobs(user["id"], limit=2, cursor=second["next_cursor"])
        assert [item["id"] for item in final["items"]] == [job_ids[0]]
        assert final["next_cursor"] is None
        assert image_studio.list_jobs(user["id"], query="历史任务 0", limit=2)["total"] == 1

        with pytest.raises(image_studio.ImageStudioError) as error:
            image_studio.list_jobs(user["id"], cursor="invalid")
        assert error.value.code == "IMAGE_CURSOR_INVALID"
    finally:
        with SessionLocal.begin() as session:
            session.query(ImageJob).filter(ImageJob.id.in_(job_ids)).delete(synchronize_session=False)
