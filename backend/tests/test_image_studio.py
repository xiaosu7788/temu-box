import base64
import io
import json
import time
import uuid
from datetime import timedelta

import pytest

from app.database import ImageChannel, ImageJob, ImageJobAttempt, ImageJobBatch, ImageJobOutput, ImageLogicalModel, SessionLocal, create_user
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
    assert image_studio.normalize_request({"prompt": "横向图片", "size": "4:3"})["size"] == "4:3"
    assert image_studio.normalize_request({"prompt": "竖向图片", "size": "3:4"})["size"] == "3:4"


def test_image_channels_keep_model_catalog_and_route_selected_model(monkeypatch):
    user = create_user("image_channel_models_user", hash_password("ImageChannelModels12345"), status="approved")
    primary = image_studio.save_channel({
        "name": "主渠道",
        "provider": "fake",
        "model": "model-a",
        "models": ["model-a", "model-a-2"],
        "priority": 1,
    })
    secondary = image_studio.save_channel({
        "name": "备用渠道",
        "provider": "fake",
        "model": "model-b",
        "models": ["model-b"],
        "priority": 2,
    })
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    job = None
    try:
        assert primary["models"] == ["model-a", "model-a-2"]
        assert secondary["models"] == ["model-b"]
        assert image_studio.availability()["models"][:3] == ["model-a", "model-a-2", "model-b"]

        job = image_studio.create_job(user["id"], {"prompt": "使用第二渠道", "model": "model-b"})
        assert job["channel_id"] == secondary["id"]
        assert job["model"] == "model-b"

        try:
            image_studio.create_job(user["id"], {"prompt": "未知模型", "model": "missing-model"})
        except image_studio.ImageStudioError as exc:
            assert exc.code == "IMAGE_MODEL_UNAVAILABLE"
        else:
            raise AssertionError("未绑定的模型必须拒绝提交")
    finally:
        if job:
            image_studio.delete_job(job["id"], user["id"])
        image_studio.delete_channel(secondary["id"])
        image_studio.delete_channel(primary["id"])


def test_channel_config_saves_protocol_auth_cost_and_model_routes():
    channel = image_studio.save_channel({
        "name": "兼容路由配置",
        "provider": "openai-compatible",
        "protocol": "compatible",
        "auth_mode": "custom",
        "auth_header": "X-Token",
        "auth_prefix": "Token",
        "base_url": "https://images.example.test/v1",
        "model": "route-a",
        "models": ["route-a", "route-b"],
        "create_path": "images/create",
        "edit_path": "images/edit",
        "query_path": "tasks/:task_id",
        "cost_per_image_cents": 17,
        "cost_currency": "eur",
        "model_routes": [{
            "model": "route-b",
            "api_format": "compatible",
            "create_path": "v2/generate",
            "result_field": "output.images[*].url",
            "supports_reference_image": False,
        }],
    })
    try:
        assert channel["protocol"] == "compatible"
        assert channel["auth_mode"] == "custom"
        assert channel["auth_header"] == "X-Token"
        assert channel["query_path"] == "tasks/:task_id"
        assert channel["cost_per_image_cents"] == 17
        assert channel["cost_currency"] == "EUR"
        assert channel["model_routes"][0]["create_path"] == "v2/generate"

        updated = image_studio.save_channel({
            "name": "兼容路由配置已更新",
            "provider": "openai-compatible",
            "protocol": "compatible",
            "base_url": "https://images.example.test/v1",
        }, channel["id"])
        assert updated["cost_per_image_cents"] == 17
        assert updated["cost_currency"] == "EUR"
        assert updated["model_routes"][0]["model"] == "route-b"
    finally:
        image_studio.delete_channel(channel["id"])


def test_image_channel_model_discovery_uses_pinned_https_and_extracts_models(monkeypatch):
    seen = {}

    class FakeResponse:
        status = 200

        def read(self, _limit):
            return json.dumps({"data": [{"id": "image-model-a"}, {"id": "image-model-b"}]}).encode()

    class FakeConnection:
        def __init__(self, host, port, address, timeout):
            seen["connection"] = (host, port, address, timeout)

        def request(self, method, target, headers):
            seen["request"] = (method, target, headers)

        def getresponse(self):
            return FakeResponse()

        def close(self):
            pass

    monkeypatch.setattr(image_studio, "_public_addresses", lambda host, port: ["93.184.216.34"])
    monkeypatch.setattr(image_studio, "_PinnedHTTPSConnection", FakeConnection)

    result = image_studio.discover_channel_models("https://images.example.test/v1", "secret-key")
    assert result["models"] == ["image-model-a", "image-model-b"]
    assert result["endpoint"] == "/v1/models"
    assert seen["connection"] == ("images.example.test", 443, "93.184.216.34", 15)
    assert seen["request"][0:2] == ("GET", "/v1/models")
    assert seen["request"][2]["Authorization"] == "Bearer secret-key"


def test_image_channel_model_discovery_rejects_non_public_scheme_before_connecting(monkeypatch):
    monkeypatch.setattr(image_studio, "_PinnedHTTPSConnection", lambda *_args: pytest.fail("不得访问") )
    try:
        image_studio.discover_channel_models("http://127.0.0.1:7860", "")
    except image_studio.ImageStudioError as exc:
        assert exc.code == "IMAGE_CHANNEL_URL_INVALID"
    else:
        raise AssertionError("非 HTTPS 模型探测 URL 必须被拒绝")


def test_stable_diffusion_model_discovery_supports_pinned_local_http(monkeypatch):
    seen = {}

    class FakeResponse:
        status = 200

        def read(self, _limit):
            return json.dumps([{"title": "sdxl-base"}, {"title": "sdxl-refiner"}]).encode()

    class FakeConnection:
        def __init__(self, host, port, address, timeout):
            seen["connection"] = (host, port, address, timeout)

        def request(self, method, target, headers):
            seen["request"] = (method, target, headers)

        def getresponse(self):
            return FakeResponse()

        def close(self):
            pass

    monkeypatch.setattr(image_studio, "_resolved_addresses", lambda host, port: ["127.0.0.1"])
    monkeypatch.setattr(image_studio, "_PinnedHTTPConnection", FakeConnection)
    result = image_studio.discover_channel_models("http://127.0.0.1:7860", protocol="stable-diffusion", auth_mode="none")
    assert result["models"] == ["sdxl-base", "sdxl-refiner"]
    assert seen["connection"] == ("127.0.0.1", 7860, "127.0.0.1", 15)
    assert seen["request"][:2] == ("GET", "/sdapi/v1/sd-models")


def test_model_level_route_applies_custom_json_template_and_result_field(monkeypatch):
    png = image_studio._fake_png(2, 2, "route", 1)
    encoded = base64.b64encode(png).decode("ascii")
    seen = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _limit):
            return json.dumps({"result": {"images": [{"b64_json": encoded}]}}).encode()

    class FakeOpener:
        def open(self, request, timeout):
            seen["request"] = request
            return FakeResponse()

    monkeypatch.setattr(image_studio.urllib.request, "build_opener", lambda *_handlers: FakeOpener())
    channel = ImageChannel(base_url="https://images.example.test/v1", model="route-model")
    channel.model_routes_json = json.dumps([{
        "model": "route-model",
        "api_format": "compatible",
        "create_path": "custom/generate",
        "result_field": "result.images[*].b64_json",
        "request_template": '{"model":"{{model}}","prompt":"{{prompt}}","n":{{count}},"image_urls":{{image_urls}}}',
        "supports_reference_image": True,
    }])

    result = image_studio._openai_outputs(
        channel,
        {"model": "route-model", "prompt": "自定义模板", "count": 1, "size": "1:1", "quality": "auto", "output_format": "png"},
    )

    request = seen["request"]
    assert request.full_url == "https://images.example.test/v1/custom/generate"
    body = json.loads(request.data.decode())
    assert body == {"model": "route-model", "prompt": "自定义模板", "n": 1, "image_urls": []}
    assert result == [("image/png", png)]


