import base64
import json
import time

import pytest

from app.database import ImageChannel, ImageJob, ImageJobAttempt, ImageJobBatch, ImageJobOutput, SessionLocal, create_user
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


def test_image_batch_advances_and_records_attempts_and_outputs(monkeypatch):
    user = create_user("image_batch_user", hash_password("ImageBatchUser12345"), status="approved")
    channel = image_studio.save_channel({"name": "批次 Fake 渠道", "provider": "fake", "model": "batch-model", "priority": 1})
    monkeypatch.setattr(image_studio, "_wake_job", lambda _job_id: None)
    batch_id = None
    job_ids = []
    try:
        batch = image_studio.create_batch(
            user["id"],
            {
                "prompts": ["第一张提示词", "第二条提示词"],
                "prompt_counts": [2, 1],
                "size": "1:1",
                "output_format": "png",
            },
            request_key="image-batch-round-trip",
        )
        batch_id = batch["id"]
        assert batch["status"] == "active"
        assert batch["created_jobs"] == 1
        first_job = batch["jobs"][0]
        job_ids.append(first_job["id"])
        assert first_job["requested_images"] == 2
        assert [item["status"] for item in first_job["outputs"]] == ["pending", "pending"]

        image_studio._run_job(first_job["id"])
        batch = image_studio.get_batch(batch_id, user["id"])
        assert batch["status"] == "active"
        assert batch["created_jobs"] == 2
        assert batch["completed_jobs"] == 1
        second_job = next(job for job in batch["jobs"] if job["id"] != first_job["id"])
        job_ids.append(second_job["id"])
        assert second_job["prompt"] == "第二条提示词"
        assert second_job["requested_images"] == 1

        image_studio._run_job(second_job["id"])
        batch = image_studio.get_batch(batch_id, user["id"])
        assert batch["status"] == "completed"
        assert batch["completed_jobs"] == 2
        assert {job["status"] for job in batch["jobs"]} == {"succeeded"}
        assert all(output["status"] == "succeeded" for job in batch["jobs"] for output in job["outputs"])
        assert image_studio.get_batch(batch_id, user["id"] + 1) is None
        with SessionLocal() as session:
            assert session.query(ImageJobAttempt).filter(ImageJobAttempt.job_id.in_(job_ids)).count() == 2
            assert session.query(ImageJobOutput).filter(ImageJobOutput.job_id.in_(job_ids), ImageJobOutput.status == "succeeded").count() == 3
    finally:
        for job_id in job_ids:
            image_studio.delete_job(job_id, user["id"])
        if batch_id:
            with SessionLocal.begin() as session:
                session.query(ImageJobOutput).filter(ImageJobOutput.job_id.in_(job_ids)).delete(synchronize_session=False)
                session.query(ImageJobAttempt).filter(ImageJobAttempt.job_id.in_(job_ids)).delete(synchronize_session=False)
                batch_row = session.get(ImageJobBatch, batch_id)
                if batch_row:
                    session.delete(batch_row)
        image_studio.delete_channel(channel["id"])


def test_image_batch_pause_resume_and_cancel(monkeypatch):
    user = create_user("image_batch_control_user", hash_password("ImageBatchControl12345"), status="approved")
    channel = image_studio.save_channel({"name": "批次控制 Fake 渠道", "provider": "fake", "model": "batch-control-model", "priority": 1})
    monkeypatch.setattr(image_studio, "_wake_job", lambda _job_id: None)
    batch_id = None
    job_ids = []
    try:
        batch = image_studio.create_batch(user["id"], {"prompts": ["当前任务", "后续任务"]})
        batch_id = batch["id"]
        first_job = batch["jobs"][0]
        job_ids.append(first_job["id"])
        assert image_studio.control_batch(batch_id, user["id"], "pause")["status"] == "paused"
        resumed_while_running = image_studio.control_batch(batch_id, user["id"], "resume")
        assert resumed_while_running["created_jobs"] == 1
        assert len(resumed_while_running["jobs"]) == 1
        assert image_studio.control_batch(batch_id, user["id"], "pause")["status"] == "paused"
        image_studio._run_job(first_job["id"])
        paused = image_studio.get_batch(batch_id, user["id"])
        assert paused["status"] == "paused"
        assert paused["completed_jobs"] == 1

        resumed = image_studio.control_batch(batch_id, user["id"], "resume")
        assert resumed["status"] == "active"
        second_job = next(job for job in resumed["jobs"] if job["id"] != first_job["id"])
        job_ids.append(second_job["id"])
        cancelled = image_studio.control_batch(batch_id, user["id"], "cancel")
        assert cancelled["status"] == "cancelled"
        assert cancelled["completed_jobs"] == 1
        cancelled_job = next(job for job in cancelled["jobs"] if job["id"] == second_job["id"])
        assert cancelled_job["status"] == "cancelled"
        assert cancelled_job["outputs"][0]["status"] == "cancelled"
        with SessionLocal() as session:
            assert session.query(ImageJobAttempt).filter(ImageJobAttempt.job_id == second_job["id"]).count() == 0
    finally:
        for job_id in job_ids:
            image_studio.delete_job(job_id, user["id"])
        if batch_id:
            with SessionLocal.begin() as session:
                session.query(ImageJobOutput).filter(ImageJobOutput.job_id.in_(job_ids)).delete(synchronize_session=False)
                session.query(ImageJobAttempt).filter(ImageJobAttempt.job_id.in_(job_ids)).delete(synchronize_session=False)
                batch_row = session.get(ImageJobBatch, batch_id)
                if batch_row:
                    session.delete(batch_row)
        image_studio.delete_channel(channel["id"])


