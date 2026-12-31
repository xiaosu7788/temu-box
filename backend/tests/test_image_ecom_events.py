import asyncio
import json
import uuid

from fastapi.testclient import TestClient

from app.database import ImageEcomAssistTask, ImageJob, SessionLocal, create_user, update_user_credentials
from app.main import app, stream_image_ecom_assist_task
from app.services.auth import hash_password
from app.services import image_ecom, image_studio


def _login(client: TestClient, username: str, password: str) -> None:
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text


def test_ecom_assist_task_streams_terminal_status():
    username = "ecom_sse_owner"
    password = "{{SECRET_8v2m5q7k}}"
    user = create_user(username, hash_password(password), status="approved")
    update_user_credentials(user["id"], modules=["image"], store_modules=[])
    task_id = uuid.uuid4().hex
    with SessionLocal.begin() as session:
        session.add(ImageEcomAssistTask(
            id=task_id,
            owner_id=user["id"],
            action="chat",
            status="succeeded",
            payload_json=json.dumps({
                "_event_seq": 9,
                "_progress": {
                    "stage": "done",
                    "label": "完成",
                    "detail": {"tool": "assistant_chat"},
                },
                "_events": [
                    {
                        "stage": "tool",
                        "label": "加载模板",
                        "detail": {"tool": "get_template", "template_count": 3},
                    },
                    {
                        "stage": "done",
                        "label": "完成",
                        "detail": {"tool": "assistant_chat"},
                    },
                ],
            }, ensure_ascii=False),
            result_json=json.dumps({"mode": "chat", "reply": "已完成"}, ensure_ascii=False),
        ))
    try:
        with TestClient(app) as client:
            _login(client, username, password)
            response = client.get(
                f"/api/image/ecom/assist/tasks/{task_id}/events",
                headers={"Last-Event-ID": "9"},
            )
            assert response.status_code == 200, response.text
            assert response.headers["content-type"].startswith("text/event-stream")
            assert "id: 9" in response.text
            assert "event: done" in response.text
            assert "已完成" in response.text
            assert "get_template" in response.text
            assert '"events":' in response.text
    finally:
        with SessionLocal.begin() as session:
            row = session.get(ImageEcomAssistTask, task_id)
            if row:
                session.delete(row)


def test_ecom_assist_task_streams_incremental_delta_events():
    username = f"ecom_sse_delta_{uuid.uuid4().hex[:8]}"
    password = "SseIncremental12345"
    user = create_user(username, hash_password(password), status="approved")
    update_user_credentials(user["id"], modules=["image"], store_modules=[])
    task_id = uuid.uuid4().hex
    with SessionLocal.begin() as session:
        session.add(ImageEcomAssistTask(
            id=task_id,
            owner_id=user["id"],
            action="chat",
            status="running",
            payload_json=json.dumps({"_event_seq": 0}),
            result_json="",
        ))
    image_ecom._seed_assist_task_seq(task_id, 0)

    class FakeRequest:
        headers: dict[str, str] = {}

        async def is_disconnected(self) -> bool:
            return False

    async def scenario() -> None:
        response = await stream_image_ecom_assist_task(
            task_id,
            FakeRequest(),
            after=0,
            user=user,
        )
        iterator = response.body_iterator
        pending_delta = asyncio.create_task(iterator.__anext__())
        await asyncio.sleep(0.08)
        image_ecom._publish_assist_text_delta(task_id, "第一段")
        delta_chunk = await asyncio.wait_for(pending_delta, 2)
        assert "id: 1" in delta_chunk
        assert "event: text_delta" in delta_chunk
        assert '"delta": "第一段"' in delta_chunk

        pending_done = asyncio.create_task(iterator.__anext__())
        with SessionLocal.begin() as session:
            row = session.get(ImageEcomAssistTask, task_id)
            row.status = "succeeded"
            row.finished_at = image_studio.now()
            row.result_json = json.dumps({
                "mode": "chat",
                "reply": "第一段",
                "slots": [],
                "product": {},
                "style_lock": {},
            }, ensure_ascii=False)
        snapshot = image_ecom.get_assist_task(user["id"], task_id)
        image_ecom._publish_assist_task_event(task_id, "done", snapshot)
        done_chunk = await asyncio.wait_for(pending_done, 2)
        assert "id: 2" in done_chunk
        assert "event: done" in done_chunk
        assert '"reply": "第一段"' in done_chunk
        await iterator.aclose()

    try:
        asyncio.run(scenario())
    finally:
        with SessionLocal.begin() as session:
            row = session.get(ImageEcomAssistTask, task_id)
            if row:
                session.delete(row)
        with image_ecom._ASSIST_TASK_STREAM_LOCK:
            image_ecom._ASSIST_TASK_EVENT_SEQ.pop(task_id, None)
            image_ecom._ASSIST_TASK_HEARTBEAT.pop(task_id, None)
            image_ecom._ASSIST_TASK_STREAM_TEXT.pop(task_id, None)
            image_ecom._ASSIST_TASK_CANCEL_EVENTS.pop(task_id, None)
            image_ecom._ASSIST_TASK_EVENT_LOG.pop(task_id, None)


def test_image_job_streams_tool_call_result_and_file_output(monkeypatch):
    username = "image_sse_owner"
    password = "{{SECRET_7m2q9x4v}}"
    user = create_user(username, hash_password(password), status="approved")
    update_user_credentials(user["id"], modules=["image"], store_modules=[])
    channel = image_studio.save_channel({
        "name": "SSE Fake 渠道",
        "provider": "fake",
        "model": "sse-fake-model",
        "priority": 1,
    })
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    job = image_studio.create_job(user["id"], {
        "prompt": "clean studio product image",
        "size": "1:1",
        "output_format": "png",
        "count": 1,
    })
    with SessionLocal.begin() as session:
        row = session.get(ImageJob, job["id"])
        row.status = "succeeded"
        row.progress = 100
        row.finished_at = image_studio.now()
    try:
        with TestClient(app) as client:
            _login(client, username, password)
            response = client.get(f"/api/image-jobs/{job['id']}/events")
            assert response.status_code == 200, response.text
            assert response.headers["content-type"].startswith("text/event-stream")
            assert "event: tool_call" in response.text
            assert "event: tool_result" in response.text
            assert "event: file_output" in response.text
            assert "event: done" in response.text
    finally:
        image_studio.delete_job(job["id"], user["id"])
        image_studio.delete_channel(channel["id"])
