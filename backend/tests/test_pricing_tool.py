"""工具箱与泛欧定价计算器的回归测试。

核心是**算法必须和基准表逐格一致**——默认参数下的数值直接取自
「泛欧定价差价基准表-基于泛欧运费差价20250808版本.xlsx」，改算法时这些断言会先炸。
"""

from fastapi.testclient import TestClient

from app.database import create_user, update_user_credentials
from app.main import app
from app.services import permissions, pricing, tools as tool_service
from app.services.auth import hash_password

# 4kg 时表格里的实际值：价差/半托/自营/本土店/半托USD/半托RMB
SHEET_4KG = {
    "T1": (2.992, 4.27429, 6.528, 5.12914, 4.86794, 32.2709),
    "T2": (6.1776, 8.82514, 13.4784, 10.5902, 10.0509, 66.6298),
    "T3": (5.5616, 7.94514, 12.1344, 9.53417, 9.04863, 59.9858),
    "T4": (8.1136, 11.5909, 17.7024, 13.909, 13.2007, 87.511),
    "T5": (6.9872, 9.98171, 15.2448, 11.9781, 11.3681, 75.3619),
    "T6": (9.3456, 13.3509, 20.3904, 16.021, 15.2051, 100.799),
}


def test_default_config_matches_spreadsheet():
    """默认参数（=表格参数）下 4kg 的结果必须和表一致。"""
    result = pricing.calculate(pricing.DEFAULT_CONFIG, 4)
    assert result["german_cost"]["total"] == 5.16
    assert result["german_reference"] == 3.8544  # VLOOKUP 4kg → 3kg 档
    rows = {row["key"]: row for row in result["rows"]}
    for key, expected in SHEET_4KG.items():
        row = rows[key]
        got = (
            row["spread_eur"],
            row["half_eur"],
            row["self_eur"],
            row["local_half_eur"],
            row["half_usd"],
            row["half_rmb"],
        )
        for actual, want in zip(got, expected):
            assert abs(actual - want) < 0.01, f"{key} 期望 {want}，实际 {actual}"


def test_seventh_tier_is_not_served():
    result = pricing.calculate(pricing.DEFAULT_CONFIG, 4)
    row = next(r for r in result["rows"] if r["key"] == "T7")
    assert row["not_served"] is True
    assert row["spread_eur"] is None
    assert "塞浦路斯" in row["countries"]


def test_germany_baseline_row():
    """第 0 档是德国本地基准：价差与三种加价恒为 0，目的国运费就是德国 DHL 运费。"""
    result = pricing.calculate(pricing.DEFAULT_CONFIG, 4)
    first = result["rows"][0]
    assert first["key"] == "T0"
    assert first["label"] == "0档"
    assert first["countries"] == ["德国"]
    assert first["baseline"] is True
    # 起步价 = 德国价卡 1kg 折后价；运费 = 当前重量档位价（4kg → 5kg 档 4.0832 → 四位 4.08）
    assert first["basic"] == 3.432
    assert first["per_kg"] is None
    assert first["dest_cost"] == result["german_cost"]["dhl"]
    assert (first["spread_eur"], first["spread_rmb"]) == (0.0, 0.0)
    assert (first["half_eur"], first["self_eur"], first["local_half_eur"]) == (0.0, 0.0, 0.0)


def test_weight_changes_result_and_ceil_rule():
    light = pricing.calculate(pricing.DEFAULT_CONFIG, 2)
    heavy = pricing.calculate(pricing.DEFAULT_CONFIG, 20)
    light_t1 = next(r for r in light["rows"] if r["key"] == "T1")
    heavy_t1 = next(r for r in heavy["rows"] if r["key"] == "T1")
    # 越重，目的国续重越贵，价差越大
    assert heavy_t1["spread_eur"] > light_t1["spread_eur"]

    # ceil 规则下 4kg 会取 5kg 档（4.0832），价差比 floor 少 0.2288
    ceil_config = pricing.normalize_config({"german_ref_rule": "ceil"}, base=pricing.DEFAULT_CONFIG)
    ceil_result = pricing.calculate(ceil_config, 4)
    assert ceil_result["german_reference"] == round(4.64 * 0.88, 10)
    floor_spread = next(r for r in pricing.calculate(pricing.DEFAULT_CONFIG, 4)["rows"] if r["key"] == "T1")["spread_eur"]
    ceil_spread = next(r for r in ceil_result["rows"] if r["key"] == "T1")["spread_eur"]
    assert round(floor_spread - ceil_spread, 4) == 0.2288


