import time
from io import BytesIO

from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

import app.main as main_module
from app import config as config_module
from app.database import create_company, create_user
from app.main import app
from app.services import activity_cost, pricing
from app.services.activity import preview_activity_workbook, process_activity_workbook
from app.services.auth import hash_password
from app.services.regions import create_region
from app.services.settings import validate_settings


def _cost_settings(min_percent=30, max_percent=40):
    return {
        "activity": {
            "headcost": 5,
            "operation_fee": 7,
            "uplift_limit": 1,
            "set_prices": {},
            "single_tiers": [{"min_price": 0, "profit": 0}],
            "id_profit_rules": [],
            "cost_profit_percent_min": min_percent,
            "cost_profit_percent_max": max_percent,
            "default_skc_rules": {"set_keywords": [], "set_mappings": [], "single_rules": [{"mode": "last_segment", "delimiter": "-"}]},
        }
    }


def _cost_context():
    catalog = {
        "SKU-DE": {
            "fields": {
                activity_cost.GERMANY_COST_COLUMN: "100",
                activity_cost.UK_COST_COLUMN: "80",
                activity_cost.PRODUCT_WEIGHT_COLUMN: "4",
            }
        },
        "SKU-DE2": {
            "fields": {
                activity_cost.GERMANY_COST_COLUMN: "100",
                activity_cost.UK_COST_COLUMN: "80",
                activity_cost.PRODUCT_WEIGHT_COLUMN: "4",
            }
        },
    }
    context = activity_cost.build_cost_context_from_catalog(catalog, pricing.DEFAULT_CONFIG)
    context["default_site"] = "EU 欧区"
    return context


def _workbook(rows):
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["SKU货号", "站点", "活动申报价格"])
    for row in rows:
        sheet.append(row)
    output = BytesIO()
    workbook.save(output)
    workbook.close()
    return output.getvalue()


def _workbook_with_sku_id(rows):
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["SKU货号", "站点", "SKU ID", "活动申报价格"])
    for row in rows:
        sheet.append(row)
    output = BytesIO()
    workbook.save(output)
    workbook.close()
    return output.getvalue()


def test_cost_quote_uses_germany_uk_and_eu_spread():
    context = _cost_context()
    assert activity_cost.resolve_country("EU") == "德国"
    assert activity_cost.resolve_country("欧区") == "德国"
    assert activity_cost.resolve_country("United Kingdom") == "英国"
    germany = activity_cost.quote_cost(context, "SKU-DE", "德国站")
    britain = activity_cost.quote_cost(context, "SKU-DE", "英国站")
    france = activity_cost.quote_cost(context, "SKU-DE", "法国站")

    assert germany["available"] is True
    assert germany["cost_price"] == 100
    assert britain["available"] is True
    assert britain["cost_price"] == 80
    calculated = pricing.calculate(pricing.DEFAULT_CONFIG, 4)
    france_spread = next(row["spread_rmb"] for row in calculated["rows"] if "法国" in row["countries"])
    assert france["available"] is True
    assert france["country"] == "法国"
    assert round(france["cost_price"], 6) == round(100 + france_spread, 6)
    unknown = activity_cost.quote_cost(context, "SKU-DE", "未知站点", "EU 欧区")
    assert unknown["available"] is False
    assert unknown["reason"] == "无法识别站点"


def test_cost_plan_single_and_range_profit_and_delete_threshold():
    quote = {"available": True, "cost_price": 100.0}
    single = activity_cost.plan_cost_price(quote, 150, 30, 30)
    assert single["action"] == "调整"
    assert single["final_low"] == single["final_high"] == 130

    within = activity_cost.plan_cost_price(quote, 135, 30, 40)
    assert within["action"] == "不变"
    assert within["final_low"] == within["final_high"] == 135

    low = activity_cost.plan_cost_price(quote, 129.99, 30, 40)
    assert low["action"] == "将被删除"
    assert low["reason"] == "申报价低于最低利润价"


