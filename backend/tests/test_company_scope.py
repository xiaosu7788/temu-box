"""公司数据域隔离：品类 / 区域 / 成本参数按公司互不可见。"""

from __future__ import annotations

from typing import Optional

from fastapi.testclient import TestClient

from app.database import create_company, create_user, get_settings, get_user_by_username, save_settings
from app.main import app
from app.services.auth import hash_password
from app.services.categories import create_category, list_categories
from app.services.regions import create_region, list_regions

PASSWORD = "UserPass12345"


def _login(client: TestClient, username: str, password: str = PASSWORD) -> None:
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text


def _make_company_user(code: str, name: str, *, with_category: bool = False) -> tuple[dict, dict]:
    """建一家公司 + 一个绑定该公司的已审核普通用户（品类权限给全，只看公司隔离）。"""
    company = create_company(code, name)
    if with_category:
        create_category({"code": "A", "name": f"{name} 品类A"}, company_id=company["id"])
    user = create_user(
        f"user_{code}",
        hash_password(PASSWORD),
        display_name=name,
        status="approved",
        company_id=company["id"],
        categories=["*"],
    )
    return company, user


def test_categories_are_company_scoped():
    alpha, alpha_user = _make_company_user("alpha", "Alpha 公司")
    beta, beta_user = _make_company_user("beta", "Beta 公司")

    create_category({"code": "A", "name": "Alpha 品类A"}, company_id=alpha["id"])
    create_category({"code": "A", "name": "Beta 品类A"}, company_id=beta["id"])

    alpha_items = list_categories(include_disabled=True, company_id=alpha["id"])
    beta_items = list_categories(include_disabled=True, company_id=beta["id"])
    assert [c["name"] for c in alpha_items] == ["Alpha 品类A"]
    assert [c["name"] for c in beta_items] == ["Beta 品类A"]
    # 同名 code 分属不同公司，id 不同
    assert alpha_items[0]["id"] != beta_items[0]["id"]

    # 用户端接口：各看各的，且带别人的公司头也不生效
    with TestClient(app) as client:
        _login(client, alpha_user["username"])
        payload = client.get("/api/categories", headers={"X-Company-Id": str(beta["id"])})
        assert payload.status_code == 200
        assert [c["name"] for c in payload.json()["items"]] == ["Alpha 品类A"]


def test_regions_are_company_scoped():
    alpha, alpha_user = _make_company_user("ralpha", "RAlpha", with_category=True)
    beta, _ = _make_company_user("rbeta", "RBeta", with_category=True)

    create_region({"code": "US", "name": "Alpha 美国区", "currency": "USD"}, company_id=alpha["id"])
    create_region({"code": "US", "name": "Beta 美国区", "currency": "USD"}, company_id=beta["id"])

    assert [r["name"] for r in list_regions(company_id=alpha["id"])] == ["Alpha 美国区"]
    assert [r["name"] for r in list_regions(company_id=beta["id"])] == ["Beta 美国区"]

    with TestClient(app) as client:
        _login(client, alpha_user["username"])
        items = client.get("/api/regions").json()["items"]
        assert [r["name"] for r in items] == ["Alpha 美国区"]


def test_admin_can_switch_company_view():
    alpha, _ = _make_company_user("salpha", "SAlpha", with_category=True)
    beta, _ = _make_company_user("sbeta", "SBeta", with_category=True)
    # 管理员绑定 alpha，默认视角就是 alpha，可切到 beta
    create_user(
        "scope_admin",
        hash_password("AdminPass12345"),
        role="admin",
        status="approved",
        company_id=alpha["id"],
    )

    with TestClient(app) as client:
        _login(client, "scope_admin", "AdminPass12345")
        own = client.get("/api/admin/categories").json()["items"]
        assert [c["name"] for c in own] == ["SAlpha 品类A"]  # 管理员默认看自己公司

        switched = client.get("/api/admin/categories", headers={"X-Company-Id": str(beta["id"])})
        assert switched.status_code == 200
        assert [c["name"] for c in switched.json()["items"]] == ["SBeta 品类A"]


