import json
import uuid

from fastapi.testclient import TestClient

from app.database import ImageEcomAssistTask, ImageJob, SessionLocal, create_user, update_user_credentials
from app.main import app
from app.services.auth import hash_password
from app.services import image_studio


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
            response = client.get(f"/api/image/ecom/assist/tasks/{task_id}/events")
            assert response.status_code == 200, response.text
            assert response.headers["content-type"].startswith("text/event-stream")
            assert "event: done" in response.text
            assert "已完成" in response.text
            assert "get_template" in response.text
            assert '"events":' in response.text
    finally:
        with SessionLocal.begin() as session:
            row = session.get(ImageEcomAssistTask, task_id)
            if row:
                session.delete(row)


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
