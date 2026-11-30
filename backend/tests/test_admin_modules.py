"""后台管理权限（`users.admin_modules`）的语义与接口校验。

覆盖三件容易出错的事：
1. 空 = **没有**后台权限（不能像业务模块那样给默认值兜底）；
2. `users` / `system` 不允许下放（否则等于能给自己提权）；
3. 判定是「按接口路径映射模块」，拿到 inventory 权限的人进不了用户管理。
"""

from fastapi.testclient import TestClient

from app.database import create_user
from app.main import app
from app.services import permissions
from app.services.auth import hash_password


# ==================== 纯语义 ====================
def test_unconfigured_means_no_admin_access():
    """未配置 = 没有任何后台权限。这点与 modules 的「未配置走默认」必须不同。"""
    assert permissions.admin_modules_of({"role": "user"}) == []
    assert permissions.admin_modules_of({"role": "user", "admin_modules": "[]"}) == []


def test_admin_role_is_always_full():
    assert permissions.admin_modules_of({"role": "admin"}) == permissions.ADMIN_MODULE_KEYS


def test_admin_only_keys_cannot_be_stored():
    """users/system 传进来也要丢掉，避免借用户管理给自己提权。"""
    assert permissions.admin_modules_for_storage(["users", "system", "inventory"]) == ["inventory"]
    assert permissions.admin_modules_for_storage(["users", "system"]) == []


def test_wildcard_expands_to_grantable_only():
    keys = permissions.admin_modules_of({"role": "user", "admin_modules": '["*"]'})
    assert keys == permissions.GRANTABLE_ADMIN_KEYS
    assert "users" not in keys
    assert "system" not in keys


def test_unknown_keys_are_dropped():
    assert permissions.admin_modules_for_storage(["inventory", "not_a_module"]) == ["inventory"]


def test_resolve_admin_module_by_path():
    assert permissions.resolve_admin_module("/api/admin/inventory/items") == "inventory"
    assert permissions.resolve_admin_module("/api/admin/half-headcost/SKU1") == "inventory"
    assert permissions.resolve_admin_module("/api/admin/weight-headcost") == "inventory"
    assert permissions.resolve_admin_module("/api/admin/categories/A") == "categories"
    assert permissions.resolve_admin_module("/api/admin/settings") == "settings"
    assert permissions.resolve_admin_module("/api/admin/system-settings") == "system"
    assert permissions.resolve_admin_module("/api/admin/users/3") == "users"
    assert permissions.resolve_admin_module("/api/admin/store-users") == "store_users"
    assert permissions.resolve_admin_module("/api/admin/store-sessions") == "store_users"
    assert permissions.resolve_admin_module("/api/admin/store-logs") == "store_center"
    assert permissions.resolve_admin_module("/api/admin/kefu-actions") == "store_center"
    assert permissions.resolve_admin_module("/api/admin/audit-logs") == "store_center"
    assert permissions.resolve_admin_module("/api/admin/activity-tasks") == "tasks"
    assert permissions.resolve_admin_module("/api/admin/maintenance/purge") == "system"
    assert permissions.resolve_admin_module("/api/admin/update/rollback") == "system"
    # 未登记的后台路径必须返回 None（调用方会拒绝）
    assert permissions.resolve_admin_module("/api/admin/not-registered") is None
    assert permissions.resolve_admin_module("/api/version") is None


def test_catalog_exposes_admin_modules():
    catalog = permissions.catalog()
    assert [m["key"] for m in catalog["admin_modules"]] == permissions.ADMIN_MODULE_KEYS
    assert set(catalog["admin_only"]) == {"users", "system"}


def test_snapshot_reports_raw_and_effective():
    user = {"role": "user", "admin_modules": '["inventory"]', "modules": "[]", "categories": '["*"]'}
    snap = permissions.snapshot_for_admin(user)
    assert snap["admin_modules"] == ["inventory"]
    assert snap["admin_modules_all"] is False
    assert snap["effective_admin_modules"] == ["inventory"]
    assert snap["effective_modules"] == permissions.DEFAULT_USER_MODULES


def test_snapshot_translates_wildcard():
    snap = permissions.snapshot_for_admin({"role": "user", "admin_modules": '["*"]'})
    assert snap["admin_modules"] == []
    assert snap["admin_modules_all"] is True
    assert snap["effective_admin_modules"] == permissions.GRANTABLE_ADMIN_KEYS


# ==================== 接口层 ====================
def _login(client: TestClient, username: str, password: str) -> None:
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text


def test_grant_inventory_admin_module_end_to_end():
    with TestClient(app) as client:
        create_user("adm_root", hash_password("root-pass-12345"), role="admin", status="approved")
        target = create_user(
            "adm_ops", hash_password("ops-pass-12345"), role="user", status="approved", categories=["*"]
        )

        _login(client, "adm_root", "root-pass-12345")
        response = client.patch(f"/api/admin/users/{target['id']}", json={"admin_modules": ["inventory"]})
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["admin_modules"] == ["inventory"]
        assert payload["effective_admin_modules"] == ["inventory"]

        # 换成被授权的用户
        _login(client, "adm_ops", "ops-pass-12345")
        assert client.get("/api/admin/inventory").status_code == 200
        # 只给了库存，其余后台页面必须 403
        assert client.get("/api/admin/users").status_code == 403
        assert client.get("/api/admin/monitoring").status_code == 403
        # /api/auth/me 要带上后台权限，前端才能渲染导航
        assert client.get("/api/auth/me").json()["admin_modules"] == ["inventory"]


def test_admin_only_modules_cannot_be_granted_via_api():
    with TestClient(app) as client:
        create_user("adm_root2", hash_password("root-pass-12345"), role="admin", status="approved")
        target = create_user("adm_ops2", hash_password("ops-pass-12345"), role="user", status="approved")

        _login(client, "adm_root2", "root-pass-12345")
        payload = client.patch(
            f"/api/admin/users/{target['id']}", json={"admin_modules": ["users", "system"]}
        ).json()
        assert payload["admin_modules"] == []
        assert payload["effective_admin_modules"] == []

        # 收回后再登录，后台一个页面都进不去
        _login(client, "adm_ops2", "ops-pass-12345")
        assert client.get("/api/admin/inventory").status_code == 403


def test_clear_admin_modules():
    with TestClient(app) as client:
        create_user("adm_root3", hash_password("root-pass-12345"), role="admin", status="approved")
        target = create_user("adm_ops3", hash_password("ops-pass-12345"), role="user", status="approved")

        _login(client, "adm_root3", "root-pass-12345")
        client.patch(f"/api/admin/users/{target['id']}", json={"admin_modules": ["tasks", "monitoring"]})

        cleared = client.patch(f"/api/admin/users/{target['id']}", json={"admin_modules": []}).json()
        assert cleared["admin_modules"] == []
        assert cleared["effective_admin_modules"] == []


def test_bulk_grant_admin_modules():
    with TestClient(app) as client:
        create_user("adm_root4", hash_password("root-pass-12345"), role="admin", status="approved")
        a = create_user("adm_bulk_a", hash_password("ops-pass-12345"), role="user", status="approved")
        b = create_user("adm_bulk_b", hash_password("ops-pass-12345"), role="user", status="approved")

        _login(client, "adm_root4", "root-pass-12345")
        response = client.patch(
            "/api/admin/users/bulk",
            json={"user_ids": [a["id"], b["id"]], "admin_modules": ["categories", "regions"]},
        )
        assert response.status_code == 200, response.text
        for item in response.json()["items"]:
            assert item["effective_admin_modules"] == ["categories", "regions"]