def test_model_level_route_rejects_unsupported_reference_images():
    channel = ImageChannel(base_url="https://images.example.test/v1", model="route-model")
    channel.model_routes_json = json.dumps([{"model": "route-model", "supports_reference_image": False}])
    try:
        image_studio._openai_outputs(
            channel,
            {"model": "route-model", "prompt": "禁止参考图", "count": 1, "size": "1:1", "quality": "auto", "output_format": "png"},
            [{"mime": "image/png", "bytes": b"fake"}],
        )
    except image_studio.ImageStudioError as exc:
        assert exc.code == "IMAGE_REFERENCE_UNSUPPORTED"
    else:
        raise AssertionError("不支持参考图的路由必须拒绝图生图请求")


def test_image_channel_probe_persists_status_and_syncs_model_catalog(monkeypatch):
    channel = image_studio.save_channel({
        "name": "探测状态渠道",
        "provider": "openai-compatible",
        "base_url": "https://images.example.test/v1",
        "auth_mode": "none",
        "model": "old-model",
        "models": ["old-model"],
    })
    try:
        monkeypatch.setattr(image_studio, "discover_channel_models", lambda *_args: {
            "models": ["new-model", "second-model"],
            "count": 2,
            "endpoint": "/v1/models",
        })
        result = image_studio.probe_channel_models(channel["id"], sync_models=True)
        assert result["ok"] is True
        assert result["channel"]["model"] == "new-model"
        assert result["channel"]["models"] == ["new-model", "second-model"]
        assert result["channel"]["last_probe_ok"] is True

        def fail_probe(*_args):
            raise image_studio.ImageStudioError("模型目录不可达。", "IMAGE_MODEL_DISCOVERY_FAILED")

        monkeypatch.setattr(image_studio, "discover_channel_models", fail_probe)
        failed = image_studio.probe_channel_models(channel["id"])
        assert failed["ok"] is False
        assert "仍可用于生图" in failed["message"]
        assert failed["channel"]["health_status"] == "healthy"
        assert failed["channel"]["consecutive_failures"] == 0
        assert failed["channel"]["last_probe_ok"] is False
        assert failed["channel"]["models"] == ["new-model", "second-model"]
    finally:
        image_studio.delete_channel(channel["id"])


def test_fake_channel_probe_is_local_and_does_not_call_model_directory(monkeypatch):
    channel = image_studio.save_channel({
        "name": "本地模拟探测渠道",
        "provider": "fake",
        "model": "fake-probe-model",
        "models": ["fake-probe-model", "fake-probe-model-2"],
    })
    try:
        monkeypatch.setattr(
            image_studio,
            "discover_channel_models",
            lambda *_args: pytest.fail("本地模拟渠道不应探测远端模型目录"),
        )
        result = image_studio.probe_channel_models(channel["id"], sync_models=True)
        assert result["ok"] is True
        assert result["channel"]["health_status"] == "healthy"
        assert result["channel"]["last_probe_ok"] is True
        assert result["channel"]["models"] == ["fake-probe-model", "fake-probe-model-2"]
    finally:
        image_studio.delete_channel(channel["id"])


def test_degraded_channel_remains_configured_and_available():
    channel = image_studio.save_channel({
        "name": "降级但仍可用渠道",
        "provider": "fake",
        "model": "degraded-model",
        "models": ["degraded-model"],
    })
    try:
        with SessionLocal.begin() as session:
            row = session.get(ImageChannel, channel["id"])
            row.health_status = "degraded"
            row.consecutive_failures = 1
        state = image_studio.availability()
        assert state["configured"] is True
        assert state["available"] is True
        assert "degraded-model" in state["models"]
        assert any(item["id"] == "degraded-model" for item in state["logical_models"])
    finally:
        image_studio.delete_channel(channel["id"])


def test_image_basic_settings_round_trip_and_validation():
    channel = image_studio.save_channel({
        "name": "基础配置测试渠道",
        "provider": "fake",
        "model": "settings-model",
        "models": ["settings-model"],
    })
    try:
        saved = image_studio.save_image_studio_settings({
            "default_model_id": "settings-model",
            "default_size": "16:9",
            "default_count": 3,
            "default_quality": "high",
            "default_output_format": "webp",
            "default_negative_prompt": "模糊，畸变",
            "image_retention_enabled": True,
            "image_retention_days": 45,
        })
        assert saved["default_model_id"] == "settings-model"
        assert saved["default_size"] == "16:9"
        assert saved["default_count"] == 3
        assert saved["image_retention_enabled"] is True
        assert saved["image_retention_days"] == 45
        assert image_studio.image_studio_settings() == saved
        state = image_studio.availability()
        assert state["default_model_id"] == "settings-model"
        assert state["defaults"] == saved

        with pytest.raises(image_studio.ImageStudioError) as count_error:
            image_studio.save_image_studio_settings({**saved, "default_count": 5})
        assert count_error.value.code == "IMAGE_SETTINGS_COUNT_INVALID"
        with pytest.raises(image_studio.ImageStudioError) as model_error:
            image_studio.save_image_studio_settings({**saved, "default_model_id": "missing-model"})
        assert model_error.value.code == "IMAGE_SETTINGS_MODEL_INVALID"
        with pytest.raises(image_studio.ImageStudioError) as retention_error:
            image_studio.save_image_studio_settings({**saved, "image_retention_days": 0})
        assert retention_error.value.code == "IMAGE_SETTINGS_RETENTION_INVALID"
    finally:
        image_studio.save_image_studio_settings(dict(image_studio.DEFAULT_IMAGE_STUDIO_SETTINGS))
        image_studio.delete_channel(channel["id"])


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
        assert batch["created_jobs"] == 2
        first_job = batch["jobs"][0]
        second_job = batch["jobs"][1]
        job_ids.extend((first_job["id"], second_job["id"]))
        assert first_job["requested_images"] == 2
        assert second_job["prompt"] == "第二条提示词"
        assert second_job["requested_images"] == 1
        assert [item["status"] for item in first_job["outputs"]] == ["pending", "pending"]

        image_studio._run_job(first_job["id"])
        batch = image_studio.get_batch(batch_id, user["id"])
        assert batch["status"] == "active"
        assert batch["created_jobs"] == 2
        assert batch["completed_jobs"] == 1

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
        second_job = batch["jobs"][1]
        job_ids.extend((first_job["id"], second_job["id"]))
        assert image_studio.control_batch(batch_id, user["id"], "pause")["status"] == "paused"
        resumed_while_running = image_studio.control_batch(batch_id, user["id"], "resume")
        assert resumed_while_running["created_jobs"] == 2
        assert len(resumed_while_running["jobs"]) == 2
        assert image_studio.control_batch(batch_id, user["id"], "pause")["status"] == "paused"
        image_studio._run_job(first_job["id"])
        paused = image_studio.get_batch(batch_id, user["id"])
        assert paused["status"] == "paused"
        assert paused["completed_jobs"] == 1

        resumed = image_studio.control_batch(batch_id, user["id"], "resume")
        assert resumed["status"] == "active"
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


