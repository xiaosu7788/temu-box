"""权限面板的语义测试：模块 / 店铺二级 / 品类范围。

重点守住三件事：
1. 「未配置」和「显式全关」必须区分开（空数组 = 显式全关，不能退化成默认）；
2. 品类 `*` = 全部品类，包含以后新增的；
3. 批量接口能一次设完权限，且和老字段 store_access 保持同步。
"""
from fastapi.testclient import TestClient

from app.database import create_user, list_users
from app.main import app
from app.services import permissions
from app.services.auth import hash_password
from app.services.categories import create_category, delete_category


def _login(client: TestClient, username: str, password: str) -> None:
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text


def _admin(username: str = "perm_admin") -> dict:
    return create_user(username, hash_password("pass-admin-9"), role="admin", status="approved")


def _user(username: str) -> dict:
    return create_user(username, hash_password("pass-user-9"), status="approved", categories=["A"])


def _row(user_id: int) -> dict:
    return next(item for item in list_users() if item["id"] == user_id)


def test_unconfigured_modules_fall_back_to_project_defaults():
    """历史用户 modules 为空 = 未配置 → 生效值仍是默认四件套（不能把老用户锁死）。"""
    user = _user("perm_unconfigured")
    assert user["modules"] == []
    assert permissions.modules_of(user) == permissions.DEFAULT_USER_MODULES
    assert "store" not in permissions.modules_of(user)


def test_empty_module_list_means_no_permission():
    """权限面板把模块全部关掉 → 存哨兵，生效值为空，接口 403。"""
    admin = _admin()
    target = _user("perm_none")
    with TestClient(app) as client:
        _login(client, admin["username"], "pass-admin-9")
        response = client.patch(f"/api/admin/users/{target['id']}", json={"modules": []})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["modules"] == []
        assert body["modules_configured"] is True
        assert body["effective_modules"] == []
        # 落库的是哨兵，不是空数组 —— 否则重启后又变回「未配置 = 默认全开」
        assert _row(target["id"])["modules"] == [permissions.NONE_MARKER]

        client.post("/api/auth/logout")
        _login(client, "perm_none", "pass-user-9")
        me = client.get("/api/auth/me").json()
        assert me["modules"] == []
        assert me["store_modules"] == []
        blocked = client.get("/api/inventory/status")
        assert blocked.status_code == 403
        assert "库存管理" in blocked.json()["detail"]


def test_store_submodules_empty_means_none():
    """店铺管理开着但二级全部关掉 → 店铺入口还在，里面一页都没有。"""
    admin = _admin("perm_admin_store")
    target = _user("perm_store_none")
    with TestClient(app) as client:
        _login(client, admin["username"], "pass-admin-9")
        granted = client.patch(
            f"/api/admin/users/{target['id']}",
            json={"modules": ["store"], "store_modules": []},
        )
        assert granted.status_code == 200, granted.text
        body = granted.json()
        assert body["modules"] == ["store"]
        assert body["store_modules"] == []
        assert body["store_enabled"] is True
        assert body["effective_store_modules"] == []
        assert permissions.has_store_module(_row(target["id"]), "goods") is False
        # 一级还在，二级没了
        assert permissions.has_module(_row(target["id"]), "store") is True


def test_store_submodules_unconfigured_means_all():
    """只给一级 store、不动二级 → 沿用老行为：四个二级全开。"""
    admin = _admin("perm_admin_store_all")
    target = _user("perm_store_all")
    with TestClient(app) as client:
        _login(client, admin["username"], "pass-admin-9")
        granted = client.patch(f"/api/admin/users/{target['id']}", json={"modules": ["store"]})
        assert granted.status_code == 200, granted.text
        assert granted.json()["store_modules_configured"] is False
        assert set(granted.json()["effective_store_modules"]) == set(permissions.STORE_MODULE_KEYS)