def test_cost_context_falls_back_to_outer_weight_per_pack_quantity():
    context = activity_cost.build_cost_context_from_catalog(
        {
            "SKU-W": {
                "fields": {
                    activity_cost.GERMANY_COST_COLUMN: 100,
                    activity_cost.UK_COST_COLUMN: 80,
                    activity_cost.OUTER_WEIGHT_COLUMN: 10,
                    activity_cost.PACK_QUANTITY_COLUMN: 2,
                }
            }
        },
        pricing.DEFAULT_CONFIG,
    )
    assert context["catalog"]["SKU-W"]["weight"] == 5


def test_cost_preview_uses_sku_header_and_site_column():
    content = _workbook(
        [
            ["SKU-DE", "德国站", 150],
            ["SKU-DE", "英国站", 120],
            ["SKU-DE", "法国站", 300],
            ["SKU-DE", "德国站", 129],
            ["UNKNOWN", "德国站", 150],
        ]
    )
    preview = preview_activity_workbook(
        content,
        settings=_cost_settings(),
        cost_context=_cost_context(),
    )
    assert preview["pricing_mode"] == "inventory_cost"
    assert preview["total_rows"] == 5
    assert preview["items"][0]["country"] == "德国"
    assert preview["items"][0]["action"] == "调整"
    assert preview["items"][0]["final_price_low"] == 130
    assert preview["items"][0]["final_price_high"] == 140
    assert preview["items"][1]["country"] == "英国"
    assert preview["items"][1]["cost_price"] == 80
    assert preview["items"][1]["final_price_low"] == 104
    assert preview["items"][1]["final_price_high"] == 112
    assert preview["items"][2]["country"] == "法国"
    assert preview["items"][3]["action"] == "将被删除"
    assert preview["items"][3]["reason"] == "申报价低于最低利润价"
    assert preview["items"][4]["action"] == "将被删除"
    assert preview["items"][4]["reason"] == "SKU不在SKU基础信息表"


def test_cost_preview_filters_by_site_without_changing_summary():
    content = _workbook(
        [
            ["SKU-DE", "德国站", 150],
            ["SKU-DE", "英国站", 120],
            ["SKU-DE", "法国站", 300],
            ["SKU-DE", "德国站", 129],
        ]
    )
    filtered = preview_activity_workbook(
        content,
        settings=_cost_settings(),
        cost_context=_cost_context(),
        site_filter="德国",
    )
    assert filtered["total_rows"] == 4
    assert filtered["single_rows"] == 4
    assert filtered["total_items"] == 2
    assert filtered["site_filter"] == "德国"
    assert filtered["site_options"] == ["德国", "英国", "法国"]
    assert [item["country"] for item in filtered["items"]] == ["德国", "德国"]
    assert [item["row"] for item in filtered["items"]] == [2, 5]

    combined = preview_activity_workbook(
        content,
        settings=_cost_settings(),
        cost_context=_cost_context(),
        result_filter="单品",
        site_filter="法国",
    )
    assert combined["total_items"] == 1
    assert combined["items"][0]["country"] == "法国"


def test_cost_processing_deletes_low_rows_and_writes_price_inside_range(tmp_path):
    content = _workbook(
        [
            ["SKU-DE", "德国站", 150],
            ["SKU-DE", "德国站", 135],
            ["SKU-DE", "德国站", 129],
            ["SKU-DE", "英国站", 105],
            ["SKU-DE", "法国站", 300],
        ]
    )
    output = tmp_path / "cost-result.xlsx"
    stats = process_activity_workbook(
        content,
        output,
        _cost_settings(),
        cost_context=_cost_context(),
    )
    assert stats["pricing_mode"] == "inventory_cost"
    assert stats["removed_rows"] == 1
    assert stats["removed_low_price_rows"] == 1
    assert stats["updated_rows"] == 2
    assert stats["unchanged_rows"] == 2

    workbook = load_workbook(output, data_only=True)
    rows = [(sheet_row[0], sheet_row[1], sheet_row[2]) for sheet_row in workbook.active.iter_rows(min_row=2, values_only=True)]
    workbook.close()
    assert [row[0] for row in rows] == ["SKU-DE", "SKU-DE", "SKU-DE", "SKU-DE"]
    by_site = {row[1]: row[2] for row in rows}
    assert 130 <= by_site["德国站"] <= 140
    assert by_site["英国站"] == 105
    calculated = pricing.calculate(pricing.DEFAULT_CONFIG, 4)
    france_spread = next(row["spread_rmb"] for row in calculated["rows"] if "法国" in row["countries"])
    low, high = activity_cost.price_bounds(100 + france_spread, 30, 40)
    assert low <= by_site["法国站"] <= high