def test_image_batch_fills_available_concurrency_slots(monkeypatch):
    user = create_user("image_batch_slots_user", hash_password("ImageBatchSlots12345"), status="approved")
    channel = image_studio.save_channel({"name": "批次并发槽位渠道", "provider": "fake", "model": "batch-slots-model", "priority": 1})
    monkeypatch.setattr(image_studio, "_wake_job", lambda _job_id: None)
    batch_id = None
    job_ids = []
    try:
        batch = image_studio.create_batch(user["id"], {"prompts": ["第一条", "第二条", "第三条"]})
        batch_id = batch["id"]
        assert batch["created_jobs"] == 2
        assert len(batch["jobs"]) == 2
        job_ids.extend(job["id"] for job in batch["jobs"])

        image_studio._run_job(job_ids[0])
        current = image_studio.get_batch(batch_id, user["id"])
        assert current["created_jobs"] == 3
        assert current["completed_jobs"] == 1
        job_ids.extend(job["id"] for job in current["jobs"] if job["id"] not in job_ids)
        for job_id in job_ids[1:]:
            image_studio._run_job(job_id)
        finished = image_studio.get_batch(batch_id, user["id"])
        assert finished["status"] == "completed"
        assert finished["completed_jobs"] == 3
        assert sum(len(job["assets"]) for job in finished["jobs"]) == 3
    finally:
        for job_id in set(job_ids):
            image_studio.delete_job(job_id, user["id"])
        if batch_id:
            with SessionLocal.begin() as session:
                if job_ids:
                    session.query(ImageJobOutput).filter(ImageJobOutput.job_id.in_(set(job_ids))).delete(synchronize_session=False)
                    session.query(ImageJobAttempt).filter(ImageJobAttempt.job_id.in_(set(job_ids))).delete(synchronize_session=False)
                row = session.get(ImageJobBatch, batch_id)
                if row:
                    session.delete(row)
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


def test_partial_image_job_retries_only_failed_outputs(monkeypatch):
    user = create_user("image_partial_retry_user", hash_password("ImagePartialRetry12345"), status="approved")
    channel = image_studio.save_channel({
        "name": "部分失败重试测试渠道",
        "provider": "openai-compatible",
        "base_url": "https://image-provider.invalid/v1",
        "model": "partial-retry-model",
        "priority": 1,
    })
    image_bytes = image_studio._fake_png(4, 4, "部分重试结果", 1)
    calls = 0

    def provider_request(_channel, _params, _references=None, _mask=None):
        nonlocal calls
        calls += 1
        return [None, ("image/png", image_bytes)] if calls == 1 else [("image/png", image_bytes)]

    monkeypatch.setattr(image_studio, "_openai_outputs", provider_request)
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    source_id = None
    retry_id = None
    try:
        source = image_studio.create_job(user["id"], {"prompt": "两张图中有一张失败", "model": "partial-retry-model", "count": 2})
        source_id = source["id"]
        image_studio._run_job(source_id)
        partial = image_studio.get_job(source_id, user["id"])
        assert partial["status"] == "succeeded"
        assert [output["status"] for output in partial["outputs"]] == ["failed", "succeeded"]

        retry = image_studio.retry_job(source_id, user["id"], mode="failed")
        retry_id = retry["id"]
        assert retry["retry_of_id"] == source_id
        assert retry["requested_images"] == 1
        assert retry["params"]["retryMode"] == "failed"

        image_studio._run_job(retry_id)
        completed = image_studio.get_job(retry_id, user["id"])
        assert completed["status"] == "succeeded"
        assert [output["status"] for output in completed["outputs"]] == ["succeeded"]
        assert len(completed["assets"]) == 1
    finally:
        job_ids = [job_id for job_id in (source_id, retry_id) if job_id]
        for job_id in job_ids:
            image_studio.delete_job(job_id, user["id"])
        if job_ids:
            with SessionLocal.begin() as session:
                session.query(ImageJobOutput).filter(ImageJobOutput.job_id.in_(job_ids)).delete(synchronize_session=False)
                session.query(ImageJobAttempt).filter(ImageJobAttempt.job_id.in_(job_ids)).delete(synchronize_session=False)
        image_studio.delete_channel(channel["id"])


def test_image_gallery_export_import_round_trip_and_duplicate_skip(monkeypatch):
    user = create_user("image_gallery_owner", hash_password("ImageGalleryOwner12345"), status="approved")
    other_user = create_user("image_gallery_other", hash_password("ImageGalleryOther12345"), status="approved")
    channel = image_studio.save_channel({
        "name": "图库闭环测试渠道",
        "provider": "fake",
        "model": "gallery-model",
        "priority": 1,
    })
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    job_ids = []
    upload_ids = []
    try:
        job = image_studio.create_job(user["id"], {"prompt": "图库备份测试", "model": "gallery-model", "count": 1})
        job_ids.append(job["id"])
        image_studio._run_job(job["id"])

        exported = image_studio.export_image_gallery(user["id"], job_ids=[job["id"]])
        assert exported["manifest"]["format"] == image_studio.IMAGE_GALLERY_FORMAT
        assert len(exported["files"]) == 1

        file_row = exported["files"][0]
        asset = image_studio.get_asset(file_row["assetId"], user["id"])
        assert asset
        with open(asset["path"], "rb") as source:
            content = source.read()
        upload = image_studio.upload_reference(user["id"], content, "gallery.png", "image/png")
        upload_ids.append(upload["id"])

        imported = image_studio.import_image_gallery(user["id"], exported["manifest"], [{"file": file_row["fileName"], "uploadId": upload["id"]}])
        assert imported["importedJobs"] == 1
        assert imported["importedAssets"] == 1
        assert image_studio.get_upload(upload["id"], user["id"]) is None

        upload_again = image_studio.upload_reference(user["id"], content, "gallery-again.png", "image/png")
        upload_ids.append(upload_again["id"])
        imported_again = image_studio.import_image_gallery(user["id"], exported["manifest"], [{"file": file_row["fileName"], "uploadId": upload_again["id"]}])
        assert imported_again["skippedJobs"] == 1
        assert imported_again["importedJobs"] == 0
        assert image_studio.export_image_gallery(user["id"])["manifest"]["jobs"]

        with pytest.raises(image_studio.ImageStudioError) as owner_error:
            image_studio.export_image_gallery(other_user["id"], job_ids=[job["id"]])
        assert owner_error.value.code == "IMAGE_GALLERY_SELECTION_UNAVAILABLE"
    finally:
        for upload_id in upload_ids:
            image_studio.delete_upload(upload_id, user["id"])
        gallery_jobs = []
        with SessionLocal() as session:
            gallery_jobs = [row.id for row in session.query(ImageJob).filter(
                ImageJob.owner_id == user["id"],
                ImageJob.provider == "gallery-import",
            ).all()]
        for job_id in [*job_ids, *gallery_jobs]:
            image_studio.delete_job(job_id, user["id"])
        all_job_ids = [*job_ids, *gallery_jobs]
        if all_job_ids:
            with SessionLocal.begin() as session:
                session.query(ImageJobOutput).filter(ImageJobOutput.job_id.in_(all_job_ids)).delete(synchronize_session=False)
                session.query(ImageJobAttempt).filter(ImageJobAttempt.job_id.in_(all_job_ids)).delete(synchronize_session=False)
        image_studio.delete_channel(channel["id"])


def test_bulk_delete_image_jobs_reports_missing_and_owner_mismatch():
    user = create_user("image_bulk_delete_owner", hash_password("ImageBulkDeleteOwner12345"), status="approved")
    other_user = create_user("image_bulk_delete_other", hash_password("ImageBulkDeleteOther12345"), status="approved")
    channel = image_studio.save_channel({"name": "批量删除测试", "provider": "fake", "model": "bulk-model", "priority": 1})
    job_ids = []
    try:
        job = image_studio.create_job(user["id"], {"prompt": "待删除任务", "model": "bulk-model"})
        job_ids.append(job["id"])
        result = image_studio.bulk_delete_jobs([job["id"], "missing", job["id"]], other_user["id"])
        assert result["deleted"] == 0
        assert result["failed"] == 2
        owner_result = image_studio.bulk_delete_jobs([job["id"]], user["id"])
        assert owner_result == {"deleted": 1, "failed": 0, "failures": []}
    finally:
        if job_ids:
            with SessionLocal.begin() as session:
                session.query(ImageJobOutput).filter(ImageJobOutput.job_id.in_(job_ids)).delete(synchronize_session=False)
                session.query(ImageJobAttempt).filter(ImageJobAttempt.job_id.in_(job_ids)).delete(synchronize_session=False)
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