def test_settings_are_company_scoped():
    alpha, alpha_user = _make_company_user("setalpha", "SetAlpha", with_category=True)
    beta, beta_user = _make_company_user("setbeta", "SetBeta", with_category=True)
    create_region({"code": "US", "name": "SetAlpha 美国区", "currency": "USD"}, company_id=alpha["id"])
    create_region({"code": "US", "name": "SetBeta 美国区", "currency": "USD"}, company_id=beta["id"])

    # app_settings（成本参数模板 / SKC 规则）按公司隔离
    save_settings({"order": {"operation_fee": 11.5}}, company_id=alpha["id"])
    save_settings({"order": {"operation_fee": 22.5}}, company_id=beta["id"])
    assert get_settings(alpha["id"])["order"]["operation_fee"] == 11.5
    assert get_settings(beta["id"])["order"]["operation_fee"] == 22.5

    # region_configs（区域 × 品类的实际成本参数）按公司隔离
    from app.services.regions import get_region_profile, update_region

    alpha_profile = get_region_profile("US", company_id=alpha["id"])
    alpha_settings = {
        **alpha_profile["settings"],
        "order": {**alpha_profile["settings"]["order"], "operation_fee": 13.5},
    }
    update_region("US", {**alpha_profile, "settings": alpha_settings}, company_id=alpha["id"])
    assert get_region_profile("US", company_id=alpha["id"])["settings"]["order"]["operation_fee"] == 13.5
    assert get_region_profile("US", company_id=beta["id"])["settings"]["order"]["operation_fee"] != 13.5

    # 用户端接口取到的是本公司参数
    with TestClient(app) as client:
        _login(client, alpha_user["username"])
        alpha_view = client.get("/api/settings")
        assert alpha_view.status_code == 200
        assert alpha_view.json()["order"]["operation_fee"] == 13.5

        _login(client, beta_user["username"])
        beta_view = client.get("/api/settings")
        assert beta_view.status_code == 200
        assert beta_view.json()["order"]["operation_fee"] != 13.5


def test_new_user_defaults_to_default_company():
    """新账号（含注册申请）默认归到默认公司，与升级前老账号一致。"""
    user = create_user("fresh_user", hash_password(PASSWORD), status="approved")
    assert user["company_id"] is not None


def test_inventory_is_company_scoped():
    """同名 SKU 在不同公司互不覆盖，各自只读到自己那份。"""
    from app.database import create_inventory_item, delete_inventory_item, get_inventory_catalog

    alpha, alpha_user = _make_company_user("invalpha", "InvAlpha", with_category=True)
    beta, beta_user = _make_company_user("invbeta", "InvBeta", with_category=True)

    create_inventory_item("SHARED-SKU", 1.0, "单品", "A", False, alpha["id"])
    create_inventory_item("SHARED-SKU", 9.0, "单品", "A", False, beta["id"])

    alpha_catalog = get_inventory_catalog("A", alpha["id"])
    beta_catalog = get_inventory_catalog("A", beta["id"])
    assert alpha_catalog["SHARED-SKU"]["price"] == 1.0
    assert beta_catalog["SHARED-SKU"]["price"] == 9.0

    # 删掉一家的不影响另一家
    assert delete_inventory_item("SHARED-SKU", "A", alpha["id"]) is True
    assert "SHARED-SKU" not in get_inventory_catalog("A", alpha["id"])
    assert "SHARED-SKU" in get_inventory_catalog("A", beta["id"])

    # 接口侧同样隔离：beta 通过明细接口看得到自己的 SKU
    with TestClient(app) as client:
        _login(client, beta_user["username"])
        payload = client.get("/api/inventory/items", params={"inventory_category": "A", "page_size": 10})
        assert payload.status_code == 200
        assert [item["sku"] for item in payload.json()["items"]] == ["SHARED-SKU"]
        assert payload.json()["items"][0]["price"] == 9.0


def test_inventory_storage_path_is_per_company():
    """库存文件按公司分目录，两家公司不会写同一个 xlsx。"""
    from app.services.inventory import inventory_path_for

    alpha_path = inventory_path_for("A", 101)
    beta_path = inventory_path_for("A", 102)
    assert alpha_path != beta_path
    assert "companies" in str(alpha_path)
    assert "101" in str(alpha_path)


# ==================== 跨公司越权集成测试 ====================

# 各公司数据里独有的标识：任何接口都不该把它们混到对方的结果里
ALPHA_MARK = "ALPHA-ONLY"
BETA_MARK = "BETA-ONLY"