def test_cost_processing_single_profit_writes_exact_price(tmp_path):
    content = _workbook([["SKU-DE", "德国站", 150]])
    output = tmp_path / "single-profit.xlsx"
    stats = process_activity_workbook(
        content,
        output,
        _cost_settings(30, None),
        cost_context=_cost_context(),
    )
    assert stats["updated_rows"] == 1
    workbook = load_workbook(output, data_only=True)
    assert workbook.active.cell(2, 3).value == 130
    workbook.close()


def test_sku_profit_rate_rule_overrides_global_profit_range(tmp_path):
    content = _workbook_with_sku_id(
        [
            ["SKU-DE", "德国站", "1001", 160],
            ["SKU-DE2", "德国站", "1002", 160],
        ]
    )
    rules = [{"id_type": "SKU", "id": "SKU-DE", "profit": 50}]
    preview = preview_activity_workbook(
        content,
        settings=_cost_settings(30, 40),
        id_profit_rules=rules,
        cost_context=_cost_context(),
    )
    assert preview["id_profit_rule_matches"] == 1
    matched = preview["items"][0]
    assert matched["matched_id_type"] == "SKU"
    assert matched["matched_id"] == "SKU-DE"
    assert matched["matched_profit_percent"] == 50
    assert matched["base_price"] == 150
    assert matched["final_price_low"] == matched["final_price_high"] == 150
    normal = preview["items"][1]
    assert normal["matched_id_type"] is None
    assert normal["final_price_low"] == 130
    assert normal["final_price_high"] == 140

    output = tmp_path / "sku-profit-rate.xlsx"
    stats = process_activity_workbook(
        content,
        output,
        _cost_settings(30, 40),
        id_profit_rules=rules,
        cost_context=_cost_context(),
    )
    assert stats["id_profit_rule_matches"] == 1
    workbook = load_workbook(output, data_only=True)
    prices = {sheet_row[0]: sheet_row[3] for sheet_row in workbook.active.iter_rows(min_row=2, values_only=True)}
    workbook.close()
    assert prices["SKU-DE"] == 150
    assert 130 <= prices["SKU-DE2"] <= 140


def test_cost_mode_rejects_non_sku_id_profit_rule():
    content = _workbook_with_sku_id([["SKU-DE", "德国站", "1001", 160]])
    try:
        preview_activity_workbook(
            content,
            settings=_cost_settings(),
            id_profit_rules=[{"id_type": "SPU", "id": "1001", "profit": 50}],
            cost_context=_cost_context(),
        )
    except ValueError as exc:
        assert "仅支持 SKU货号" in str(exc)
    else:
        raise AssertionError("cost mode should reject non-SKU ID rules")


def test_standard_activity_still_requires_skc_header():
    content = _workbook([["SKU-DE", "德国站", 150]])
    try:
        preview_activity_workbook(content)
    except ValueError as exc:
        assert "SKC货号" in str(exc)
    else:
        raise AssertionError("standard activity should require SKC货号")


def test_validate_settings_preserves_cost_profit_range():
    settings = validate_settings(
        _cost_settings(30, None),
        business_profile="no_set",
        set_types=[],
    )
    assert settings["activity"]["cost_profit_percent_min"] == 30
    assert settings["activity"]["cost_profit_percent_max"] is None