def test_image_materials_are_owner_scoped_and_recently_used():
    user = create_user("image_material_owner", hash_password("ImageMaterialOwner12345"), status="approved")
    other_user = create_user("image_material_other", hash_password("ImageMaterialOther12345"), status="approved")
    content = image_studio._fake_png(2, 2, "material", 1)
    material = image_studio.upload_material(user["id"], content, "常用参考.png", "image/png")
    try:
        assert material["filename"] == "常用参考.png"
        assert image_studio.get_material(material["id"], other_user["id"]) is None
        assert image_studio.list_materials(user["id"])["total"] == 1

        assert image_studio.mark_materials_used(user["id"], [material["id"]]) == 1
        used = image_studio.list_materials(user["id"], "used")
        assert used["items"][0]["id"] == material["id"]
        assert used["items"][0]["last_used_at"]

        with pytest.raises(image_studio.ImageStudioError) as error:
            image_studio.mark_materials_used(other_user["id"], [material["id"]])
        assert error.value.code == "IMAGE_MATERIAL_INVALID"
    finally:
        assert image_studio.delete_materials(user["id"], [material["id"]]) == 1
        assert image_studio.get_material(material["id"], user["id"]) is None


def test_generated_asset_is_copied_to_material_and_survives_job_deletion(monkeypatch):
    user = create_user("image_material_result_owner", hash_password("ImageMaterialResult12345"), status="approved")
    channel = image_studio.save_channel({"name": "素材结果渠道", "provider": "fake", "model": "material-model", "priority": 1})
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    job_id = None
    material_id = None
    try:
        job = image_studio.create_job(user["id"], {"prompt": "保存生成结果为素材", "model": "material-model"})
        job_id = job["id"]
        image_studio._run_job(job_id)
        completed = image_studio.get_job(job_id, user["id"])
        assert completed and completed["assets"]

        saved = image_studio.save_assets_as_materials(user["id"], [completed["assets"][0]["id"]])
        assert saved["saved"] == 1
        material_id = saved["items"][0]["id"]
        source_path = image_studio.get_material(material_id, user["id"])["path"]
        assert image_studio.delete_job(job_id, user["id"])
        assert image_studio._load_image_upload(user["id"], f"material:{material_id}")["bytes"]
        assert image_studio.get_material(material_id, user["id"])["path"] == source_path
    finally:
        if material_id:
            image_studio.delete_materials(user["id"], [material_id])
        if job_id:
            image_studio.delete_job(job_id, user["id"])
        image_studio.delete_channel(channel["id"])


def test_uncertain_upstream_submission_enters_manual_review_and_confirm_failure_resolves(monkeypatch):
    user = create_user("image_review_failed_owner", hash_password("ImageReviewFailed12345"), status="approved")
    channel = image_studio.save_channel({
        "name": "待确认渠道",
        "provider": "openai-compatible",
        "protocol": "compatible",
        "base_url": "https://images.example.test/v1",
        "model": "review-model",
        "models": ["review-model"],
        "query_path": "tasks/:task_id",
        "priority": 1,
    })
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)

    def uncertain_submission(*_args, **_kwargs):
        raise image_studio.ImageStudioError("提交响应超时", "IMAGE_UPSTREAM_UNCERTAIN")

    monkeypatch.setattr(image_studio, "_openai_outputs", uncertain_submission)
    job_id = None
    try:
        job = image_studio.create_job(user["id"], {"prompt": "请求可能已提交", "model": "review-model"})
        job_id = job["id"]
        image_studio._run_job(job_id)
        pending = image_studio.get_job(job_id, user["id"])
        assert pending["status"] == "needs_review"
        assert pending["outputs"][0]["status"] == "pending"

        with pytest.raises(image_studio.ImageStudioError) as retry_error:
            image_studio.retry_job(job_id, user["id"])
        assert retry_error.value.code == "IMAGE_RETRY_INVALID"

        failed = image_studio.confirm_review_failed(job_id, "已核对上游没有建立任务")
        assert failed["status"] == "failed"
        assert failed["error_code"] == "IMAGE_ADMIN_CONFIRMED_FAILED"
        assert image_studio.confirm_review_failed(job_id, "已核对上游没有建立任务")["status"] == "failed"
    finally:
        if job_id:
            image_studio.delete_job(job_id, user["id"])
        image_studio.delete_channel(channel["id"])


def test_admin_can_provide_review_result_idempotently(monkeypatch):
    user = create_user("image_review_result_owner", hash_password("ImageReviewResult12345"), status="approved")
    channel = image_studio.save_channel({
        "name": "补录结果渠道",
        "provider": "openai-compatible",
        "protocol": "compatible",
        "base_url": "https://images.example.test/v1",
        "model": "review-result-model",
        "models": ["review-result-model"],
        "priority": 1,
    })
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)

    def uncertain_submission(*_args, **_kwargs):
        raise image_studio.ImageStudioError("提交响应超时", "IMAGE_UPSTREAM_UNCERTAIN")

    monkeypatch.setattr(image_studio, "_openai_outputs", uncertain_submission)
    image_bytes = image_studio._fake_png(3, 2, "管理员补录", 1)
    monkeypatch.setattr(image_studio, "_download_result_url", lambda _url: ("image/png", image_bytes))
    job_id = None
    try:
        job = image_studio.create_job(user["id"], {"prompt": "需要管理员补录", "model": "review-result-model"})
        job_id = job["id"]
        image_studio._run_job(job_id)
        completed = image_studio.provide_review_results(job_id, ["https://cdn.example.test/result.png"])
        assert completed["status"] == "succeeded"
        assert len(completed["assets"]) == 1
        asset = image_studio.get_asset(completed["assets"][0]["id"], user["id"])
        assert asset and image_studio._sniff_image_mime(image_studio.image_storage.read_bytes(asset["path"])) == "image/png"

        repeated = image_studio.provide_review_results(job_id, ["https://cdn.example.test/result.png"])
        assert repeated["status"] == "succeeded"
        assert len(repeated["assets"]) == 1
    finally:
        if job_id:
            image_studio.delete_job(job_id, user["id"])
        image_studio.delete_channel(channel["id"])


def test_admin_can_resume_review_query_and_store_completed_upstream_image(monkeypatch):
    user = create_user("image_review_query_owner", hash_password("ImageReviewQuery12345"), status="approved")
    channel = image_studio.save_channel({
        "name": "继续查询渠道",
        "provider": "openai-compatible",
        "protocol": "compatible",
        "base_url": "https://images.example.test/v1",
        "model": "review-query-model",
        "models": ["review-query-model"],
        "query_path": "tasks/:task_id",
        "priority": 1,
    })
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)

    def uncertain_submission(*_args, **_kwargs):
        raise image_studio.ImageStudioError("提交响应超时", "IMAGE_UPSTREAM_UNCERTAIN")

    monkeypatch.setattr(image_studio, "_openai_outputs", uncertain_submission)
    image_bytes = image_studio._fake_png(3, 2, "查询恢复", 1)
    response_body = {"value": json.dumps({"status": "processing"}).encode()}
    seen = {}

    class FakeResponse:
        status = 200

        def read(self, _limit):
            return response_body["value"]

    class FakeConnection:
        def __init__(self, host, port, address, _timeout):
            seen["connection"] = (host, port, address)

        def request(self, method, target, headers):
            seen["request"] = (method, target, headers)

        def getresponse(self):
            return FakeResponse()

        def close(self):
            pass

    monkeypatch.setattr(image_studio, "_public_addresses", lambda _host, _port: ["8.8.8.8"])
    monkeypatch.setattr(image_studio, "_PinnedHTTPSConnection", FakeConnection)
    job_id = None
    try:
        job = image_studio.create_job(user["id"], {"prompt": "继续查询上游结果", "model": "review-query-model"})
        job_id = job["id"]
        image_studio._run_job(job_id)

        pending = image_studio.resume_review_query(job_id, "task/one")
        assert pending["status"] == "needs_review"
        assert pending["provider_task_id"] == "task/one"
        assert seen["request"][:2] == ("GET", "/v1/tasks/task%2Fone")

        response_body["value"] = json.dumps({
            "status": "completed",
            "data": [{"b64_json": base64.b64encode(image_bytes).decode()}],
        }).encode()
        completed = image_studio.resume_review_query(job_id)
        assert completed["status"] == "succeeded"
        assert len(completed["job"]["assets"]) == 1
        current = image_studio.get_job(job_id, user["id"])
        assert current["status"] == "succeeded"
        assert image_studio.list_attempts(query=job_id)["items"][0]["provider_task_id"] == "task/one"
    finally:
        if job_id:
            image_studio.delete_job(job_id, user["id"])
        image_studio.delete_channel(channel["id"])


