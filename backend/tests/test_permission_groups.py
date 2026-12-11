"""管理员权限组：全局共享的权限快照，不绑定用户或公司。"""

from fastapi.testclient import TestClient

from app.database import create_user, list_users
from app.main import app
from app.services.auth import hash_password

ADMIN_PASSWORD = "{{SECRET_bucjbwzo}}"
USER_PASSWORD = "{{SECRET_07ttuiqw}}"
SNAPSHOT = {
    "modules": ["orders", "activities", "not-a-module"],
    "store_modules": ["store", "goods", "not-a-store-module"],
    "categories": ["A", "removed-category", "*"],
    "admin_modules": ["inventory", "half_headcost", "users", "system", "companies", "not-admin"],
}


def _make_user(username: str, password: str, *, role: str = "user", admin_modules=None):
    user = create_user(
        username,
        hash_password(password),
        role=role,
        status="approved",
        categories=["A"],
    )
    if admin_modules:
        from app.database import update_user_credentials

        update_user_credentials(user["id"], admin_modules=admin_modules)
    return user


def _login(client: TestClient, username: str, password: str):
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text


def test_permission_group_crud_normalizes_privileged_and_invalid_keys():
    admin = _make_user("pg_admin", ADMIN_PASSWORD, role="admin")
    payload = {"name": "活动运营", "description": "活动与库存权限", "permissions": SNAPSHOT}

    with TestClient(app) as client:
        _login(client, admin["username"], ADMIN_PASSWORD)
        created = client.post("/api/admin/permission-groups", json=payload)
        assert created.status_code == 201, created.text
        group = created.json()
        assert group["permissions"] == {
            "modules": ["orders", "activities", "store"],
            "store_modules": ["goods"],
            "categories": ["*"],
            # 后台超级管理员能力不能由权限组下放
            "admin_modules": ["inventory", "half_headcost"],
        }

        listed = client.get("/api/admin/permission-groups").json()["items"]
        created_group = next(item for item in listed if item["id"] == group["id"])
        assert created_group["permissions"] == group["permissions"]
        duplicate = client.post("/api/admin/permission-groups", json=payload)
        assert duplicate.status_code == 409

        updated = client.put(
            f"/api/admin/permission-groups/{group['id']}",
            json={"name": "活动运营新版", "description": "更新说明", "permissions": {**SNAPSHOT, "categories": ["A"]}},
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["name"] == "活动运营新版"
        assert updated.json()["permissions"]["categories"] == ["A"]

        conflict = client.post(
            "/api/admin/permission-groups",
            json={"name": "活动运营新版", "description": "", "permissions": SNAPSHOT},
        )
        assert conflict.status_code == 409

        assert client.delete(f"/api/admin/permission-groups/{group['id']}").status_code == 200
        remaining = client.get("/api/admin/permission-groups").json()["items"]
        assert all(item["id"] != group["id"] for item in remaining)
        assert client.delete(f"/api/admin/permission-groups/{group['id']}").status_code == 404


def test_permission_groups_only_true_admin_can_manage():
    root = _make_user("pg_root", ADMIN_PASSWORD, role="admin")
    delegated = _make_user("pg_delegated", USER_PASSWORD, admin_modules=["users"])
    with TestClient(app) as client:
        _login(client, root["username"], ADMIN_PASSWORD)
        created = client.post(
            "/api/admin/permission-groups",
            json={"name": "仅管理员可建", "description": "", "permissions": {"modules": ["orders"]}},
        )
        assert created.status_code == 201
        group_id = created.json()["id"]

        _login(client, delegated["username"], USER_PASSWORD)
        assert client.get("/api/admin/permission-groups").status_code == 403
        assert client.post(
            "/api/admin/permission-groups",
            json={"name": "越权组", "description": "", "permissions": {"modules": ["orders"]}},
        ).status_code == 403
        assert client.put(
            f"/api/admin/permission-groups/{group_id}",
            json={"name": "改名", "description": "", "permissions": {"modules": []}},
        ).status_code == 403
        assert client.delete(f"/api/admin/permission-groups/{group_id}").status_code == 403


def test_permission_group_is_snapshot_and_does_not_change_user_scope():
    admin = _make_user("pg_snapshot_admin", ADMIN_PASSWORD, role="admin")
    user = _make_user("pg_snapshot_user", USER_PASSWORD)

    with TestClient(app) as client:
        _login(client, admin["username"], ADMIN_PASSWORD)
        group = client.post(
            "/api/admin/permission-groups",
            json={
                "name": "店铺查询",
                "description": "",
                "permissions": {
                    "modules": ["orders", "store"],
                    "store_modules": ["goods"],
                    "categories": ["*"],
                    "admin_modules": ["inventory"],
                },
            },
        ).json()

        # 模拟「载入草稿后点击保存」的常规用户权限更新；组接口没有用户绑定关系。
        saved = client.patch(
            f"/api/admin/users/{user['id']}",
            json=group["permissions"],
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["effective_modules"] == ["orders", "store"]
        assert saved.json()["effective_store_modules"] == ["goods"]
        assert saved.json()["categories_all"] is True
        assert saved.json()["effective_admin_modules"] == ["inventory"]
        assert saved.json()["company_id"] == user["company_id"]

        before = next(row for row in list_users() if row["id"] == user["id"])
        client.put(
            f"/api/admin/permission-groups/{group['id']}",
            json={"name": "店铺查询", "description": "后续改组", "permissions": {"modules": ["activities"]}},
        )
        after = next(row for row in list_users() if row["id"] == user["id"])
        assert after["modules"] == before["modules"]
        assert after["store_modules"] == before["store_modules"]
        assert after["categories"] == before["categories"]
        assert after["admin_modules"] == before["admin_modules"]
