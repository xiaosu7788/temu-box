"""公司是成本参数、库存与头程数据的唯一业务隔离边界。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.database import (
    create_company,
    create_inventory_item,
    create_user,
    delete_inventory_item,
    get_inventory_catalog,
    get_company,
    get_settings,
    get_user_by_username,
    save_settings,
)
from app.main import app
from app.services.auth import hash_password
from app.services.regions import create_region, get_region_profile, list_regions, update_region

PASSWORD = "UserPass12345"


def _login(client: TestClient, username: str, password: str = PASSWORD) -> None:
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text


def _make_company_user(code: str, name: str, *, parser_profile: str | None = "A") -> tuple[dict, dict]:
    company = create_company(code, name)
    if parser_profile:
        from app.database import Company, SessionLocal
        with SessionLocal.begin() as session:
            row = session.get(Company, company["id"])
            row.inventory_profile = parser_profile
            row.business_profile = "set_based"
            row.business_set_types = "[4,5,6,8,10,12]"
    user = create_user(
        f"user_{code}", hash_password(PASSWORD), display_name=name,
        status="approved", company_id=company["id"],
    )
    return company, user


def test_regions_and_settings_are_company_scoped():
    alpha, alpha_user = _make_company_user("scope-alpha", "Alpha")
    beta, beta_user = _make_company_user("scope-beta", "Beta")
    create_region({"code": "US", "name": "Alpha 美国区", "currency": "USD"}, company_id=alpha["id"])
    create_region({"code": "US", "name": "Beta 美国区", "currency": "USD"}, company_id=beta["id"])

    assert [item["name"] for item in list_regions(company_id=alpha["id"])] == ["Alpha 美国区"]
    assert [item["name"] for item in list_regions(company_id=beta["id"])] == ["Beta 美国区"]
    save_settings({"order": {"operation_fee": 11.5}}, company_id=alpha["id"])
    save_settings({"order": {"operation_fee": 22.5}}, company_id=beta["id"])
    assert get_settings(alpha["id"])["order"]["operation_fee"] == 11.5
    assert get_settings(beta["id"])["order"]["operation_fee"] == 22.5

    profile = get_region_profile("US", company_id=alpha["id"])
    settings = {**profile["settings"], "order": {**profile["settings"]["order"], "operation_fee": 13.5}}
    update_region("US", {**profile, "settings": settings}, company_id=alpha["id"])
    assert get_region_profile("US", company_id=alpha["id"])["settings"]["order"]["operation_fee"] == 13.5
    assert get_region_profile("US", company_id=beta["id"])["settings"]["order"]["operation_fee"] != 13.5

    with TestClient(app) as client:
        _login(client, alpha_user["username"])
        regions = client.get("/api/regions", headers={"X-Company-Id": str(beta["id"])}).json()["items"]
        assert [item["name"] for item in regions] == ["Alpha 美国区"]
        assert client.get("/api/settings").json()["order"]["operation_fee"] == 13.5
        _login(client, beta_user["username"])
        assert client.get("/api/settings").json()["order"]["operation_fee"] != 13.5


def test_inventory_profile_is_company_selected_and_data_isolated():
    alpha, alpha_user = _make_company_user("inv-alpha", "InvAlpha", parser_profile="A")
    beta, beta_user = _make_company_user("inv-beta", "InvBeta", parser_profile="A")
    disabled, disabled_user = _make_company_user("inv-empty", "InvEmpty", parser_profile=None)
    create_inventory_item("SHARED-SKU", 1.0, "单品", company_id=alpha["id"])
    create_inventory_item("SHARED-SKU", 9.0, "单品", company_id=beta["id"])

    assert get_inventory_catalog(company_id=alpha["id"])["SHARED-SKU"]["price"] == 1.0
    assert get_inventory_catalog(company_id=beta["id"])["SHARED-SKU"]["price"] == 9.0
    assert delete_inventory_item("SHARED-SKU", company_id=alpha["id"])
    assert "SHARED-SKU" not in get_inventory_catalog(company_id=alpha["id"])
    assert "SHARED-SKU" in get_inventory_catalog(company_id=beta["id"])

    with TestClient(app) as client:
        _login(client, beta_user["username"])
        status = client.get("/api/inventory").json()
        assert status["inventory_enabled"] is True
        assert "inventory_profile" not in status
        assert "path" not in status
        # 未上传文件时，以公司数据库目录中的手工 SKU 为可读库存。
        response = client.get("/api/inventory/items", params={"page_size": 10})
        assert response.status_code == 200, response.text
        assert [item["sku"] for item in response.json()["items"]] == ["SHARED-SKU"]
        _login(client, alpha_user["username"])
        alpha_items = client.get("/api/inventory/items")
        assert alpha_items.status_code == 404
        _login(client, disabled_user["username"])
        assert client.get("/api/inventory").json()["inventory_enabled"] is False
        assert client.get("/api/inventory/items").status_code == 409


def test_admin_can_switch_company_scope():
    alpha, _ = _make_company_user("admin-alpha", "AdminAlpha")
    beta, _ = _make_company_user("admin-beta", "AdminBeta")
    create_region({"code": "US", "name": "Alpha 美国区", "currency": "USD"}, company_id=alpha["id"])
    create_region({"code": "US", "name": "Beta 美国区", "currency": "USD"}, company_id=beta["id"])
    create_user("scope_admin", hash_password("AdminPass12345"), role="admin", status="approved", company_id=alpha["id"])

    with TestClient(app) as client:
        _login(client, "scope_admin", "AdminPass12345")
        own = client.get("/api/admin/regions")
        switched = client.get("/api/admin/regions", headers={"X-Company-Id": str(beta["id"])})
        assert own.status_code == switched.status_code == 200
        assert own.json()["items"][0]["name"] == "Alpha 美国区"
        assert switched.json()["items"][0]["name"] == "Beta 美国区"
        profile = client.get("/api/admin/company-business-profile", headers={"X-Company-Id": str(beta["id"])})
        assert profile.status_code == 200


def test_new_user_defaults_to_default_company():
    user = create_user("fresh_company_user", hash_password(PASSWORD), status="approved")
    assert user["company_id"] is not None


def test_headcost_lists_are_company_scoped():
    from app.database import ensure_default_company
    from app.services.half_headcost import delete_entry as delete_half_entry, save_entry as save_half_entry
    from app.services.weight_headcost import delete_entry as delete_weight_entry, save_entry as save_weight_entry

    # 只有淼龙锚点公司启用这两类头程名单。
    alpha_id = ensure_default_company()
    beta, beta_user = _make_company_user("head-beta", "HeadBeta")
    save_half_entry("ALPHA-HALF", "单品", alpha_id)
    save_half_entry("BETA-HALF", "单品", beta["id"])
    save_weight_entry("ALPHA-WEIGHT", 100, alpha_id)
    save_weight_entry("BETA-WEIGHT", 200, beta["id"])
    create_user("head_alpha_admin", hash_password("AdminPass12345"), role="admin", status="approved", company_id=alpha_id)

    try:
        with TestClient(app) as client:
            _login(client, "head_alpha_admin", "AdminPass12345")
            assert client.get("/api/admin/inventory").json()["headcost_enabled"] is True
            half = client.get("/api/half-headcost", params={"page_size": 200})
            weight = client.get("/api/weight-headcost", params={"page_size": 200})
            assert "ALPHA-HALF" in half.text and "BETA-HALF" not in half.text
            assert "ALPHA-WEIGHT" in weight.text and "BETA-WEIGHT" not in weight.text
            other_inventory = client.get("/api/admin/inventory", headers={"X-Company-Id": str(beta["id"])})
            assert other_inventory.status_code == 200
            assert other_inventory.json()["headcost_enabled"] is False
            blocked_create = client.post(
                "/api/admin/half-headcost",
                headers={"X-Company-Id": str(beta["id"])},
                json={"sku": "BETA-HALF-NEW", "set_type": "单品"},
            )
            assert blocked_create.status_code == 409
            switched = client.get("/api/half-headcost", headers={"X-Company-Id": str(beta["id"])}, params={"page_size": 200})
            assert switched.status_code == 409
            assert "未启用头程名单业务" in switched.json()["detail"]
            switched_weight = client.get("/api/weight-headcost", headers={"X-Company-Id": str(beta["id"])}, params={"page_size": 200})
            assert switched_weight.status_code == 409
            _login(client, beta_user["username"])
            user_inventory = client.get("/api/inventory")
            assert user_inventory.status_code == 200
            assert user_inventory.json()["headcost_enabled"] is False
    finally:
        delete_half_entry("ALPHA-HALF", alpha_id)
        delete_weight_entry("ALPHA-WEIGHT", alpha_id)
        delete_half_entry("BETA-HALF", beta["id"])
        delete_weight_entry("BETA-WEIGHT", beta["id"])


def test_company_helpers_return_business_profile():
    company, _ = _make_company_user("business-profile", "BusinessProfile")
    profile = get_company(company["id"])
    assert profile["business_profile"] == "set_based"
    assert profile["business_set_types"] == [4, 5, 6, 8, 10, 12]