def _seed_two_companies(suffix: str) -> tuple[dict, dict]:
    """建两家公司，各自写入可识别的品类 / 区域 / 库存 SKU。

    suffix 用于隔离测试之间的公司代号（同一进程内 DB 是共享的）。
    """
    from app.database import create_inventory_item

    alpha = create_company(f"la-{suffix}", f"LeakAlpha-{suffix}")
    beta = create_company(f"lb-{suffix}", f"LeakBeta-{suffix}")
    create_category({"code": "A", "name": f"{ALPHA_MARK} 品类"}, company_id=alpha["id"])
    create_category({"code": "A", "name": f"{BETA_MARK} 品类"}, company_id=beta["id"])
    create_region({"code": "US", "name": f"{ALPHA_MARK} 区域", "currency": "USD"}, company_id=alpha["id"])
    create_region({"code": "US", "name": f"{BETA_MARK} 区域", "currency": "USD"}, company_id=beta["id"])
    create_inventory_item(f"{ALPHA_MARK}-SKU", 1.0, "单品", "A", False, alpha["id"])
    create_inventory_item(f"{BETA_MARK}-SKU", 2.0, "单品", "A", False, beta["id"])
    return alpha, beta


def _user_in(company: dict, name: str, *, role: str = "user") -> dict:
    existing = get_user_by_username(name)
    if existing:
        return existing
    return create_user(
        name,
        hash_password(PASSWORD),
        role=role,
        status="approved",
        company_id=company["id"],
        categories=["*"],
    )


def test_regular_user_sees_only_own_company():
    """普通用户遍历全部用户端读取接口，都不该出现另一家公司的数据。"""
    alpha, beta = _seed_two_companies("reg")
    _user_in(beta, "leak_beta_user")
    alpha_user = _user_in(alpha, "leak_alpha_user")

    # (路径, 参数, 是否应出现本公司标识) —— 成本参数/库存条数里没有公司名，只查不泄露
    gets = [
        ("/api/categories", {}, True),
        ("/api/regions", {}, True),
        ("/api/settings", {}, False),
        ("/api/inventory", {"inventory_category": "A"}, False),
        ("/api/inventory/items", {"inventory_category": "A", "page_size": 50}, True),
    ]

    with TestClient(app) as client:
        _login(client, alpha_user["username"])
        # 就算手动伪造切换头，普通用户也只该看到自己公司
        forged = {"X-Company-Id": str(beta["id"])}
        for path, params, expect_own in gets:
            response = client.get(path, params=params, headers=forged)
            assert response.status_code == 200, f"{path} -> {response.status_code} {response.text[:200]}"
            assert BETA_MARK not in response.text, f"{path} 泄露了另一家公司的数据"
            if expect_own:
                assert ALPHA_MARK in response.text, f"{path} 没取到本公司的数据"

        # SKU 查询：两家公司的 SKU 都发过去，只能查到自己的那条
        sku_response = client.post(
            "/api/skus/query",
            json={"skus": [f"{ALPHA_MARK}-SKU", f"{BETA_MARK}-SKU"], "inventory_category": "A"},
            headers=forged,
        )
        assert sku_response.status_code == 200
        found = [item["sku"] for item in sku_response.json()["items"] if item["found"]]
        assert f"{ALPHA_MARK}-SKU" in found
        assert f"{BETA_MARK}-SKU" not in found


def test_admin_default_view_is_own_company():
    """管理员默认视角是自己绑定的公司，后台各列表都不含另一家的数据。"""
    alpha, beta = _seed_two_companies("adm")
    _user_in(beta, "leak_beta_staff")
    admin = _user_in(alpha, "leak_admin", role="admin")

    admin_endpoints = [
        "/api/admin/categories",
        "/api/admin/regions",
        "/api/admin/inventory/items?inventory_category=A&page_size=50",
        "/api/admin/tasks",
        "/api/admin/activity-tasks",
        "/api/admin/audit-logs",
    ]

    with TestClient(app) as client:
        _login(client, admin["username"])
        for path in admin_endpoints:
            response = client.get(path)
            assert response.status_code == 200, f"{path} -> {response.status_code} {response.text[:200]}"
            assert BETA_MARK not in response.text, f"{path} 泄露了另一家公司的数据"

        # 显式切到 beta 就应该只看得到 beta
        switched = client.get("/api/admin/categories", headers={"X-Company-Id": str(beta["id"])})
        assert switched.status_code == 200
        assert BETA_MARK in switched.text
        assert ALPHA_MARK not in switched.text