def test_categories_wildcard_covers_new_categories():
    """`*` = 全部品类（含以后新增），保证新建品类不用回头补勾选。"""
    admin = _admin("perm_admin_cat")
    target = _user("perm_cat_all")
    create_category({"code": "PERMWILD", "name": "权限通配品类", "template_type": "no_set"})
    try:
        with TestClient(app) as client:
            _login(client, admin["username"], "pass-admin-9")
            response = client.patch(f"/api/admin/users/{target['id']}", json={"categories": ["*"]})
            assert response.status_code == 200, response.text
            assert response.json()["categories_all"] is True
            assert response.json()["categories"] == []
            assert _row(target["id"])["categories"] == [permissions.ALL_CATEGORIES]

            client.post("/api/auth/logout")
            _login(client, "perm_cat_all", "pass-user-9")
            codes = [c["code"] for c in client.get("/api/categories").json()["items"]]
            assert "PERMWILD" in codes and "A" in codes
    finally:
        delete_category("PERMWILD")


def test_unknown_category_code_is_dropped():
    admin = _admin("perm_admin_cat_bad")
    target = _user("perm_cat_bad")
    with TestClient(app) as client:
        _login(client, admin["username"], "pass-admin-9")
        response = client.patch(f"/api/admin/users/{target['id']}", json={"categories": ["A", "NOT_EXIST"]})
        assert response.status_code == 200, response.text
        assert response.json()["categories"] == ["A"]


def test_bulk_update_sets_permissions_for_many_users():
    admin = _admin("perm_admin_bulk")
    first = _user("perm_bulk_1")
    second = _user("perm_bulk_2")
    with TestClient(app) as client:
        _login(client, admin["username"], "pass-admin-9")
        response = client.patch(
            "/api/admin/users/bulk",
            json={
                "user_ids": [first["id"], second["id"]],
                "modules": ["orders", "inventory"],
                "categories": ["*"],
            },
        )
        assert response.status_code == 200, response.text
        items = response.json()["items"]
        assert {tuple(item["modules"]) for item in items} == {("orders", "inventory")}
        assert {item["store_access"] for item in items} == {False}
        assert {item["categories_all"] for item in items} == {True}
        for item in items:
            assert permissions.modules_of(_row(item["id"])) == ["orders", "inventory"]


def test_bulk_update_requires_at_least_one_field():
    admin = _admin("perm_admin_bulk_empty")
    target = _user("perm_bulk_empty")
    with TestClient(app) as client:
        _login(client, admin["username"], "pass-admin-9")
        response = client.patch("/api/admin/users/bulk", json={"user_ids": [target["id"]]})
        assert response.status_code == 400


def test_admin_list_exposes_permission_snapshot():
    """/api/admin/users 直接给权限快照，列表页不用自己猜「未配置」还是「显式全关」。"""
    admin = _admin("perm_admin_list")
    unconfigured = _user("perm_list_unconfigured")
    with TestClient(app) as client:
        _login(client, admin["username"], "pass-admin-9")
        items = client.get("/api/admin/users").json()["items"]
        mine = next(item for item in items if item["modules_configured"] is False and item["id"] == unconfigured["id"])
        assert mine["effective_modules"] == permissions.DEFAULT_USER_MODULES
        assert mine["categories"] == ["A"]
        assert mine["categories_all"] is False
        assert mine["store_enabled"] is False


def test_catalog_is_self_describing():
    """权限面板的元数据由后端下发：新增模块只改一处。"""
    catalog = permissions.catalog()
    assert [m["key"] for m in catalog["modules"]] == permissions.MODULE_KEYS
    assert all(m.get("desc") and m.get("group") for m in catalog["modules"])
    assert all(s.get("desc") for s in catalog["store_modules"])
    template_keys = {t["key"] for t in catalog["templates"]}
    assert {"full", "biz", "activity", "store"} == template_keys
    full = next(t for t in catalog["templates"] if t["key"] == "full")
    assert full["modules"] == permissions.MODULE_KEYS
    assert full["store_modules"] == permissions.STORE_MODULE_KEYS