def test_logical_model_binding_priority_fallback_and_capabilities(monkeypatch):
    user = create_user("image_logical_route_user", hash_password("ImageLogicalRoute12345"), status="approved")
    primary_channel = image_studio.save_channel({
        "name": "逻辑主模型渠道",
        "provider": "fake",
        "model": "logical-main",
        "models": ["logical-main"],
        "priority": 10,
    })
    weighted_channel = image_studio.save_channel({
        "name": "逻辑主模型优先渠道",
        "provider": "fake",
        "model": "logical-main",
        "models": ["logical-main"],
        "priority": 5,
    })
    fallback_channel = image_studio.save_channel({
        "name": "逻辑备用渠道",
        "provider": "fake",
        "model": "logical-backup",
        "models": ["logical-backup"],
        "priority": 1,
    })
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    job_id = None
    try:
        models = {item["id"]: item for item in image_studio.sync_logical_models()}
        primary = models["logical-main"]
        fallback = models["logical-backup"]
        primary_bindings = [
            {**binding, "priority": 8 if binding["channel_id"] == primary_channel["id"] else 2, "weight": 1, "enabled": True}
            for binding in primary["bindings"]
        ]
        image_studio.save_logical_model("logical-main", {
            **primary,
            "nickname": "主逻辑模型",
            "is_default": True,
            "bindings": primary_bindings,
            "fallback_chain": ["logical-backup"],
        })
        image_studio.save_logical_model("logical-backup", {
            **fallback,
            "nickname": "备用逻辑模型",
            "capabilities": {"supports_reference_image": False, "max_images_per_job": 1},
        })

        direct_job = image_studio.create_job(user["id"], {"prompt": "按绑定优先级路由", "model": "logical-main"})
        assert direct_job["channel_id"] == weighted_channel["id"]
        assert direct_job["model"] == "logical-main"
        assert direct_job["params"]["logical_model_name"] == "主逻辑模型"
        image_studio.delete_job(direct_job["id"], user["id"])

        primary_saved = next(item for item in image_studio.list_logical_models() if item["id"] == "logical-main")
        primary_bindings = [{**binding, "enabled": False} for binding in primary_saved["bindings"]]
        image_studio.save_logical_model("logical-main", {**primary_saved, "bindings": primary_bindings})
        fallback_job = image_studio.create_job(user["id"], {"prompt": "主模型不可用时走备用链", "model": "logical-main"})
        job_id = fallback_job["id"]
        assert fallback_job["channel_id"] == fallback_channel["id"]
        assert fallback_job["params"]["fallback_used"] is True
        assert fallback_job["params"]["actual_logical_model_id"] == "logical-backup"

        with pytest.raises(image_studio.ImageStudioError) as capability_error:
            image_studio.create_job(user["id"], {"prompt": "备用模型不支持参考图", "model": "logical-backup", "references": ["missing-upload"]})
        assert capability_error.value.code == "IMAGE_MODEL_CAPABILITY_UNSUPPORTED"
    finally:
        if job_id:
            image_studio.delete_job(job_id, user["id"])
        image_studio.delete_channel(fallback_channel["id"])
        image_studio.delete_channel(weighted_channel["id"])
        image_studio.delete_channel(primary_channel["id"])


def test_image_billing_estimate_uses_task_cost_snapshot_and_reconciles_manual_entry(monkeypatch):
    user = create_user("image_billing_user", hash_password("ImageBillingUser12345"), status="approved")
    channel = image_studio.save_channel({
        "name": "计费快照渠道",
        "provider": "fake",
        "model": "billing-model",
        "priority": 1,
        "cost_per_image_cents": 37,
        "cost_currency": "USD",
    })
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    job_id = None
    entry_id = None
    try:
        job = image_studio.create_job(user["id"], {"prompt": "计入渠道成本", "model": "billing-model", "count": 2})
        job_id = job["id"]
        image_studio._run_job(job_id)
        period = image_studio.image_billing()["period"]
        report = image_studio.image_billing(period)
        channel_summary = next(item for item in report["channels"] if item["channel_id"] == channel["id"])
        assert channel_summary["image_count"] == 2
        assert channel_summary["estimated_cost_cents"] == 74
        assert channel_summary["actual_cost_cents"] == 0

        entry = image_studio.add_image_billing_entry(1, {
            "period": period,
            "channel_id": channel["id"],
            "currency": "USD",
            "amount_cents": 80,
            "reference": "账单号 INV-001",
        })
        entry_id = entry["id"]
        reconciled = image_studio.image_billing(period)
        channel_summary = next(item for item in reconciled["channels"] if item["channel_id"] == channel["id"])
        assert channel_summary["actual_cost_cents"] == 80
        assert channel_summary["difference_cents"] == 6
        assert image_studio.delete_image_billing_entry(entry_id)
        assert not image_studio.delete_image_billing_entry(entry_id)
    finally:
        if entry_id:
            image_studio.delete_image_billing_entry(entry_id)
        if job_id:
            image_studio.delete_job(job_id, user["id"])
        image_studio.delete_channel(channel["id"])


def test_backup_scan_reports_local_primary_assets_without_backup_configuration(monkeypatch):
    user = create_user("image_backup_scan_user", hash_password("ImageBackupScan12345"), status="approved")
    channel = image_studio.save_channel({"name": "备份盘点渠道", "provider": "fake", "model": "backup-model", "priority": 1})
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    job_id = None
    try:
        job = image_studio.create_job(user["id"], {"prompt": "盘点主存储结果", "model": "backup-model"})
        job_id = job["id"]
        image_studio._run_job(job_id)
        report = image_studio.scan_image_backup()
        asset = next(item for item in report["items"] if item["job_id"] == job_id)
        assert report["backup_configured"] is False
        assert asset["primary_exists"] is True
        assert asset["backup_exists"] is False
        assert report["backup_missing"] is None
    finally:
        if job_id:
            image_studio.delete_job(job_id, user["id"])
        image_studio.delete_channel(channel["id"])


def test_image_points_reserve_before_job_and_refund_missing_outputs(monkeypatch):
    user = create_user("image_points_user", hash_password("ImagePointsUser12345"), status="approved")
    channel = image_studio.save_channel({
        "name": "积分计费渠道",
        "provider": "openai-compatible",
        "protocol": "compatible",
        "base_url": "https://images.example.test/v1",
        "model": "points-model",
        "models": ["points-model"],
        "cost_per_image_cents": 8,
        "priority": 1,
    })
    image_studio.update_image_points_rule(1, {
        "enabled": True,
        "default_base_points": 10,
        "quality_multipliers": {"auto": 100, "low": 50, "medium": 100, "high": 200},
    })
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    image_bytes = image_studio._fake_png(2, 2, "积分结果", 1)
    monkeypatch.setattr(image_studio, "_openai_outputs", lambda *_args, **_kwargs: [("image/png", image_bytes), None])
    job_id = None
    try:
        with pytest.raises(image_studio.ImageStudioError) as insufficient:
            image_studio.create_job(user["id"], {"prompt": "余额不足", "model": "points-model", "count": 2, "quality": "high"})
        assert insufficient.value.code == "IMAGE_POINTS_INSUFFICIENT"

        granted = image_studio.grant_image_points(1, user["id"], 40, "测试赠送", "test-grant-points")
        assert granted["balance"] == 40
        job = image_studio.create_job(user["id"], {"prompt": "预扣后部分退款", "model": "points-model", "count": 2, "quality": "high"})
        job_id = job["id"]
        assert image_studio.usage(user["id"])["points_balance"] == 0
        image_studio._run_job(job_id)

        current = image_studio.get_job(job_id, user["id"])
        assert current["status"] == "succeeded"
        assert len(current["assets"]) == 1
        assert image_studio.usage(user["id"])["points_balance"] == 20
        ledger = image_studio.image_points_overview()["entries"]
        job_entries = [entry for entry in ledger if entry["job_id"] == job_id]
        assert [(entry["kind"], entry["delta"]) for entry in job_entries] == [("refund", 20), ("reserve", -40)]
    finally:
        if job_id:
            image_studio.delete_job(job_id, user["id"])
        image_studio.update_image_points_rule(1, {"enabled": False, "default_base_points": 0})
        image_studio.delete_channel(channel["id"])