def test_cost_company_settings_and_preview_api(monkeypatch):
    company = create_company("cost-api", "成本活动测试公司")
    create_region(
        {"code": "COST_EU", "name": "欧区", "currency": "CNY", "enabled_modules": ["orders", "activities"]},
        company_id=company["id"],
    )
    username = "cost_api_user"
    create_user(
        username,
        hash_password("cost-api-pass"),
        status="approved",
        company_id=company["id"],
    )
    monkeypatch.setattr(config_module, "FEISHU_INVENTORY_COMPANY_CODE", "cost-api")
    monkeypatch.setattr(main_module, "FEISHU_INVENTORY_COMPANY_CODE", "cost-api")
    monkeypatch.setattr(main_module, "company_inventory_profile", lambda _company_id: "FEISHU")
    monkeypatch.setattr(main_module.activity_cost, "build_cost_context", lambda _company_id: _cost_context())

    with TestClient(app) as client:
        login = client.post("/api/auth/login", json={"username": username, "password": "cost-api-pass"})
        assert login.status_code == 200
        settings = client.get("/api/settings", params={"region_code": "COST_EU"})
        assert settings.status_code == 200
        activity = settings.json()["activity"]
        assert activity["pricing_mode"] == "inventory_cost"
        assert activity["cost_profit_percent_min"] == 30

        preview = client.post(
            "/api/activities/preview",
            data={
                "region_code": "COST_EU",
                "cost_profit_percent_min": "30",
                "cost_profit_percent_max": "40",
            },
            files={"file": ("报名.xlsx", _workbook([["SKU-DE", "德国站", 150]]), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        assert preview.status_code == 200, preview.text
        data = preview.json()
        assert data["pricing_mode"] == "inventory_cost"
        assert data["cost_profit_percent_min"] == 30
        assert data["cost_profit_percent_max"] == 40
        assert data["items"][0]["action"] == "调整"
        assert data["items"][0]["final_price_low"] == 130

        site_preview = client.post(
            "/api/activities/preview",
            data={
                "region_code": "COST_EU",
                "site_filter": "英国",
            },
            files={
                "file": (
                    "报名.xlsx",
                    _workbook([["SKU-DE", "德国站", 150], ["SKU-DE", "英国站", 120]]),
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
        )
        assert site_preview.status_code == 200, site_preview.text
        site_data = site_preview.json()
        assert site_data["site_filter"] == "英国"
        assert site_data["site_options"] == ["德国", "英国"]
        assert site_data["total_rows"] == 2
        assert site_data["total_items"] == 1
        assert site_data["items"][0]["country"] == "英国"

        response = client.post(
            "/api/activities/bulk",
            data={
                "region_code": "COST_EU",
                "cost_profit_percent_min": "30",
                "cost_profit_percent_max": "40",
            },
            files={"file": ("报名.xlsx", _workbook([["SKU-DE", "德国站", 150]]), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        assert response.status_code == 202, response.text
        job_id = response.json()["id"]
        detail = {}
        for _ in range(400):
            detail = client.get(f"/api/activities/{job_id}").json()
            if detail["status"] in {"completed", "failed"}:
                break
            time.sleep(0.05)
        assert detail.get("status") == "completed", detail
        assert detail["stats"]["pricing_mode"] == "inventory_cost"
        assert detail["stats"]["cost_profit_percent_min"] == 30
        download = client.get(f"/api/activities/{job_id}/download")
        assert download.status_code == 200
        result_book = load_workbook(BytesIO(download.content), data_only=True)
        result_price = result_book.active.cell(2, 3).value
        result_book.close()
        assert 130 <= result_price <= 140

    create_user(
        "cost_api_admin",
        hash_password("cost-api-admin-pass"),
        role="admin",
        status="approved",
        company_id=company["id"],
    )
    with TestClient(app) as admin_client:
        login = admin_client.post(
            "/api/auth/login",
            json={"username": "cost_api_admin", "password": "cost-api-admin-pass"},
        )
        assert login.status_code == 200
        rules = admin_client.get("/api/admin/activity-settings/skc-rules")
        assert rules.status_code == 200, rules.text
        assert rules.json()["set_keywords"] == []
        assert rules.json()["single_rules"] == [{"mode": "last_segment", "delimiter": "-"}]
