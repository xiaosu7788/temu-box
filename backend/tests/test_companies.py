"""公司分组接口的端到端检查（pytest）。"""

from fastapi.testclient import TestClient

from app.database import (
    create_company,
    create_user,
    list_companies,
    list_users,
    ensure_default_company,
)
from app.main import app
from app.services.auth import hash_password
from app.services.regions import create_region


def _login(client: TestClient, username: str, password: str) -> None:
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text


def test_default_company_exists_and_users_bound():
    """升级后必须有默认公司，且所有用户都绑到它（单公司时等同于不隔离）。"""
    ensure_default_company()
    companies = list_companies()
    default = next((c for c in companies if c["code"] == "default"), None)
    assert default is not None, "缺少默认公司"
    for user in list_users():
        assert user["company_id"] is not None, f"用户 {user['username']} 未绑定公司"
    assert default["name"] == "默认公司"


def test_admin_can_manage_companies():
    create_user("co_admin", hash_password("AdminPass12345"), role="admin", status="approved")
    with TestClient(app) as client:
        _login(client, "co_admin", "AdminPass12345")

        created = client.post("/api/admin/companies", json={"code": "acme", "name": "Acme 贸易", "inventory_profile": "B"})
        assert created.status_code == 201, created.text
        assert "inventory_profile" not in created.json()
        company = created.json()
        assert company["code"] == "acme"
        assert company["user_count"] == 0
        from app.database import get_company_inventory_profile
        assert get_company_inventory_profile(company["id"]) is None

        listed = client.get("/api/admin/companies")
        assert listed.status_code == 200
        assert any(item["code"] == "acme" for item in listed.json()["items"])

        renamed = client.patch(f"/api/admin/companies/{company['id']}", json={"name": "Acme 集团", "inventory_profile": "B"})
        assert renamed.status_code == 200
        assert renamed.json()["name"] == "Acme 集团"
        assert "inventory_profile" not in renamed.json()

        disabled = client.patch(f"/api/admin/companies/{company['id']}", json={"status": "disabled"})
        assert disabled.status_code == 200
        assert disabled.json()["status"] == "disabled"

        removed = client.delete(f"/api/admin/companies/{company['id']}")
        assert removed.status_code == 200


def test_duplicate_code_rejected():
    create_user("co_admin2", hash_password("AdminPass12345"), role="admin", status="approved")
    with TestClient(app) as client:
        _login(client, "co_admin2", "AdminPass12345")
        assert client.post("/api/admin/companies", json={"code": "dupco", "name": "重复公司"}).status_code == 201
        again = client.post("/api/admin/companies", json={"code": "dupco", "name": "再建一次"})
        assert again.status_code == 400
        assert "已存在" in again.json()["detail"]


def test_new_company_business_rules_remain_unconfigured():
    company = create_company("pending-rules", "规则待定公司")
    assert company["business_profile"] is None
    create_user("pending_rules_admin", hash_password("AdminPass12345"), role="admin", status="approved")

    with TestClient(app) as client:
        _login(client, "pending_rules_admin", "AdminPass12345")
        response = client.get("/api/admin/company-business-profile", params={"company_id": company["id"]})
        assert response.status_code == 409
        assert "业务处理规则尚未确定" in response.json()["detail"]
        update = client.put(
            "/api/admin/company-business-profile",
            params={"company_id": company["id"]},
            json={"profile": "set_based", "set_types": []},
        )
        assert update.status_code == 409


def test_delete_company_with_users_rejected():
    company = create_company("busyco", "有人的公司")
    create_user("bound_user", hash_password("UserPass12345"), status="approved", company_id=company["id"])
    create_user("co_admin3", hash_password("AdminPass12345"), role="admin", status="approved")
    with TestClient(app) as client:
        _login(client, "co_admin3", "AdminPass12345")
        response = client.delete(f"/api/admin/companies/{company['id']}")
        assert response.status_code == 400
        assert "还有" in response.json()["detail"]


def test_default_company_protected():
    ensure_default_company()
    create_user("co_admin4", hash_password("AdminPass12345"), role="admin", status="approved")
    default = next(c for c in list_companies() if c["code"] == "default")
    with TestClient(app) as client:
        _login(client, "co_admin4", "AdminPass12345")
        assert client.delete(f"/api/admin/companies/{default['id']}").status_code == 400
        assert client.patch(f"/api/admin/companies/{default['id']}", json={"status": "disabled"}).status_code == 400