def test_admin_media_search_and_batch_soft_delete(monkeypatch):
    user = create_user("image_media_admin_ops_user", hash_password("ImageMediaAdminOps12345"), status="approved")
    channel = image_studio.save_channel({"name": "媒体管理渠道", "provider": "fake", "model": "media-admin-model", "priority": 1})
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    job_id = None
    try:
        job = image_studio.create_job(user["id"], {"prompt": "用于媒体搜索的结果", "model": "media-admin-model", "count": 2})
        job_id = job["id"]
        image_studio._run_job(job_id)
        page = image_studio.list_assets(limit=10, offset=0, query="用于媒体搜索")
        assert page["total"] == 2
        assert len(page["items"]) == 2

        deleted = image_studio.delete_admin_assets([page["items"][0]["id"], "missing-asset-id"])
        assert deleted["deleted"] == 1
        assert deleted["missing"] == 1
        remaining = image_studio.list_assets(limit=10, query="用于媒体搜索")
        assert remaining["total"] == 1
    finally:
        if job_id:
            image_studio.delete_job(job_id, user["id"])
        image_studio.delete_channel(channel["id"])


def test_s3_backup_copy_and_restore_drill_verify_and_cleanup(monkeypatch):
    from app.services import image_storage

    class FakeBody:
        def __init__(self, content):
            self.content = content

        def read(self):
            return self.content

    class FakeS3Client:
        def __init__(self):
            self.objects = {}

        def put_object(self, Bucket, Key, Body, ContentType):
            self.objects[(Bucket, Key)] = {"body": bytes(Body), "mime": ContentType}

        def head_object(self, Bucket, Key):
            item = self.objects.get((Bucket, Key))
            if item is None:
                error = RuntimeError("missing")
                error.response = {"ResponseMetadata": {"HTTPStatusCode": 404}, "Error": {"Code": "NoSuchKey"}}
                raise error
            return {"ContentLength": len(item["body"])}

        def get_object(self, Bucket, Key):
            return {"Body": FakeBody(self.objects[(Bucket, Key)]["body"])}

        def delete_object(self, Bucket, Key):
            self.objects.pop((Bucket, Key), None)

        def list_objects_v2(self, Bucket, Prefix, MaxKeys, **_kwargs):
            contents = [{"Key": key, "Size": len(value["body"]), "LastModified": None} for (bucket, key), value in self.objects.items() if bucket == Bucket and key.startswith(Prefix)]
            return {"Contents": contents[:MaxKeys], "IsTruncated": len(contents) > MaxKeys}

    backup_client = FakeS3Client()
    restore_client = FakeS3Client()
    monkeypatch.setattr(image_storage, "_backup_client", lambda: backup_client)
    monkeypatch.setattr(image_storage, "_restore_client", lambda: restore_client)

    png = image_studio._fake_png(2, 2, "backup", 1)
    key = image_storage.put_backup_bytes("asset-1", png, "image/png")
    assert image_storage.backup_exists("asset-1", "image/png")
    assert image_storage.read_backup_bytes("asset-1", "image/png") == png
    assert image_storage.list_backup_objects(10)[0]["key"] == key
    image_storage.delete_backup_object("asset-1", "image/png")
    assert not image_storage.backup_exists("asset-1", "image/png")

    drill = image_storage.restore_drill()
    assert drill["verified"] is True
    assert drill["bytes"] > 0
    assert restore_client.objects == {}


def test_image_channel_enters_cooldown_after_three_upstream_failures(monkeypatch):
    user = create_user("image_channel_cooldown_user", hash_password("ImageChannelCooldown12345"), status="approved")
    channel = image_studio.save_channel({
        "name": "失败冷却渠道",
        "provider": "openai-compatible",
        "protocol": "compatible",
        "base_url": "https://images.example.test/v1",
        "model": "cooldown-model",
        "models": ["cooldown-model"],
        "priority": 1,
    })
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)

    def failed_request(*_args, **_kwargs):
        raise image_studio.ImageStudioError("上游返回失败", "IMAGE_UPSTREAM_FAILED")

    monkeypatch.setattr(image_studio, "_openai_outputs", failed_request)
    job_ids = []
    try:
        for index in range(3):
            job = image_studio.create_job(user["id"], {"prompt": f"失败请求 {index + 1}", "model": "cooldown-model"})
            job_ids.append(job["id"])
            image_studio._run_job(job["id"])

        current = next(item for item in image_studio.list_channels() if item["id"] == channel["id"])
        assert current["health_status"] == "cooling"
        assert current["consecutive_failures"] == 3
        assert current["cooldown_until"]

        original_now = image_studio.now
        monkeypatch.setattr(image_studio, "now", lambda: original_now() + timedelta(minutes=6))
        current = next(item for item in image_studio.list_channels() if item["id"] == channel["id"])
        assert current["health_status"] == "healthy"
        assert current["consecutive_failures"] == 0
    finally:
        monkeypatch.undo()
        for job_id in job_ids:
            image_studio.delete_job(job_id, user["id"])
        image_studio.delete_channel(channel["id"])


def test_async_image_submission_polls_without_creating_another_attempt(monkeypatch):
    user = create_user("image_async_poll_user", hash_password("ImageAsyncPoll12345"), status="approved")
    channel = image_studio.save_channel({
        "name": "异步查询测试渠道",
        "provider": "openai-compatible",
        "protocol": "compatible",
        "base_url": "https://images.example.test/v1",
        "model": "async-model",
        "models": ["async-model"],
        "query_path": "tasks/:task_id",
        "priority": 1,
    })
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    monkeypatch.setattr(image_studio, "_schedule_poll_wakeup", lambda *_args: None)
    monkeypatch.setattr(image_studio, "_openai_outputs", lambda *_args, **_kwargs: image_studio.ImageProviderOutputs([], "upstream-task-1", "pending"))
    monkeypatch.setattr(image_studio, "_public_addresses", lambda _host, _port: ["8.8.8.8"])

    image_bytes = image_studio._fake_png(4, 3, "异步结果", 1)
    responses = [
        json.dumps({"status": "processing"}).encode(),
        json.dumps({"status": "completed", "data": [{"b64_json": base64.b64encode(image_bytes).decode()}]}).encode(),
    ]

    class FakeResponse:
        status = 200

        def __init__(self, body):
            self.body = body

        def read(self, _limit):
            return self.body

    class FakeConnection:
        def __init__(self, _host, _port, _address, _timeout):
            pass

        def request(self, method, target, headers):
            assert method == "GET"
            assert target == "/v1/tasks/upstream-task-1"
            assert headers["Accept"] == "application/json"
            assert headers["User-Agent"] == image_studio.UPSTREAM_USER_AGENT
            assert headers["Accept-Language"] == image_studio.UPSTREAM_ACCEPT_LANGUAGE

        def getresponse(self):
            return FakeResponse(responses.pop(0))

        def close(self):
            pass

    monkeypatch.setattr(image_studio, "_PinnedHTTPSConnection", FakeConnection)
    job_id = None
    try:
        job = image_studio.create_job(user["id"], {"prompt": "异步任务", "model": "async-model"})
        job_id = job["id"]

        image_studio._run_job(job_id)
        pending = image_studio.get_job(job_id, user["id"])
        assert pending["status"] == "running"
        with SessionLocal() as session:
            attempts = session.query(ImageJobAttempt).filter(ImageJobAttempt.job_id == job_id).all()
            assert len(attempts) == 1
            assert attempts[0].provider_task_id == "upstream-task-1"
            assert attempts[0].next_poll_at is not None

        for _ in range(2):
            with SessionLocal.begin() as session:
                row = session.get(ImageJob, job_id)
                row.next_run_at = image_studio.now()
                attempt = session.query(ImageJobAttempt).filter(ImageJobAttempt.job_id == job_id).one()
                attempt.next_poll_at = image_studio.now()
            image_studio._run_job(job_id)

        completed = image_studio.get_job(job_id, user["id"])
        assert completed["status"] == "succeeded"
        assert [output["status"] for output in completed["outputs"]] == ["succeeded"]
        assert len(completed["assets"]) == 1
        with SessionLocal() as session:
            attempts = session.query(ImageJobAttempt).filter(ImageJobAttempt.job_id == job_id).all()
            assert len(attempts) == 1
            assert attempts[0].provider_task_id == "upstream-task-1"
            assert attempts[0].next_poll_at is None
    finally:
        if job_id:
            image_studio.delete_job(job_id, user["id"])
        image_studio.delete_channel(channel["id"])


