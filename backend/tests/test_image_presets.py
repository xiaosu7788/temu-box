from fastapi.testclient import TestClient

from app.database import create_user, update_user_credentials
from app.main import app
from app.services.auth import hash_password
from app.services import image_studio


def _make_user(username: str):
    password = "ImagePresetUser12345"
    user = create_user(username, hash_password(password), status="approved")
    update_user_credentials(user["id"], modules=["image"], store_modules=[])
    return user, password


def _login(client: TestClient, username: str, password: str):
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text


def _preset_payload(name: str, prompt: str = "白底产品摄影"):
    return {
        "name": name,
        "prompt": prompt,
        "negative_prompt": "模糊",
        "model": "test-model",
        "size": "3:2",
        "quality": "high",
        "output_format": "webp",
        "count": 2,
        "references": ["must-not-be-saved"],
        "mask_upload_id": "must-not-be-saved",
    }


def test_image_preset_crud_and_system_presets():
    _user, password = _make_user("image_preset_owner")
    with TestClient(app) as client:
        _login(client, "image_preset_owner", password)

        items = client.get("/api/image-presets").json()["items"]
        assert {item["name"] for item in items if item["system"]} == {
            "写实摄影", "精致插画", "电商产品图", "人物肖像", "活动海报",
        }

        created = client.post("/api/image-presets", json=_preset_payload("商品主图"))
        assert created.status_code == 201, created.text
        preset = created.json()
        assert preset["system"] is False
        assert preset["count"] == 2
        assert preset["size"] == "3:2"
        assert "references" not in preset
        assert "mask_upload_id" not in preset

        updated = client.put(
            f"/api/image-presets/{preset['id']}",
            json=_preset_payload("产品主图 v2", "磨砂材质的白色产品"),
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["name"] == "产品主图 v2"
        assert updated.json()["prompt"] == "磨砂材质的白色产品"

        listed = client.get("/api/image-presets").json()["items"]
        assert sum(item["id"] == preset["id"] for item in listed) == 1
        assert client.delete(f"/api/image-presets/{preset['id']}").status_code == 200
        assert client.delete(f"/api/image-presets/{preset['id']}").status_code == 404


def test_image_presets_are_user_scoped_and_duplicate_names_are_rejected():
    _owner, owner_password = _make_user("image_preset_private_owner")
    _other, other_password = _make_user("image_preset_private_other")
    with TestClient(app) as client:
        _login(client, "image_preset_private_owner", owner_password)
        first = client.post("/api/image-presets", json=_preset_payload("产品图")).json()
        second = client.post("/api/image-presets", json=_preset_payload("人像")).json()

        collision = client.put(
            f"/api/image-presets/{first['id']}",
            json=_preset_payload("人像"),
        )
        assert collision.status_code == 409

        _login(client, "image_preset_private_other", other_password)
        listed = client.get("/api/image-presets").json()["items"]
        assert all(item["id"] not in {first["id"], second["id"]} for item in listed)
        assert client.put(f"/api/image-presets/{first['id']}", json=_preset_payload("越权修改")).status_code == 409
        assert client.delete(f"/api/image-presets/{first['id']}").status_code == 404


def test_system_presets_cannot_be_updated_or_deleted():
    user, password = _make_user("image_preset_system_user")
    with TestClient(app) as client:
        _login(client, "image_preset_system_user", password)
        response = client.put(
            "/api/image-presets/system:product",
            json=_preset_payload("覆盖系统预设"),
        )
        assert response.status_code == 409
        assert client.delete("/api/image-presets/system:product").status_code == 404

    assert image_studio.delete_preset("system:product", user["id"]) is False
