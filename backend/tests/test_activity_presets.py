"""活动 ID 利润预设：用户存自己的「ID → 利润调整」条件，下次一键套用。"""

from fastapi.testclient import TestClient

from app.database import create_company, create_user
from app.main import app
from app.services.auth import hash_password

RULES = [
    {"id_type": "SPU", "id": "1169783790", "profit": 5},
    {"id_type": "SKU", "id": "5878227564", "profit": -2.5},
]


def _login(client: TestClient, username: str, password: str) -> None:
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text


def _make_user(username: str, password: str):
    return create_user(username, hash_password(password), status="approved", categories=["*"])


def test_preset_crud_roundtrip():
    """保存 → 列表 → 覆盖 → 删除。"""
    _make_user("preset_user", "UserPass12345")
    with TestClient(app) as client:
        _login(client, "preset_user", "UserPass12345")

        assert client.get("/api/activities/profit-presets").json()["items"] == []

        created = client.post("/api/activities/profit-presets", json={"name": "主推款", "rules": RULES})
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["name"] == "主推款"
        assert [rule["id_type"] for rule in body["rules"]] == ["SPU", "SKU"]
        assert body["rules"][0]["profit"] == 5

        listed = client.get("/api/activities/profit-presets").json()["items"]
        assert [item["name"] for item in listed] == ["主推款"]

        # 同名再存 = 覆盖，不报错也不新增
        updated = client.post(
            "/api/activities/profit-presets",
            json={"name": "主推款", "rules": [{"id_type": "SKU", "id": "111", "profit": 9}]},
        )
        assert updated.status_code == 201
        assert updated.json()["id"] == body["id"]
        assert len(updated.json()["rules"]) == 1
        assert len(client.get("/api/activities/profit-presets").json()["items"]) == 1

        # 按 id 更新
        put = client.put(f"/api/activities/profit-presets/{body['id']}", json={"name": "主推款 v2", "rules": RULES})
        assert put.status_code == 200, put.text
        assert put.json()["name"] == "主推款 v2"

        assert client.delete(f"/api/activities/profit-presets/{body['id']}").status_code == 200
        assert client.get("/api/activities/profit-presets").json()["items"] == []
        # 重复删除 → 404
        assert client.delete(f"/api/activities/profit-presets/{body['id']}").status_code == 404


def test_preset_validation():
    _make_user("preset_bad", "UserPass12345")
    with TestClient(app) as client:
        _login(client, "preset_bad", "UserPass12345")

        assert client.post("/api/activities/profit-presets", json={"name": "  ", "rules": RULES}).status_code == 400
        assert client.post("/api/activities/profit-presets", json={"name": "x" * 61, "rules": RULES}).status_code == 400
        empty = client.post("/api/activities/profit-presets", json={"name": "空", "rules": []})
        assert empty.status_code == 400
        assert "至少" in empty.json()["detail"]
        bad_type = client.post(
            "/api/activities/profit-presets",
            json={"name": "类型错", "rules": [{"id_type": "ABC", "id": "1", "profit": 1}]},
        )
        assert bad_type.status_code == 400
        assert "SPU" in bad_type.json()["detail"]


def test_preset_rename_collision_returns_400():
    """改名撞上自己的另一条预设要报 400，而不是撞唯一约束变成 500。"""
    _make_user("preset_rename", "UserPass12345")
    with TestClient(app) as client:
        _login(client, "preset_rename", "UserPass12345")
        first = client.post("/api/activities/profit-presets", json={"name": "甲", "rules": RULES}).json()
        client.post("/api/activities/profit-presets", json={"name": "乙", "rules": RULES})

        conflict = client.put(f"/api/activities/profit-presets/{first['id']}", json={"name": "乙", "rules": RULES})
        assert conflict.status_code == 400
        assert "同名" in conflict.json()["detail"]

        # 改成没人用的名字正常成功
        ok = client.put(f"/api/activities/profit-presets/{first['id']}", json={"name": "丙", "rules": RULES})
        assert ok.status_code == 200, ok.text
        assert ok.json()["name"] == "丙"
        # 改名后两条都在
        assert len(client.get("/api/activities/profit-presets").json()["items"]) == 2


def test_preset_is_per_user_and_per_company():
    """预设跟着人走：别人看不到、删不掉；换公司也看不到。"""
    alpha = create_company("preset-alpha", "预设A公司")
    beta = create_company("preset-beta", "预设B公司")
    owner = create_user("preset_owner", hash_password("UserPass12345"), status="approved", categories=["*"], company_id=alpha["id"])
    other = create_user("preset_other", hash_password("UserPass12345"), status="approved", categories=["*"], company_id=alpha["id"])

    with TestClient(app) as client:
        _login(client, "preset_owner", "UserPass12345")
        created = client.post("/api/activities/profit-presets", json={"name": "我的", "rules": RULES})
        assert created.status_code == 201
        preset_id = created.json()["id"]

        # 同公司另一个用户看不到、也删不掉
        _login(client, "preset_other", "UserPass12345")
        assert client.get("/api/activities/profit-presets").json()["items"] == []
        assert client.delete(f"/api/activities/profit-presets/{preset_id}").status_code == 404

        # 切到别家公司再看（管理员视角才会带 X-Company-Id，这里用 owner 模拟）
        _login(client, "preset_owner", "UserPass12345")
        assert len(client.get("/api/activities/profit-presets").json()["items"]) == 1

    # 直接查库确认归属：company_id 落在 A 公司
    from app.database import list_activity_profit_presets

    assert len(list_activity_profit_presets(owner["id"], alpha["id"])) == 1
    assert list_activity_profit_presets(owner["id"], beta["id"]) == []
    assert list_activity_profit_presets(other["id"], alpha["id"]) == []