def test_worker_recovery_resumes_known_async_task_and_reviews_unknown_submission(monkeypatch):
    user = create_user("image_async_recovery_user", hash_password("{{SECRET_8trh6re4}}"), status="approved")
    channel = image_studio.save_channel({
        "name": "任务恢复渠道",
        "provider": "openai-compatible",
        "protocol": "compatible",
        "base_url": "https://images.example.test/v1",
        "model": "recovery-model",
        "models": ["recovery-model"],
        "query_path": "tasks/:task_id",
        "priority": 1,
    })
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    scheduled_polls = []
    monkeypatch.setattr(image_studio, "_schedule_poll_wakeup", lambda job_id, delay: scheduled_polls.append((job_id, delay)))
    known_job_id = None
    unknown_job_id = None
    try:
        known_job = image_studio.create_job(user["id"], {"prompt": "继续查询", "model": "recovery-model"})
        unknown_job = image_studio.create_job(user["id"], {"prompt": "核对提交", "model": "recovery-model"})
        known_job_id, unknown_job_id = known_job["id"], unknown_job["id"]
        due_at = image_studio.now() + timedelta(minutes=1)
        with SessionLocal.begin() as session:
            for job_id, task_id in ((known_job_id, "known-task"), (unknown_job_id, None)):
                row = session.get(ImageJob, job_id)
                row.status, row.started_at, row.next_run_at = "running", image_studio.now(), due_at
                attempt = ImageJobAttempt(
                    id=uuid.uuid4().hex,
                    job_id=job_id,
                    attempt_no=1,
                    provider=row.provider,
                    channel_id=row.channel_id,
                    model=row.model,
                    provider_task_id=task_id,
                    started_at=image_studio.now(),
                )
                if task_id:
                    attempt.next_poll_at = due_at
                session.add(attempt)

        image_studio.resume_queued_jobs()

        known = image_studio.get_job(known_job_id, user["id"])
        unknown = image_studio.get_job(unknown_job_id, user["id"])
        assert known["status"] == "running"
        assert unknown["status"] == "needs_review"
        assert unknown["error_code"] == "IMAGE_WORKER_INTERRUPTED"
        assert scheduled_polls and scheduled_polls[0][0] == known_job_id
        assert scheduled_polls[0][1] >= 50
    finally:
        if unknown_job_id:
            image_studio.confirm_review_failed(unknown_job_id, "测试清理")
        for job_id in (known_job_id, unknown_job_id):
            if job_id:
                image_studio.delete_job(job_id, user["id"])
        image_studio.delete_channel(channel["id"])


def test_async_poll_keeps_partial_image_when_upstream_fails(monkeypatch):
    image_bytes = image_studio._fake_png(4, 3, "部分异步结果", 1)
    body = json.dumps({
        "status": "failed",
        "error": {"message": "第二张生成失败"},
        "data": [{"b64_json": base64.b64encode(image_bytes).decode()}],
    }).encode()

    class FakeResponse:
        status = 200

        def read(self, _limit):
            return body

    class FakeConnection:
        def __init__(self, _host, _port, _address, _timeout):
            pass

        def request(self, _method, _target, headers):
            assert headers["Accept"] == "application/json"
            assert headers["User-Agent"] == image_studio.UPSTREAM_USER_AGENT
            assert headers["Accept-Language"] == image_studio.UPSTREAM_ACCEPT_LANGUAGE
            pass

        def getresponse(self):
            return FakeResponse()

        def close(self):
            pass

    channel = ImageChannel(
        base_url="https://images.example.test/v1",
        model="async-model",
        protocol="compatible",
        query_path="tasks/:task_id",
        model_routes_json="[]",
    )
    monkeypatch.setattr(image_studio, "_public_addresses", lambda _host, _port: ["8.8.8.8"])
    monkeypatch.setattr(image_studio, "_PinnedHTTPSConnection", FakeConnection)

    result = image_studio._poll_openai_task(channel, {"model": "async-model", "count": 2}, "task-1")

    assert result["state"] == "failed"
    assert result["status"] == "failed"
    assert result["message"] == "第二张生成失败"
    assert result["outputs"][0] == ("image/png", image_bytes)
    assert result["outputs"][1] is None


def test_openai_image_stream_emits_partial_frame_and_returns_final_image(monkeypatch):
    partial = image_studio._fake_png(96, 96, "partial", 1)
    final = image_studio._fake_png(128, 128, "final", 2)
    events = [
        b"event: image_generation.partial_image\n",
        (
            "data: "
            + json.dumps({
                "type": "image_generation.partial_image",
                "b64_json": base64.b64encode(partial).decode("ascii"),
                "partial_image_index": 1,
            })
            + "\n\n"
        ).encode(),
        b"event: image_generation.completed\n",
        (
            "data: "
            + json.dumps({
                "type": "image_generation.completed",
                "b64_json": base64.b64encode(final).decode("ascii"),
            })
            + "\n\n"
        ).encode(),
        b"data: [DONE]\n\n",
    ]
    seen_partials = []
    response = io.BytesIO(b"".join(events))
    outputs = image_studio._read_openai_image_stream(
        response,
        1,
        lambda index, partial_index, mime, content: seen_partials.append(
            (index, partial_index, mime, content)
        ),
    )
    assert seen_partials == [(0, 1, "image/png", partial)]
    assert outputs == [("image/png", final)]


def test_model_route_stream_preview_requests_openai_stream(monkeypatch):
    final = image_studio._fake_png(64, 64, "stream final", 3)

    class FakeResponse(io.BytesIO):
        headers = {"Content-Type": "text/event-stream; charset=utf-8"}

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    class FakeOpener:
        def open(self, request, timeout):
            body = json.loads(request.data.decode("utf-8"))
            assert body["stream"] is True
            assert body["partial_images"] == 2
            event = (
                "data: "
                + json.dumps({
                    "type": "image_generation.completed",
                    "b64_json": base64.b64encode(final).decode("ascii"),
                })
                + "\n\n"
            ).encode()
            return FakeResponse(event)

    monkeypatch.setattr(image_studio.urllib.request, "build_opener", lambda *_handlers: FakeOpener())
    channel = ImageChannel(
        base_url="https://images.example.test/v1",
        model="gpt-image-test",
    )
    channel.model_routes_json = json.dumps([{
        "model": "gpt-image-test",
        "api_format": "openai",
        "protocol": "openai",
        "stream_previews": True,
    }])

    outputs = image_studio._openai_outputs(
        channel,
        {
            "model": "gpt-image-test",
            "prompt": "流式预览",
            "count": 1,
            "size": "1:1",
            "quality": "auto",
            "output_format": "png",
        },
        on_partial_image=lambda *_args: None,
    )

    assert outputs == [("image/png", final)]


