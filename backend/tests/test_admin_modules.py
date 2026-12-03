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
    # 头程名单从「库存管理」拆成独立后台权限
    assert permissions.resolve_admin_module("/api/admin/half-headcost/SKU1") == "half_headcost"
    assert permissions.resolve_admin_module("/api/admin/weight-headcost") == "weight_headcost"
    assert permissions.resolve_admin_module("/api/half-headcost") == "half_headcost"
    assert permissions.resolve_admin_module("/api/weight-headcost/SKU1") == "weight_headcost"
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
    # companies 与 users/system 同级：能改用户归属的数据域，等于能切换别人看到哪家公司的数据
    assert set(catalog["admin_only"]) == {"users", "system", "companies"}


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


# ==================== 后台权限 × 品类范围 ====================
def test_inventory_admin_scoped_to_granted_categories():
    """只给「品类 A」+后台库存权限：能管库存类目 A，碰不到 B。

    品类通过 `Category.inventory_category` 映射到库存类目（默认同名）。
    """
    with TestClient(app) as client:
        create_user("scope_root", hash_password("root-pass-12345"), role="admin", status="approved")
        target = create_user(
            "scope_ops", hash_password("ops-pass-12345"), role="user", status="approved", categories=["A"]
        )

        _login(client, "scope_root", "root-pass-12345")
        client.patch(f"/api/admin/users/{target['id']}", json={"admin_modules": ["inventory"]})

        _login(client, "scope_ops", "ops-pass-12345")
        # 授权范围内：放行
        assert client.get("/api/admin/inventory?inventory_category=A").status_code == 200
        # 越界：后台模块有权限、品类没有 → 403 且提示库存类目
        denied = client.get("/api/admin/inventory?inventory_category=B")
        assert denied.status_code == 403
        assert "B" in denied.json()["detail"]


def test_inventory_admin_cannot_touch_other_category_items():
    """新增/删除库存明细也要受库存类目约束。"""
    with TestClient(app) as client:
        create_user("scope_root2", hash_password("root-pass-12345"), role="admin", status="approved")
        target = create_user(
            "scope_ops2", hash_password("ops-pass-12345"), role="user", status="approved", categories=["A"]
        )

        _login(client, "scope_root2", "root-pass-12345")
        client.patch(f"/api/admin/users/{target['id']}", json={"admin_modules": ["inventory"]})

        _login(client, "scope_ops2", "ops-pass-12345")
        response = client.post(
            "/api/admin/inventory/items",
            json={"sku": "SCOPE-TEST-1", "price": 10, "set_type": "单品", "inventory_category": "B"},
        )
        assert response.status_code == 403
        assert "B" in response.json()["detail"]


def test_inventory_category_config_requires_unrestricted_scope():
    """库存类目定义是全局配置：限品类的用户不能增删。"""
    with TestClient(app) as client:
        create_user("scope_root3", hash_password("root-pass-12345"), role="admin", status="approved")
        target = create_user(
            "scope_ops3", hash_password("ops-pass-12345"), role="user", status="approved", categories=["A"]
        )

        _login(client, "scope_root3", "root-pass-12345")
        client.patch(f"/api/admin/users/{target['id']}", json={"admin_modules": ["inventory"]})

        _login(client, "scope_ops3", "ops-pass-12345")
        created = client.post(
            "/api/admin/inventory/categories",
            json={"key": "ZZ", "label": "ZZ 类目", "price_max": 100},
        )
        assert created.status_code == 403
        assert "全局配置" in created.json()["detail"]


def test_admin_inventory_upload_path_is_reachable_for_grantee():
    """后台库存的上传/预览走 /api/inventory/* 老路径，被授权用户不能被当成「未登记路径」。"""
    from app.services import permissions

    assert permissions.resolve_admin_module("/api/inventory") == "inventory"
    assert permissions.resolve_admin_module("/api/inventory/preview") == "inventory"
    assert permissions.resolve_admin_module("/api/inventory/pending/apply") == "inventory"
    # 头程名单单独登记：拆权后只被授予「库存管理」不再能操作这两份数据
    assert permissions.resolve_admin_module("/api/half-headcost/import") == "half_headcost"
    assert permissions.resolve_admin_module("/api/weight-headcost/SKU1") == "weight_headcost"


def test_headcost_access_allows_business_or_admin_module():
    """头程名单接口两端共用：业务模块或后台模块任一命中即放行。"""
    from app.services import permissions

    assert permissions.headcost_access_for("/api/half-headcost") == ("inventory_half", "half_headcost")
    assert permissions.headcost_access_for("/api/weight-headcost/SKU1") == ("inventory_weight", "weight_headcost")
    assert permissions.headcost_access_for("/api/inventory") is None

    business_only = {"role": "user", "modules": ["inventory", "inventory_half"], "admin_modules": []}
    admin_only = {"role": "user", "modules": ["orders"], "admin_modules": ["inventory", "half_headcost"]}
    neither = {"role": "user", "modules": ["inventory"], "admin_modules": ["inventory"]}
    assert permissions.has_module(business_only, "inventory_half")
    assert permissions.has_admin_module(admin_only, "half_headcost")
    assert not permissions.has_module(neither, "inventory_half")
    assert not permissions.has_admin_module(neither, "half_headcost")