def test_default_company_flag_can_move():
    """默认公司（新账号归属）可以切换到别家；锚点代号仍然锁定。"""
    ensure_default_company()
    anchor = next(c for c in list_companies() if c["code"] == "default")
    target = create_company("newdefault", "新默认公司")
    from app.database import Company, SessionLocal
    with SessionLocal.begin() as session:
        row = session.get(Company, target["id"])
        row.business_profile = "set_based"
        row.business_set_types = "[4,5,6,8,10,12]"
    create_region({"code": "MAIN", "name": "主区域"}, company_id=target["id"])
    create_user("co_admin6", hash_password("AdminPass12345"), role="admin", status="approved")

    try:
        with TestClient(app) as client:
            _login(client, "co_admin6", "AdminPass12345")
            moved = client.patch(f"/api/admin/companies/{target['id']}", json={"is_default": True})
            assert moved.status_code == 200, moved.text
            assert moved.json()["is_default"] is True

            # 同一时间只有一家默认公司
            items = client.get("/api/admin/companies").json()["items"]
            defaults = [c for c in items if c["is_default"]]
            assert len(defaults) == 1
            assert defaults[0]["id"] == target["id"]

            # 新注册账号落到新的默认公司
            from app.database import create_user as make_user

            fresh = make_user("flag_fresh_user", hash_password("UserPass12345"), status="approved")
            assert fresh["company_id"] == target["id"]

            # 锚点代号依然锁定
            anchor_row = next(c for c in items if c["code"] == "default")
            assert client.patch(f"/api/admin/companies/{anchor_row['id']}", json={"code": "anchor"}).status_code == 400
    finally:
        # 还原默认标记：这是全局状态，不还原会污染后续用例
        from app.database import update_company as patch_company

        patch_company(anchor["id"], is_default=True)


def test_company_without_business_rules_cannot_become_default():
    ensure_default_company()
    pending = create_company("pending-default", "规则待定公司")
    create_user("pending_default_admin", hash_password("AdminPass12345"), role="admin", status="approved")
    default_before = next(item for item in list_companies() if item["is_default"])

    with TestClient(app) as client:
        _login(client, "pending_default_admin", "AdminPass12345")
        response = client.patch(f"/api/admin/companies/{pending['id']}", json={"is_default": True})
        assert response.status_code == 400
        assert "规则尚未确定" in response.json()["detail"]

    default_after = next(item for item in list_companies() if item["is_default"])
    assert default_after["id"] == default_before["id"]


def test_bind_user_to_company():
    company = create_company("bindco", "绑定测试公司")
    target = create_user("bind_target", hash_password("UserPass12345"), status="approved")
    create_user("co_admin5", hash_password("AdminPass12345"), role="admin", status="approved")
    with TestClient(app) as client:
        _login(client, "co_admin5", "AdminPass12345")
        response = client.patch(f"/api/admin/users/{target['id']}", json={"company_id": company["id"]})
        assert response.status_code == 200, response.text
        assert response.json()["company_id"] == company["id"]
        assert response.json()["company_name"] == "绑定测试公司"

        # 批量绑定同样生效
        second = create_user("bind_target2", hash_password("UserPass12345"), status="approved")
        bulk = client.patch(
            "/api/admin/users/bulk",
            json={"user_ids": [target["id"], second["id"]], "company_id": company["id"]},
        )
        assert bulk.status_code == 200, bulk.text
        assert all(item["company_id"] == company["id"] for item in bulk.json()["items"])


def test_approve_user_can_assign_company():
    """审核通过时可以直接指定归属公司，省掉事后换绑。"""
    ensure_default_company()
    target = create_company("approve-target", "审核目标公司")
    disabled = create_company("approve-off", "停用公司")
    from app.database import update_company

    update_company(disabled["id"], status="disabled")

    create_user("approve_admin", hash_password("UserPass12345"), role="admin", status="approved")
    applicant = create_user("approve_applicant", hash_password("UserPass12345"), status="pending")

    with TestClient(app) as client:
        _login(client, "approve_admin", "UserPass12345")

        # 停用的公司不能作为归属
        blocked = client.post(f"/api/admin/users/{applicant['id']}/approve", json={"company_id": disabled["id"]})
        assert blocked.status_code == 400
        assert "停用" in blocked.json()["detail"]

        # 不存在的公司
        assert client.post(f"/api/admin/users/{applicant['id']}/approve", json={"company_id": 999999}).status_code == 400

        # 正常指定
        ok = client.post(f"/api/admin/users/{applicant['id']}/approve", json={"company_id": target["id"]})
        assert ok.status_code == 200, ok.text
        assert ok.json()["status"] == "approved"
        assert ok.json()["company_id"] == target["id"]
        assert ok.json()["company_name"] == target["name"]

        # 落库生效
        row = next(u for u in list_users() if u["id"] == applicant["id"])
        assert row["company_id"] == target["id"]


def test_approve_user_without_company_keeps_original():
    """不传公司时保持注册时分配的默认公司（历史行为不变）。"""
    ensure_default_company()
    create_user("approve_admin2", hash_password("UserPass12345"), role="admin", status="approved")
    applicant = create_user("approve_applicant2", hash_password("UserPass12345"), status="pending")
    before = next(u for u in list_users() if u["id"] == applicant["id"])["company_id"]

    with TestClient(app) as client:
        _login(client, "approve_admin2", "UserPass12345")
        ok = client.post(f"/api/admin/users/{applicant['id']}/approve")
        assert ok.status_code == 200, ok.text
        assert ok.json()["company_id"] == before