def test_normalize_config_rejects_bad_values():
    for payload, keyword in (
        ({"profit_rate": 0.1}, "18%"),
        ({"profit_rate": 0.9, "commission_rate": 0.2}, "小于 100%"),
        ({"german_ref_rule": "middle"}, "floor 或 ceil"),
        ({"german_price_card": []}, "不能为空"),
        ({"discount": 5}, "必须在"),
    ):
        try:
            pricing.normalize_config(payload, base=pricing.DEFAULT_CONFIG)
        except ValueError as exc:
            assert keyword in str(exc), f"{payload} 的报错里应含 {keyword}，实际 {exc}"
        else:
            raise AssertionError(f"{payload} 应该被拒绝")

    bad_color = {"tiers": [{"key": "X", "label": "测试档", "basic": 1, "per_kg": 1, "countries": [{"name": "某国", "color": "blue"}]}]}
    try:
        pricing.normalize_config(bad_color, base=pricing.DEFAULT_CONFIG)
    except ValueError as exc:
        assert "green" in str(exc)
    else:
        raise AssertionError("非法颜色应该被拒绝")


def _make_user(username: str, password: str, modules=None, admin_modules=None):
    user = create_user(username, hash_password(password), status="approved")
    update_user_credentials(
        user["id"],
        modules=permissions.modules_for_storage(modules or []),
        admin_modules=permissions.admin_modules_for_storage(admin_modules or []),
    )
    return user


def test_tools_api_and_permission_gate():
    from app.tool_catalog import tool_module_key

    tool_key = tool_module_key("eu-pricing")
    _make_user("tools_allowed", "UserPass12345", ["tools", tool_key])
    _make_user("tools_blocked", "UserPass12345", ["orders"])
    # 只开了「工具箱」但没开这个工具：能看列表，进不去工具
    _make_user("tools_list_only", "UserPass12345", ["tools"])
    _make_user("tools_admin", "UserPass12345", ["tools", tool_key], ["tools"])

    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "tools_blocked", "password": "UserPass12345"}).status_code == 200
        blocked = client.get("/api/tools")
        assert blocked.status_code == 403
        assert "工具箱" in blocked.json()["detail"]

        # 有工具箱、没有该工具 → 列表能看，详情与计算 403
        assert client.post("/api/auth/login", json={"username": "tools_list_only", "password": "UserPass12345"}).status_code == 200
        assert client.get("/api/tools").status_code == 200
        denied = client.get("/api/tools/eu-pricing")
        assert denied.status_code == 403
        assert "泛欧定价计算器" in denied.json()["detail"]
        assert client.get("/api/tools/eu-pricing/calc", params={"weight": 4}).status_code == 403

        # 换一个有权账号再看（登录会覆盖 cookie）
        assert client.post("/api/auth/login", json={"username": "tools_allowed", "password": "UserPass12345"}).status_code == 200
        listed = client.get("/api/tools")
        assert listed.status_code == 200
        codes = [item["code"] for item in listed.json()["items"]]
        assert "eu-pricing" in codes
        assert listed.json()["items"][0]["config_customized"] is False
        assert listed.json()["items"][0]["module"] == tool_key

        detail = client.get("/api/tools/eu-pricing")
        assert detail.status_code == 200
        assert detail.json()["config"]["tiers"], "默认参数应带出档位"

        calc = client.get("/api/tools/eu-pricing/calc", params={"weight": 4})
        assert calc.status_code == 200
        assert calc.json()["german_cost"]["total"] == 5.16
        assert calc.json()["rows"][0]["key"] == "T0"
        assert client.get("/api/tools/eu-pricing/calc", params={"weight": 0}).status_code == 422

        # 普通用户动不了后台参数
        assert client.put("/api/admin/tools/eu-pricing", json={"profit_rate": 0.35}).status_code == 403