def test_task_records_filter_by_company():
    """任务记录按公司过滤：后台任务列表只看得到本公司的任务。"""
    from app.services.tasks import task_manager

    alpha, beta = _seed_two_companies("task")
    admin = _user_in(alpha, "co_task_admin", role="admin")

    # 走 task_manager.create：它同时写内存与数据库，列表接口读的是内存
    alpha_task = task_manager.create("销售.xlsx", "派送.xlsx", None, admin["id"], company_id=alpha["id"])
    beta_task = task_manager.create("销售.xlsx", "派送.xlsx", None, admin["id"], company_id=beta["id"])

    with TestClient(app) as client:
        _login(client, admin["username"])
        own = client.get("/api/admin/tasks")
        assert own.status_code == 200
        ids = [item["id"] for item in own.json()["items"]]
        assert alpha_task["id"] in ids
        assert beta_task["id"] not in ids

        switched = client.get("/api/admin/tasks", headers={"X-Company-Id": str(beta["id"])})
        assert switched.status_code == 200
        switched_ids = [item["id"] for item in switched.json()["items"]]
        assert beta_task["id"] in switched_ids
        assert alpha_task["id"] not in switched_ids


def test_half_and_weight_headcost_are_company_scoped():
    """头程名单挂在品类上，品类属于公司：切公司后只看得到本公司的名单。"""
    from app.services.categories import get_category
    from app.services.half_headcost import save_entry as save_half_entry
    from app.services.weight_headcost import save_entry as save_weight_entry

    alpha, beta = _seed_two_companies("hh")
    alpha_admin = _user_in(alpha, "hh_admin", role="admin")

    alpha_cat = get_category("A", company_id=alpha["id"])
    beta_cat = get_category("A", company_id=beta["id"])
    assert alpha_cat["id"] != beta_cat["id"]

    save_half_entry(f"{ALPHA_MARK}-HALF", "单品", alpha_cat["id"], "A")
    save_half_entry(f"{BETA_MARK}-HALF", "单品", beta_cat["id"], "A")
    save_weight_entry(f"{ALPHA_MARK}-WT", 100.0, alpha_cat["id"], "A")
    save_weight_entry(f"{BETA_MARK}-WT", 200.0, beta_cat["id"], "A")

    with TestClient(app) as client:
        _login(client, alpha_admin["username"])
        for path in ("/api/half-headcost", "/api/weight-headcost"):
            own = client.get(path, params={"category_code": "A", "page_size": 200})
            assert own.status_code == 200, f"{path} -> {own.status_code} {own.text[:200]}"
            assert ALPHA_MARK in own.text, f"{path} 没取到本公司的名单"
            assert BETA_MARK not in own.text, f"{path} 泄露了另一家公司的名单"

        # 切到 beta 后反转
        switched = client.get("/api/half-headcost", params={"category_code": "A", "page_size": 200}, headers={"X-Company-Id": str(beta["id"])})
        assert switched.status_code == 200
        assert BETA_MARK in switched.text
        assert ALPHA_MARK not in switched.text


def test_admin_can_rebind_own_company():
    """管理员可以给自己换绑公司，但其它字段仍不允许从这个接口改。"""
    alpha, beta = _seed_two_companies("selfbind")
    admin = _user_in(alpha, "selfbind_admin", role="admin")

    with TestClient(app) as client:
        _login(client, admin["username"])
        moved = client.patch(f"/api/admin/users/{admin['id']}", json={"company_id": beta["id"]})
        assert moved.status_code == 200, moved.text
        assert moved.json()["company_id"] == beta["id"]
        assert moved.json()["company_name"] == beta["name"]

        # 换绑生效：/api/auth/me 跟着变
        assert client.get("/api/auth/me").json()["company_id"] == beta["id"]

        # 管理员资料/状态仍不可通过该接口改
        blocked = client.patch(f"/api/admin/users/{admin['id']}", json={"display_name": "改名"})
        assert blocked.status_code == 400


def test_audit_logs_carry_company():
    """审计日志记录操作者所属公司，并能按公司过滤。"""
    from app.database import list_audit_logs
    from app.services import audit as audit_service

    alpha, beta = _seed_two_companies("aud")
    alpha_user = _user_in(alpha, "audit_alpha_user")
    beta_user = _user_in(beta, "audit_beta_user")

    audit_service.record(alpha_user, "test.alpha", "test", f"{ALPHA_MARK}-TARGET", "alpha 动作")
    audit_service.record(beta_user, "test.beta", "test", f"{BETA_MARK}-TARGET", "beta 动作")

    alpha_logs = list_audit_logs(page_size=50, company_id=alpha["id"])
    beta_logs = list_audit_logs(page_size=50, company_id=beta["id"])
    assert any(f"{ALPHA_MARK}-TARGET" in item["target_id"] for item in alpha_logs["items"])
    assert all(BETA_MARK not in item["target_id"] for item in alpha_logs["items"])
    assert any(f"{BETA_MARK}-TARGET" in item["target_id"] for item in beta_logs["items"])
    assert all(ALPHA_MARK not in item["target_id"] for item in beta_logs["items"])