def _make_user(username, password, modules, admin_modules=None):
    """建一个已审核账号并写入模块授权（create_user 不接受权限字段）。"""
    from app.database import update_user_credentials

    user = create_user(username, hash_password(password), status="approved", categories=["*"])
    update_user_credentials(
        user["id"],
        modules=permissions.modules_for_storage(modules),
        admin_modules=permissions.admin_modules_for_storage(admin_modules or []),
    )
    return user


def test_headcost_endpoints_require_granular_permission():
    """只授予「库存管理」不再能读头程名单；单独授权后才放行。

    接口两端共用（用户端标签页 / 后台标签页），所以判定是「业务模块 or 后台模块」。
    """
    _make_user("half_granular_user", "UserPass12345", ["inventory"])
    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "half_granular_user", "password": "UserPass12345"}).status_code == 200
        # 有库存管理、没有细分项 → 403
        blocked = client.get("/api/half-headcost", params={"page_size": 10})
        assert blocked.status_code == 403
        assert "头程减半名单" in blocked.json()["detail"]
        assert client.get("/api/weight-headcost", params={"page_size": 10}).status_code == 403


def test_headcost_endpoints_open_after_grant():
    """补上头程减半名单权限后即可读取。"""
    _make_user("half_granted_user", "UserPass12345", ["inventory", "inventory_half"])
    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "half_granted_user", "password": "UserPass12345"}).status_code == 200
        assert client.get("/api/half-headcost", params={"page_size": 10}).status_code == 200
        # 克重仍未授权
        assert client.get("/api/weight-headcost", params={"page_size": 10}).status_code == 403


def test_admin_half_headcost_requires_its_own_admin_module():
    """后台头程写接口按 half_headcost 判定：只有 inventory 后台权限的人进不去。

    后台列表用的是非 admin 前缀的 `/api/half-headcost`（两端共用），
    真正区分后台权限的是写接口 `/api/admin/half-headcost`。
    """
    payload = {"sku": "SKU1", "set_type": "单品", "category_code": "A", "inventory_category": "A"}
    _make_user("half_admin_grantee", "UserPass12345", ["orders"], ["inventory"])
    _make_user("half_admin_full", "UserPass12345", ["orders"], ["inventory", "half_headcost"])
    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "half_admin_grantee", "password": "UserPass12345"}).status_code == 200
        blocked = client.post("/api/admin/half-headcost", json=payload)
        assert blocked.status_code == 403, blocked.text

        assert client.post("/api/auth/logout").status_code == 200
        assert client.post("/api/auth/login", json={"username": "half_admin_full", "password": "UserPass12345"}).status_code == 200
        # 授权后不再是 403（品类可能不存在，返回 404 也算放行）
        allowed = client.post("/api/admin/half-headcost", json=payload)
        assert allowed.status_code != 403, allowed.text
        # 克重后台仍未授权
        assert client.post("/api/admin/weight-headcost", json=payload).status_code == 403


def test_backfill_adds_inventory_submodules_for_existing_grants():
    """拆权后老配置要自动补齐，否则升级瞬间老用户丢掉两个标签页。"""
    from app.database import backfill_inventory_submodules, get_user, update_user_credentials

    user = create_user("backfill_user", hash_password("UserPass12345"), status="approved", categories=["*"])
    update_user_credentials(user["id"], modules=["orders", "inventory"], admin_modules=["inventory"])
    backfill_inventory_submodules()
    row = get_user(user["id"])
    assert "inventory_half" in row["modules"] and "inventory_weight" in row["modules"]
    assert "half_headcost" in row["admin_modules"] and "weight_headcost" in row["admin_modules"]
    # 幂等：再跑一次不重复追加
    backfill_inventory_submodules()
    again = get_user(user["id"])
    assert again["modules"].count("inventory_half") == 1

    # 显式全关 / 未配置都不动
    untouched = create_user("backfill_none", hash_password("UserPass12345"), status="approved", categories=["*"])
    update_user_credentials(untouched["id"], modules=permissions.modules_for_storage([]))
    backfill_inventory_submodules()
    assert get_user(untouched["id"])["modules"] == ["none"]


def test_all_categories_marker_does_not_block_inventory():
    """勾了「全部品类」的普通用户，库存类目应视为不限（曾经被当成无权限 403）。"""
    from app.main import allowed_inventory_categories, guard_inventory_category

    user = {"role": "user", "categories": ["*"]}
    assert allowed_inventory_categories(user) is None
    assert guard_inventory_category(user, "A") == "A"
    assert guard_inventory_category(user, "B") == "B"