def test_image_job_keeps_partial_output_slots_aligned(monkeypatch):
    user = create_user("image_partial_output_user", hash_password("ImagePartialOutput12345"), status="approved")
    channel = image_studio.save_channel({
        "name": "部分结果测试渠道",
        "provider": "openai-compatible",
        "base_url": "https://image-provider.invalid/v1",
        "model": "partial-output-model",
        "priority": 1,
    })
    monkeypatch.setattr(
        image_studio,
        "_openai_outputs",
        lambda _channel, _params, _references=None, _mask=None: [None, ("image/png", image_studio._fake_png(1024, 1024, "第二张成功", 1))],
    )
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    job_id = None
    try:
        job = image_studio.create_job(user["id"], {"prompt": "两张图", "count": 2})
        job_id = job["id"]
        image_studio._run_job(job_id)
        result = image_studio.get_job(job_id, user["id"])
        assert result["status"] == "succeeded"
        assert [output["status"] for output in result["outputs"]] == ["failed", "succeeded"]
        assert result["assets"][0]["sort_order"] == 1
    finally:
        if job_id:
            image_studio.delete_job(job_id, user["id"])
            with SessionLocal.begin() as session:
                session.query(ImageJobOutput).filter(ImageJobOutput.job_id == job_id).delete(synchronize_session=False)
                session.query(ImageJobAttempt).filter(ImageJobAttempt.job_id == job_id).delete(synchronize_session=False)
        image_studio.delete_channel(channel["id"])


def test_reference_images_are_loaded_for_owner_and_sent_as_multipart(monkeypatch):
    user = create_user("image_reference_owner", hash_password("ImageReferenceOwner12345"), status="approved")
    other_user = create_user("image_reference_other", hash_password("ImageReferenceOther12345"), status="approved")
    channel = image_studio.save_channel({
        "name": "参考图测试渠道",
        "provider": "openai-compatible",
        "base_url": "https://images.example.test/v1",
        "model": "reference-model",
        "priority": 1,
    })
    reference_bytes = image_studio._fake_png(2, 2, "reference", 1)
    reference = image_studio.upload_reference(user["id"], reference_bytes, "reference.png", "image/png")
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    seen = {}

    def provider_request(_channel, _params, references, mask):
        seen["references"] = references
        seen["mask"] = mask
        return [("image/png", image_studio._fake_png(2, 2, "result", 1))]

    monkeypatch.setattr(image_studio, "_openai_outputs", provider_request)
    first_job_id = None
    other_job_id = None
    try:
        job = image_studio.create_job(user["id"], {"prompt": "用参考图编辑", "references": [reference["id"]]})
        first_job_id = job["id"]
        image_studio._run_job(first_job_id)
        assert seen["references"][0]["bytes"] == reference_bytes
        assert seen["references"][0]["mime"] == "image/png"
        assert seen["mask"] is None
        assert image_studio.get_job(first_job_id, user["id"])["status"] == "succeeded"

        other_job = image_studio.create_job(other_user["id"], {"prompt": "尝试引用其他用户图片", "references": [reference["id"]]})
        other_job_id = other_job["id"]
        image_studio._run_job(other_job_id)
        result = image_studio.get_job(other_job_id, other_user["id"])
        assert result["status"] == "failed"
        assert result["error_code"] == "IMAGE_REFERENCE_INVALID"
    finally:
        for job_id, owner_id in ((first_job_id, user["id"]), (other_job_id, other_user["id"])):
            if job_id:
                image_studio.delete_job(job_id, owner_id)
        image_studio.delete_channel(channel["id"])