def test_multi_image_stream_preview_splits_requests_and_maps_every_preview(monkeypatch):
    partial = image_studio._fake_png(64, 64, "multi partial", 1)
    final = image_studio._fake_png(64, 64, "multi final", 2)
    requests_seen = []

    class FakeResponse(io.BytesIO):
        headers = {"Content-Type": "text/event-stream; charset=utf-8"}

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    class FakeOpener:
        def open(self, request, timeout):
            body = json.loads(request.data.decode("utf-8"))
            requests_seen.append(body)
            events = (
                "data: "
                + json.dumps({
                    "type": "image_generation.partial_image",
                    "b64_json": base64.b64encode(partial).decode("ascii"),
                    "partial_image_index": 0,
                })
                + "\n\n"
                + "data: "
                + json.dumps({
                    "type": "image_generation.completed",
                    "b64_json": base64.b64encode(final).decode("ascii"),
                })
                + "\n\n"
            ).encode()
            return FakeResponse(events)

    monkeypatch.setattr(image_studio.urllib.request, "build_opener", lambda *_handlers: FakeOpener())
    channel = ImageChannel(
        base_url="https://images.example.test/v1",
        model="gpt-image-multi",
    )
    channel.model_routes_json = json.dumps([{
        "model": "gpt-image-multi",
        "api_format": "openai",
        "protocol": "openai",
        "stream_previews": True,
    }])
    previews = []

    outputs = image_studio._openai_outputs(
        channel,
        {
            "model": "gpt-image-multi",
            "prompt": "四张流式预览",
            "count": 4,
            "size": "1:1",
            "quality": "auto",
            "output_format": "png",
        },
        on_partial_image=lambda index, partial_index, mime, content: previews.append(
            (index, partial_index, mime, len(content))
        ),
    )

    assert len(requests_seen) == 4
    assert all(item["n"] == 1 and item["stream"] is True for item in requests_seen)
    assert {item[0] for item in previews} == {0, 1, 2, 3}
    assert len(outputs) == 4
    assert all(output == ("image/png", final) for output in outputs)


def test_running_job_preview_is_private_and_removed_after_cleanup():
    owner = create_user(f"preview_owner_{uuid.uuid4().hex[:8]}", hash_password("PreviewOwner12345"), status="approved")
    other = create_user(f"preview_other_{uuid.uuid4().hex[:8]}", hash_password("PreviewOther12345"), status="approved")
    job_id = uuid.uuid4().hex
    image_bytes = image_studio._fake_png(180, 180, "preview", 0)
    with SessionLocal.begin() as session:
        session.add(ImageJob(
            id=job_id,
            owner_id=owner["id"],
            prompt="预览测试",
            provider="openai-compatible",
            model="preview-model",
            status="running",
            requested_images=1,
            progress=10,
        ))
    try:
        image_studio._store_job_preview(job_id, 0, 1, "image/png", image_bytes)
        job = image_studio.get_job(job_id, owner["id"])
        assert job and job["preview_images"]
        preview = image_studio.get_job_preview_content(job_id, 0, owner["id"])
        assert preview and preview[0] == "image/webp"
        assert preview[1].startswith(b"RIFF")
        assert image_studio.get_job_preview_content(job_id, 0, other["id"]) is None

        image_studio._cleanup_job_previews(job_id)
        assert image_studio.get_job_preview_content(job_id, 0, owner["id"]) is None
    finally:
        image_studio._cleanup_job_previews(job_id)
        with SessionLocal.begin() as session:
            row = session.get(ImageJob, job_id)
            if row:
                session.delete(row)


def test_channel_capability_matrix_includes_stream_and_model_constraints():
    model = f"stream-capability-{uuid.uuid4().hex[:8]}"
    channel = image_studio.save_channel({
        "name": "能力矩阵测试",
        "provider": "openai-compatible",
        "protocol": "openai",
        "base_url": "https://images.example.test/v1",
        "model": model,
        "models": [model],
        "model_routes": [{
            "model": model,
            "api_format": "openai",
            "protocol": "openai",
            "supports_reference_image": True,
            "stream_previews": True,
        }],
    })
    try:
        image_studio.sync_logical_models()
        row = next(
            item for item in image_studio.channel_capability_matrix()["items"]
            if item["channel_id"] == channel["id"] and item["model"] == model
        )
        assert row["stream_previews"] is True
        assert row["stream_previews_mode"] == "enabled"
        assert row["supports_reference_image"] is True
        assert row["max_images_per_job"] >= 1
    finally:
        image_studio.delete_channel(channel["id"])
        with SessionLocal.begin() as session:
            logical = session.get(ImageLogicalModel, model)
            if logical:
                session.delete(logical)


def test_channel_model_categories_classify_each_model_and_filter_image_routing():
    models = [
        "gpt-image-2.6",
        "gpt-6.1",
        "vision-analyzer",
        "custom-media",
    ]
    channel = None
    with SessionLocal() as session:
        original_overrides = image_studio._model_category_overrides(session)
    try:
        channel = image_studio.save_channel({
            "name": "混合模型渠道",
            "provider": "openai-compatible",
            "protocol": "openai",
            "base_url": "https://mixed.example.test/v1",
            "model": models[0],
            "models": models[:3],
        })
        categories = channel["model_categories"]
        assert categories["gpt-image-2.6"] == {"category": "image", "source": "auto"}
        assert categories["gpt-6.1"] == {"category": "text", "source": "auto"}
        assert categories["vision-analyzer"] == {"category": "vision", "source": "auto"}

        available = image_studio.availability()
        assert "gpt-image-2.6" in available["models"]
        assert "gpt-6.1" not in available["models"]
        assert "vision-analyzer" not in available["models"]
        logical_ids = {item["id"] for item in image_studio.sync_logical_models()}
        assert "gpt-image-2.6" in logical_ids
        assert "gpt-6.1" not in logical_ids
        assert "vision-analyzer" not in logical_ids

        updated = image_studio.save_channel({
            "name": "混合模型渠道",
            "provider": "openai-compatible",
            "protocol": "openai",
            "base_url": "https://mixed.example.test/v1",
            "model": "gpt-image-2.6",
            "models": models,
            "model_categories": {
                "custom-media": "image",
                "gpt-6.1": "vision",
            },
        }, channel["id"])
        assert updated["model_categories"]["custom-media"] == {
            "category": "image",
            "source": "manual",
        }
        assert updated["model_categories"]["gpt-6.1"] == {
            "category": "vision",
            "source": "manual",
        }
        image_models = image_studio.availability()["models"]
        assert "gpt-image-2.6" in image_models
        assert "custom-media" in image_models
        assert "gpt-6.1" not in image_models

        image_studio.save_channel({
            "name": "混合模型渠道",
            "provider": "openai-compatible",
            "protocol": "openai",
            "base_url": "https://mixed.example.test/v1",
            "model": "gpt-image-2.6",
            "models": models,
            "model_categories": {
                "custom-media": "image",
                "gpt-6.1": "vision",
                "gpt-image-2.6": "text",
            },
        }, channel["id"])
        available = image_studio.availability()
        assert available["models"] == ["custom-media"]
        assert available["model"] == "custom-media"
        logical_ids = {item["id"] for item in image_studio.sync_logical_models()}
        assert "custom-media" in logical_ids
        assert "gpt-image-2.6" not in logical_ids
    finally:
        if channel is not None:
            image_studio.delete_channel(channel["id"])
        with SessionLocal.begin() as session:
            image_studio._save_model_category_overrides(session, original_overrides)
            for model in models:
                logical = session.get(ImageLogicalModel, model)
                if logical:
                    session.delete(logical)
