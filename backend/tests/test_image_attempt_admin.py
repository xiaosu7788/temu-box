from fastapi.testclient import TestClient

from app.database import ImageJobAttempt, SessionLocal, create_user
from app.main import app
from app.services import image_studio
from app.services.auth import hash_password


def test_admin_can_search_persisted_image_attempts(monkeypatch):
    admin = create_user("image_attempt_admin", hash_password("ImageAttemptAdmin12345"), role="admin", status="approved")
    channel = image_studio.save_channel({
        "name": "调用记录测试渠道",
        "provider": "fake",
        "model": "attempt-admin-model",
        "priority": 0,
    })
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    job_id = None
    try:
        job = image_studio.create_job(admin["id"], {"prompt": "后台调用记录检索样例"})
        job_id = job["id"]
        image_studio._run_job(job_id)

        with TestClient(app) as client:
            login = client.post("/api/auth/login", json={"username": admin["username"], "password": "ImageAttemptAdmin12345"})
            assert login.status_code == 200
            response = client.get("/api/admin/image/attempts", params={"query": "后台调用记录检索样例", "status": "succeeded"})
            assert response.status_code == 200, response.text
            payload = response.json()
            assert payload["total"] == 1
            assert payload["items"][0]["job_id"] == job_id
            assert payload["items"][0]["username"] == admin["username"]
            assert payload["items"][0]["provider"] == "fake"
            assert payload["items"][0]["model"] == "attempt-admin-model"

            denied_user = create_user("image_attempt_denied", hash_password("ImageAttemptDenied12345"), status="approved")
            denied_login = client.post("/api/auth/login", json={"username": denied_user["username"], "password": "ImageAttemptDenied12345"})
            assert denied_login.status_code == 200
            assert client.get("/api/admin/image/attempts").status_code == 403
    finally:
        if job_id:
            image_studio.delete_job(job_id, admin["id"])
            with SessionLocal.begin() as session:
                session.query(ImageJobAttempt).filter(ImageJobAttempt.job_id == job_id).delete(synchronize_session=False)
        image_studio.delete_channel(channel["id"])
