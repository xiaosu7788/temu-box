import io

from fastapi.testclient import TestClient
from openpyxl import Workbook

from app.main import app
from app.database import load_half_entries, merge_half_entries, upsert_half_entry


def test_upsert_half_entry_creates_and_updates():
    from app.database import ensure_default_company

    company_id = ensure_default_company()
    created = upsert_half_entry(company_id, "MB131-HALF-UP", "单品")
    assert created["sku"] == "MB131-HALF-UP"
    assert created["set_type"] == "单品"
    assert created["company_id"] == company_id
    assert load_half_entries(company_id)["MB131-HALF-UP"] == "单品"

    updated = upsert_half_entry(company_id, "MB131-HALF-UP", "6件套")
    assert updated["set_type"] == "6件套"
    assert load_half_entries(company_id)["MB131-HALF-UP"] == "6件套"


def test_admin_can_create_and_update_half_headcost_but_user_cannot():
    from app.database import create_user
    from app.services.auth import hash_password

    create_user("halfcost_admin", hash_password("halfcostadmin123"), role="admin", status="approved")
    create_user("halfcost_user", hash_password("halfcostuser123"), status="approved")

    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "halfcost_user", "password": "halfcostuser123"}).status_code == 200
        denied = client.post("/api/admin/half-headcost", json={"sku": "MB131-HALF-DENIED", "set_type": "单品"})
        assert denied.status_code == 403
        client.post("/api/auth/logout")

        assert client.post("/api/auth/login", json={"username": "halfcost_admin", "password": "halfcostadmin123"}).status_code == 200

        created = client.post("/api/admin/half-headcost", json={"sku": "mb131-half-api", "set_type": "单品"})
        assert created.status_code == 201
        assert created.json()["item"]["sku"] == "MB131-HALF-API"
        assert created.json()["item"]["set_type"] == "单品"

        # 重复新增 → 覆盖类型
        overwritten = client.post("/api/admin/half-headcost", json={"sku": "MB131-HALF-API", "set_type": "6件套"})
        assert overwritten.status_code == 201
        assert overwritten.json()["item"]["set_type"] == "6件套"

        updated = client.put("/api/admin/half-headcost/MB131-HALF-API", json={"set_type": "4件套"})
        assert updated.status_code == 200
        assert updated.json()["item"]["set_type"] == "4件套"

        listed = client.get("/api/half-headcost", params={"query": "MB131-HALF-API"})
        assert listed.status_code == 200
        assert listed.json()["items"] == [{"sku": "MB131-HALF-API", "set_type": "4件套"}]

        missing = client.put("/api/admin/half-headcost/MB131-HALF-ABSENT", json={"set_type": "单品"})
        assert missing.status_code == 404
        assert missing.json()["detail"] == "SKU 不在头程减半名单中"

        blank = client.post("/api/admin/half-headcost", json={"sku": "   ", "set_type": "单品"})
        assert blank.status_code in (400, 422)

        deleted = client.delete("/api/half-headcost/MB131-HALF-API")
        assert deleted.status_code == 200
        after_delete = client.put("/api/admin/half-headcost/MB131-HALF-API", json={"set_type": "单品"})
        assert after_delete.status_code == 404


def test_half_headcost_endpoints_use_company_scope_only():
    from app.database import create_company, create_user, ensure_default_company
    from app.services.auth import hash_password

    # 头程名单是淼龙（升级锚点公司）专属业务，其他公司不能套用。
    anchor_id = ensure_default_company()
    beta = create_company("halfcost-beta", "头程公司B")
    create_user("halfcost_scope_admin", hash_password("halfcostscope123"), role="admin", status="approved", company_id=anchor_id)

    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "halfcost_scope_admin", "password": "halfcostscope123"}).status_code == 200
        created = client.post("/api/admin/half-headcost", json={"sku": "MB131-HALF-B", "set_type": "单品"})
        assert created.status_code == 201
        own = client.get("/api/half-headcost", params={"query": "MB131-HALF-B"})
        assert own.status_code == 200
        assert own.json()["items"] == [{"sku": "MB131-HALF-B", "set_type": "单品"}]
        other = client.get("/api/half-headcost", headers={"X-Company-Id": str(beta["id"])}, params={"query": "MB131-HALF-B"})
        assert other.status_code == 409
        assert "未启用头程名单业务" in other.json()["detail"]


def test_extracted_skus_are_uppercased():
    """B5：提取层统一大写，否则接口层 upper() 查询会 404、勾选「保留旧值」也会失效。"""
    from app.services.half_headcost import extract_sku_types

    # 构造一个 SKU 后缀含小写的表
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["SKU", "类型"])
    sheet.append(["MB131-9a9b", "单品"])
    import io

    buffer = io.BytesIO()
    workbook.save(buffer)
    result = extract_sku_types(buffer.getvalue())
    assert "MB131-9A9B" in result, f"应统一大写，实际键：{list(result)}"
    assert all(key == key.upper() for key in result)


def test_seed_is_not_reimported_after_list_is_cleared():
    """名单被清空后，种子文件不应被重新导入。"""
    from app.config import HALF_HEADCOST_SEED_PATH
    from app.database import ensure_default_company
    from app.services.half_headcost import delete_entry, load_entries

    if not HALF_HEADCOST_SEED_PATH.exists():
        return

    company_id = ensure_default_company()
    original = dict(load_entries(company_id))
    try:
        load_entries(company_id)
        for sku in list(original):
            delete_entry(sku, company_id)
        assert load_half_entries(company_id) == {}
        assert load_entries(company_id) == {}
    finally:
        if original:
            merge_half_entries(company_id, original)