def test_register_lands_in_default_company():
    """注册即落到「默认公司」（is_default），审核前就已确定归属。"""
    from app.database import default_company_id

    with TestClient(app) as client:
        created = client.post("/api/auth/register", json={"username": "fresh_register_user", "password": "UserPass12345"})
        assert created.status_code == 200, created.text

    row = next(u for u in list_users() if u["username"] == "fresh_register_user")
    assert row["status"] == "pending"
    assert row["company_id"] == default_company_id()


def test_bulk_approve_can_assign_company():
    """批量审核走 /api/admin/users/bulk，同样支持指定公司（前端批量通过走这条路）。"""
    ensure_default_company()
    target = create_company("bulk-approve", "批量审核目标")
    create_user("bulk_approve_admin", hash_password("UserPass12345"), role="admin", status="approved")
    a = create_user("bulk_applicant_a", hash_password("UserPass12345"), status="pending")
    b = create_user("bulk_applicant_b", hash_password("UserPass12345"), status="pending")

    with TestClient(app) as client:
        _login(client, "bulk_approve_admin", "UserPass12345")
        result = client.patch(
            "/api/admin/users/bulk",
            json={"user_ids": [a["id"], b["id"]], "status": "approved", "company_id": target["id"]},
        )
        assert result.status_code == 200, result.text
        assert result.json()["updated"] == 2

    rows = {u["id"]: u for u in list_users()}
    for uid in (a["id"], b["id"]):
        assert rows[uid]["status"] == "approved"
        assert rows[uid]["company_id"] == target["id"]


def test_company_with_data_cannot_be_disabled_or_deleted():
    """有业务数据的公司不能停用/删除——保护的是数据，不是某个特殊代号。"""
    from app.database import delete_company, update_company
    from app.services.regions import create_region

    ensure_default_company()
    create_user("data_guard_admin", hash_password("UserPass12345"), role="admin", status="approved")
    victim = create_company("data-guard", "有数据的公司")
    from app.database import Company, SessionLocal
    with SessionLocal.begin() as session:
        row = session.get(Company, victim["id"])
        row.business_profile = "set_based"
        row.business_set_types = "[4,5,6,8,10,12]"
    create_region({"code": "US", "name": "数据公司美国区", "currency": "USD"}, company_id=victim["id"])

    with TestClient(app) as client:
        _login(client, "data_guard_admin", "UserPass12345")
        blocked_status = client.patch(f"/api/admin/companies/{victim['id']}", json={"status": "disabled"})
        assert blocked_status.status_code == 400
        assert "不能停用" in blocked_status.json()["detail"]
        blocked_delete = client.delete(f"/api/admin/companies/{victim['id']}")
        assert blocked_delete.status_code == 400
        assert "不能删除" in blocked_delete.json()["detail"]

    # 目录列表里带上数据摘要，界面据此解释为什么不能点
    row = next(c for c in list_companies() if c["id"] == victim["id"])
    assert row["data_summary"]["regions"] == 1
    assert row["data_summary"]["half_headcost"] == 0
    assert row["data_summary"]["weight_headcost"] == 0


def test_company_with_only_headcost_entries_cannot_be_disabled_or_deleted():
    from app.services.half_headcost import save_entry
    from app.services.weight_headcost import save_entry as save_weight

    admin = create_user("headcost_guard_admin", hash_password("UserPass12345"), role="admin", status="approved")
    company = create_company("headcost-only-company", "仅有头程名单的公司")
    save_entry("COMPANY-HALF-ONLY", "单品", company["id"])
    save_weight("COMPANY-WEIGHT-ONLY", 105, company["id"])

    with TestClient(app) as client:
        _login(client, admin["username"], "UserPass12345")
        disable = client.patch(f"/api/admin/companies/{company['id']}", json={"status": "disabled"})
        assert disable.status_code == 400
        assert "头程减半名单" in disable.json()["detail"]
        remove = client.delete(f"/api/admin/companies/{company['id']}")
        assert remove.status_code == 400
        assert "克重头程名单" in remove.json()["detail"]

    row = next(item for item in list_companies() if item["id"] == company["id"])
    assert row["data_summary"]["half_headcost"] == 1
    assert row["data_summary"]["weight_headcost"] == 1


def test_empty_company_can_be_disabled_and_deleted():
    """没有任何数据的公司可以自由停用、删除（不再靠代号判断）。"""
    ensure_default_company()
    create_user("empty_admin", hash_password("UserPass12345"), role="admin", status="approved")
    empty = create_company("empty-co", "空公司")

    with TestClient(app) as client:
        _login(client, "empty_admin", "UserPass12345")
        assert client.patch(f"/api/admin/companies/{empty['id']}", json={"status": "disabled"}).status_code == 200
        assert client.delete(f"/api/admin/companies/{empty['id']}").status_code == 200


def test_non_admin_cannot_manage_companies():
    create_user("plain_user", hash_password("UserPass12345"), status="approved")
    with TestClient(app) as client:
        _login(client, "plain_user", "UserPass12345")
        assert client.get("/api/admin/companies").status_code == 403
        assert client.post("/api/admin/companies", json={"code": "nope", "name": "无权限"}).status_code == 403