def test_openai_reference_request_uses_edit_multipart(monkeypatch):
    png = image_studio._fake_png(2, 2, "reference", 1)
    upstream_image = base64.b64encode(png).decode("ascii")
    seen = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _limit):
            return json.dumps({"data": [{"b64_json": upstream_image}]}).encode()

    class FakeOpener:
        def open(self, request, timeout):
            seen["request"] = request
            seen["timeout"] = timeout
            return FakeResponse()

    monkeypatch.setattr(image_studio.urllib.request, "build_opener", lambda *_handlers: FakeOpener())
    channel = ImageChannel(base_url="https://images.example.test/v1", model="channel-model")
    result = image_studio._openai_outputs(
        channel,
        {"model": "selected-model", "prompt": "编辑产品图", "count": 1, "size": "1:1", "quality": "high", "output_format": "png"},
        [{"bytes": png, "mime": "image/png", "filename": "ignored-client-name.png"}],
    )

    request = seen["request"]
    content_type = request.get_header("Content-type")
    body = request.data
    assert request.full_url == "https://images.example.test/v1/images/edits"
    assert content_type.startswith("multipart/form-data; boundary=")
    assert b'name="image[]"; filename="reference-1.png"' in body
    assert b'name="model"\r\n\r\nselected-model' in body
    assert png in body
    assert result == [("image/png", png)]


def test_openai_partial_results_are_topped_up_within_request_budget(monkeypatch):
    png = image_studio._fake_png(2, 2, "partial top-up", 1)
    encoded = base64.b64encode(png).decode("ascii")
    request_counts = []

    class FakeResponse:
        def __init__(self, result):
            self.result = result

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _limit):
            return json.dumps({"data": self.result}).encode()

    class FakeOpener:
        def open(self, request, timeout):
            request_counts.append(json.loads(request.data.decode())["n"])
            response_data = [[{"b64_json": encoded}], [{"b64_json": encoded}], []][len(request_counts) - 1]
            return FakeResponse(response_data)

    monkeypatch.setattr(image_studio.urllib.request, "build_opener", lambda *_handlers: FakeOpener())
    result = image_studio._openai_outputs(
        ImageChannel(base_url="https://images.example.test/v1", model="top-up-model"),
        {"prompt": "三张结果", "count": 3, "size": "1:1", "quality": "auto", "output_format": "png"},
    )

    assert request_counts == [3, 1, 1]
    assert [output is not None for output in result] == [True, True, False]


def test_image_result_download_pins_public_ip_and_blocks_private_redirects():
    png = b"\x89PNG\r\n\x1a\n"
    addresses = []

    class FakeResponse:
        def __init__(self, status=200, location=None):
            self.status = status
            self.location = location

        def getheader(self, name):
            return self.location if name == "Location" else None

        def read(self, _limit):
            return png

        def close(self):
            pass

    class FakeConnection:
        def __init__(self, host, port, address, _timeout, response=None):
            addresses.append((host, port, address))
            self.response = response or FakeResponse()

        def request(self, *_args, **_kwargs):
            pass

        def getresponse(self):
            return self.response

        def close(self):
            pass

    def resolver(host, port, **_kwargs):
        address = "127.0.0.1" if host == "127.0.0.1" else "8.8.8.8"
        return [(2, 1, 6, "", (address, port))]

    mime, content = image_studio._download_result_url(
        "https://images.example.test/result.png",
        resolver=resolver,
        connection_factory=FakeConnection,
    )
    assert (mime, content) == ("image/png", png)
    assert addresses == [("images.example.test", 443, "8.8.8.8")]

    addresses.clear()

    def redirect_connection(host, port, address, timeout):
        response = FakeResponse(302, "https://127.0.0.1/private.png")
        return FakeConnection(host, port, address, timeout, response)

    with pytest.raises(image_studio.ImageStudioError) as error:
        image_studio._download_result_url(
            "https://images.example.test/redirect.png",
            resolver=resolver,
            connection_factory=redirect_connection,
        )
    assert error.value.code == "IMAGE_RESULT_URL_UNSAFE"
    assert addresses == [("images.example.test", 443, "8.8.8.8")]