def test_admin_can_update_and_reset_tool_config():
    from app.tool_catalog import tool_module_key

    _make_user("tools_admin2", "UserPass12345", ["tools", tool_module_key("eu-pricing")], ["tools"])
    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "tools_admin2", "password": "UserPass12345"}).status_code == 200

        saved = client.put("/api/admin/tools/eu-pricing", json={"profit_rate": 0.35})
        assert saved.status_code == 200, saved.text
        assert saved.json()["version"] == 1
        assert saved.json()["config"]["profit_rate"] == 0.35

        # 利润率变了，半托加价随之变化
        calc = client.get("/api/tools/eu-pricing/calc", params={"weight": 4}).json()
        t1 = next(row for row in calc["rows"] if row["key"] == "T1")
        assert abs(t1["half_eur"] - 2.992 / 0.65) < 0.01
        assert calc["config_customized"] is True

        # 草稿预览不落库
        preview = client.post("/api/admin/tools/eu-pricing/preview", json={"weight": 4, "config": {"profit_rate": 0.2}})
        assert preview.status_code == 200, preview.text
        preview_t1 = next(row for row in preview.json()["rows"] if row["key"] == "T1")
        assert abs(preview_t1["half_eur"] - 2.992 / 0.8) < 0.01
        assert client.get("/api/tools/eu-pricing/calc", params={"weight": 4}).json()["rates"]["profit_rate"] == 0.35

        # 恢复默认后又回到表里的数值
        assert client.post("/api/admin/tools/eu-pricing/reset").status_code == 200
        after = client.get("/api/tools/eu-pricing/calc", params={"weight": 4}).json()
        assert after["config_customized"] is False
        after_t1 = next(row for row in after["rows"] if row["key"] == "T1")
        assert abs(after_t1["spread_eur"] - 2.992) < 0.001


def test_tool_config_is_company_scoped():
    """工具参数按公司隔离：A 公司改了不影响 B 公司。"""
    from app.database import create_company

    alpha = create_company("tool-alpha", "工具A公司")
    beta = create_company("tool-beta", "工具B公司")
    assert alpha and beta
    tool_service.save_tool_config("eu-pricing", {**pricing.DEFAULT_CONFIG, "profit_rate": 0.4}, company_id=alpha["id"])
    alpha_config, _ = tool_service.resolve_config("eu-pricing", alpha["id"])
    beta_config, beta_meta = tool_service.resolve_config("eu-pricing", beta["id"])
    assert alpha_config["profit_rate"] == 0.4
    assert beta_config["profit_rate"] == 0.30
    assert beta_meta["customized"] is False


def test_admin_can_edit_tool_title_and_user_side_syncs():
    from app.tool_catalog import tool_module_key

    tool_key = tool_module_key("eu-pricing")
    _make_user("tools_title_admin", "ToolsTitle12345", ["tools", tool_key], ["tools"])
    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "tools_title_admin", "password": "ToolsTitle12345"}).status_code == 200
        try:
            saved = client.put("/api/admin/tools/eu-pricing/title", json={"name": "  欧盟   定价中心  "})
            assert saved.status_code == 200, saved.text
            assert saved.json()["tool"]["name"] == "欧盟 定价中心"
            assert saved.json()["tool"]["default_name"] == "泛欧定价计算器"
            assert saved.json()["tool"]["title_customized"] is True

            admin_item = next(item for item in client.get("/api/admin/tools").json()["items"] if item["code"] == "eu-pricing")
            user_item = next(item for item in client.get("/api/tools").json()["items"] if item["code"] == "eu-pricing")
            detail = client.get("/api/tools/eu-pricing")
            assert admin_item["name"] == "欧盟 定价中心"
            assert user_item["name"] == "欧盟 定价中心"
            assert detail.status_code == 200
            assert detail.json()["tool"]["name"] == "欧盟 定价中心"

            assert client.put("/api/admin/tools/eu-pricing/title", json={"name": "   "}).status_code == 400
            too_long = "长" * (tool_service.TOOL_TITLE_MAX_LENGTH + 1)
            assert client.put("/api/admin/tools/eu-pricing/title", json={"name": too_long}).status_code == 400
            assert client.delete("/api/admin/tools/missing-tool/title").status_code == 404

            reset = client.delete("/api/admin/tools/eu-pricing/title")
            assert reset.status_code == 200
            assert reset.json()["tool"]["name"] == "泛欧定价计算器"
            assert reset.json()["tool"]["title_customized"] is False
            assert next(item for item in client.get("/api/tools").json()["items"] if item["code"] == "eu-pricing")["name"] == "泛欧定价计算器"
        finally:
            client.delete("/api/admin/tools/eu-pricing/title")


def test_tool_title_is_company_scoped():
    from app.database import create_company

    alpha = create_company("tool-title-alpha", "工具标题A公司")
    beta = create_company("tool-title-beta", "工具标题B公司")
    assert alpha and beta
    alpha_tool = tool_service.update_title("eu-pricing", "A公司定价工具", alpha["id"])
    beta_tool = tool_service.get_tool("eu-pricing", beta["id"])
    try:
        assert alpha_tool["name"] == "A公司定价工具"
        assert beta_tool and beta_tool["name"] == "泛欧定价计算器"
        assert beta_tool["title_customized"] is False
    finally:
        tool_service.reset_title("eu-pricing", alpha["id"])
