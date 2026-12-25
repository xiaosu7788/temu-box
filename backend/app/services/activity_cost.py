"""飞书库存驱动的活动成本核算。"""
from __future__ import annotations

import re
from copy import deepcopy
from typing import Any, Optional

from app.services import pricing


GERMANY_COST_COLUMN = "成本核算-德国-海外仓履约（自动）"
UK_COST_COLUMN = "成本核算-英国-海外仓履约（自动）"
PRODUCT_WEIGHT_COLUMN = "内箱规格-重量KG"
OUTER_WEIGHT_COLUMN = "外箱重量KG"
PACK_QUANTITY_COLUMN = "装箱数量*"
PRICING_TOOL_CODE = "eu-pricing"

COUNTRY_ALIASES = {
    "德国": "德国",
    "德国站": "德国",
    "de": "德国",
    "germany": "德国",
    "deutschland": "德国",
    "英国": "英国",
    "英国站": "英国",
    "uk": "英国",
    "gb": "英国",
    "united kingdom": "英国",
    "法国": "法国",
    "法国站": "法国",
    "fr": "法国",
    "france": "法国",
    "意大利": "意大利",
    "意大利站": "意大利",
    "it": "意大利",
    "italy": "意大利",
    "西班牙": "西班牙",
    "西班牙站": "西班牙",
    "es": "西班牙",
    "spain": "西班牙",
    "波兰": "波兰",
    "波兰站": "波兰",
    "pl": "波兰",
    "poland": "波兰",
    "捷克": "捷克共和国",
    "捷克站": "捷克共和国",
    "捷克共和国": "捷克共和国",
    "cz": "捷克共和国",
    "czech republic": "捷克共和国",
    "葡萄牙": "葡萄牙",
    "葡萄牙站": "葡萄牙",
    "pt": "葡萄牙",
    "portugal": "葡萄牙",
    "匈牙利": "匈牙利",
    "匈牙利站": "匈牙利",
    "hu": "匈牙利",
    "hungary": "匈牙利",
    "瑞典": "瑞典",
    "瑞典站": "瑞典",
    "se": "瑞典",
    "sweden": "瑞典",
    "荷兰": "荷兰",
    "荷兰站": "荷兰",
    "nl": "荷兰",
    "netherlands": "荷兰",
    "比利时": "比利时",
    "比利时站": "比利时",
    "be": "比利时",
    "belgium": "比利时",
    "丹麦": "丹麦",
    "丹麦站": "丹麦",
    "dk": "丹麦",
    "denmark": "丹麦",
    "罗马尼亚": "罗马尼亚",
    "罗马利亚": "罗马尼亚",
    "罗马尼亚站": "罗马尼亚",
    "ro": "罗马尼亚",
    "romania": "罗马尼亚",
    "奥地利": "奥地利",
    "奥地利站": "奥地利",
    "at": "奥地利",
    "austria": "奥地利",
    "斯洛伐克": "斯洛伐克",
    "斯洛伐克站": "斯洛伐克",
    "sk": "斯洛伐克",
    "slovakia": "斯洛伐克",
    "爱尔兰": "爱尔兰",
    "爱尔兰站": "爱尔兰",
    "ie": "爱尔兰",
    "ireland": "爱尔兰",
    "克罗地亚": "克罗地亚",
    "克罗地亚站": "克罗地亚",
    "hr": "克罗地亚",
    "croatia": "克罗地亚",
    "保加利亚": "保加利亚",
    "保加利亚站": "保加利亚",
    "bg": "保加利亚",
    "bulgaria": "保加利亚",
    "希腊": "希腊",
    "希腊站": "希腊",
    "gr": "希腊",
    "greece": "希腊",
    "芬兰": "芬兰",
    "芬兰站": "芬兰",
    "fi": "芬兰",
    "finland": "芬兰",
    "拉脱维亚": "拉脱维亚",
    "拉脱维亚站": "拉脱维亚",
    "lv": "拉脱维亚",
    "latvia": "拉脱维亚",
    "立陶宛": "立陶宛",
    "立陶宛站": "立陶宛",
    "lt": "立陶宛",
    "lithuania": "立陶宛",
    "斯洛文尼亚": "斯洛文尼亚",
    "斯洛文尼亚站": "斯洛文尼亚",
    "si": "斯洛文尼亚",
    "slovenia": "斯洛文尼亚",
    "爱沙尼亚": "爱沙尼亚",
    "爱沙尼亚站": "爱沙尼亚",
    "ee": "爱沙尼亚",
    "estonia": "爱沙尼亚",
    "卢森堡": "卢森堡",
    "卢森堡站": "卢森堡",
    "lu": "卢森堡",
    "luxembourg": "卢森堡",
    "摩纳哥": "摩纳哥",
    "摩纳哥站": "摩纳哥",
    "mc": "摩纳哥",
}
EU_BASE_MARKERS = ("欧盟", "欧区", "欧洲")
_COUNTRY_NAMES = sorted(set(COUNTRY_ALIASES.values()), key=len, reverse=True)
_COUNTRY_CODE_RE = re.compile(
    r"(?<![a-z])(de|uk|gb|fr|it|es|pl|cz|pt|hu|se|nl|be|dk|ro|at|sk|ie|hr|bg|gr|fi|lv|lt|si|ee|lu|mc)(?![a-z])",
    re.IGNORECASE,
)


def _number(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if value == value else None
    text = str(value).strip().replace(",", "")
    if not text or text in {"-", "—", "--"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _compact(text: str) -> str:
    return re.sub(r"[\s\-_/()（）·]+", "", text.strip().casefold())


def resolve_country(*values: Any) -> str:
    """从站点名、区域名或国家名中识别中文国家；EU/欧区回落德国基准。"""
    first = next((value for value in values if str(value or "").strip()), None)
    if first is None:
        return ""
    text = str(first).strip().casefold()
    alias = COUNTRY_ALIASES.get(text)
    if alias:
        return alias
    compact = _compact(text)
    alias = COUNTRY_ALIASES.get(compact)
    if alias:
        return alias
    for country in _COUNTRY_NAMES:
        if country.casefold() in text:
            return country
    code_match = _COUNTRY_CODE_RE.search(text)
    if code_match:
        country = COUNTRY_ALIASES.get(code_match.group(1).casefold())
        if country:
            return country
    if any(marker in text for marker in EU_BASE_MARKERS) or re.search(r"(?<![a-z])eu(?![a-z])", text) or "europe" in text:
        return "德国"
    return ""


def build_cost_context_from_catalog(catalog: dict, pricing_config: dict) -> dict:
    rows: dict[str, dict] = {}
    for sku, item in (catalog or {}).items():
        fields = item.get("fields") if isinstance(item, dict) else None
        if not isinstance(fields, dict):
            continue
        key = str(sku or "").strip().upper()
        if not key:
            continue
        weight = _number(fields.get(PRODUCT_WEIGHT_COLUMN))
        if weight is None or weight <= 0:
            outer_weight = _number(fields.get(OUTER_WEIGHT_COLUMN))
            pack_quantity = _number(fields.get(PACK_QUANTITY_COLUMN))
            if outer_weight and pack_quantity and pack_quantity > 0:
                weight = outer_weight / pack_quantity
        rows[key] = {
            "germany_cost": _number(fields.get(GERMANY_COST_COLUMN)),
            "uk_cost": _number(fields.get(UK_COST_COLUMN)),
            "weight": weight,
        }
    return {
        "catalog": rows,
        "pricing_config": deepcopy(pricing_config),
        "default_site": "",
    }


def build_cost_context(company_id: Optional[int]) -> dict:
    from app.services.inventory import load_price_catalog
    from app.services.tools import resolve_config

    catalog = load_price_catalog(category="FEISHU", company_id=company_id)
    config, _meta = resolve_config(PRICING_TOOL_CODE, company_id)
    return build_cost_context_from_catalog(catalog, config)


def _spread_map(config: dict, weight: float) -> dict[str, Optional[float]]:
    result = pricing.calculate(config, weight)
    mapping: dict[str, Optional[float]] = {}
    for row in result.get("rows") or []:
        if row.get("not_served"):
            continue
        spread = row.get("spread_rmb")
        for name in row.get("countries") or []:
            country = resolve_country(name)
            if country:
                mapping[country] = float(spread) if spread is not None else None
    return mapping


def quote_cost(context: dict, lookup_sku: Any, site: Any = "", default_site: Any = "") -> dict:
    sku = str(lookup_sku or "").strip().upper()
    if not sku:
        return {"available": False, "reason": "SKU货号为空"}
    item = (context.get("catalog") or {}).get(sku)
    if not item:
        return {"available": False, "reason": "SKU不在SKU基础信息表"}
    country = resolve_country(site, default_site)
    if not country:
        return {"available": False, "reason": "无法识别站点"}

    if country == "英国":
        cost = item.get("uk_cost")
        if cost is None:
            return {"available": False, "country": country, "reason": "SKU缺少英国成本"}
        return {
            "available": True,
            "country": country,
            "cost_price": float(cost),
            "method": "英国海外仓成本",
        }

    germany_cost = item.get("germany_cost")
    if germany_cost is None:
        return {"available": False, "country": country, "reason": "SKU缺少德国成本"}
    if country == "德国":
        return {
            "available": True,
            "country": country,
            "cost_price": float(germany_cost),
            "method": "德国海外仓成本",
        }

    weight = item.get("weight")
    if weight is None or float(weight) <= 0:
        return {"available": False, "country": country, "reason": "SKU缺少内箱重量"}
    config = context.get("pricing_config") or pricing.DEFAULT_CONFIG
    spread = _spread_map(config, float(weight)).get(country)
    if spread is None:
        return {"available": False, "country": country, "reason": f"{country}暂无泛欧价差"}
    return {
        "available": True,
        "country": country,
        "cost_price": float(germany_cost) + float(spread),
        "method": f"德国成本+泛欧价差（¥{spread:.2f}）",
    }


def sku_profit_rate_map(rules: list[dict] | None) -> dict[str, float]:
    rates: dict[str, float] = {}
    for rule in rules or []:
        id_type = str(rule.get("id_type") or "").strip().upper()
        if id_type != "SKU":
            raise ValueError("指定ID利润率条件仅支持 SKU货号")
        sku_code = str(rule.get("id") or "").strip().casefold()
        try:
            percent = float(rule.get("profit", 0))
        except (TypeError, ValueError) as exc:
            raise ValueError("SKU 利润率必须是数字") from exc
        if not sku_code or percent < 0 or percent > 1000:
            raise ValueError("SKU 利润率必须在 0-1000% 之间")
        rates[sku_code] = percent
    return rates


def profit_percent_bounds(
    settings: dict,
    override_percent: Optional[float] = None,
) -> tuple[float, float]:
    if override_percent is not None:
        value = float(override_percent)
        if value < 0 or value > 1000:
            raise ValueError("SKU 利润率必须在 0-1000% 之间")
        return value, value
    activity = (settings or {}).get("activity", {})
    raw_min = activity.get("cost_profit_percent_min", 30)
    raw_max = activity.get("cost_profit_percent_max")
    min_percent = float(raw_min) if raw_min not in (None, "") else 0.0
    max_percent = min_percent if raw_max in (None, "") else float(raw_max)
    if min_percent < 0 or max_percent < min_percent:
        raise ValueError("SKU成本利润率范围不正确")
    return min_percent, max_percent


def price_bounds(cost_price: float, min_percent: float, max_percent: float) -> tuple[float, float]:
    low = round(float(cost_price) * (1 + float(min_percent) / 100), 2)
    high = round(float(cost_price) * (1 + float(max_percent) / 100), 2)
    return low, max(low, high)


def plan_cost_price(quote: dict, reference: Optional[float], min_percent: float, max_percent: float) -> dict:
    if not quote.get("available"):
        return {
            "action": "将被删除",
            "reason": quote.get("reason") or "无法取得SKU成本",
            "cost_price": None,
            "min_price": None,
            "max_price": None,
            "final_low": None,
            "final_high": None,
        }
    cost_price = float(quote["cost_price"])
    min_price, max_price = price_bounds(cost_price, min_percent, max_percent)
    if reference is None:
        return {
            "action": "无法识别",
            "reason": "活动申报价格缺失或无效",
            "cost_price": cost_price,
            "min_price": min_price,
            "max_price": max_price,
            "final_low": None,
            "final_high": None,
        }
    if reference < min_price - 0.000001:
        return {
            "action": "将被删除",
            "reason": "申报价低于最低利润价",
            "cost_price": cost_price,
            "min_price": min_price,
            "max_price": max_price,
            "final_low": None,
            "final_high": None,
        }
    if reference <= max_price + 0.000001:
        return {
            "action": "不变",
            "reason": "",
            "cost_price": cost_price,
            "min_price": min_price,
            "max_price": max_price,
            "final_low": round(reference, 2),
            "final_high": round(reference, 2),
        }
    return {
        "action": "调整",
        "reason": "",
        "cost_price": cost_price,
        "min_price": min_price,
        "max_price": max_price,
        "final_low": min_price,
        "final_high": max_price,
    }


def apply_profit_override(settings: dict, min_percent: Optional[float], max_percent: Optional[float]) -> dict:
    if min_percent is None:
        return deepcopy(settings or {})
    if min_percent < 0 or min_percent > 1000:
        raise ValueError("SKU成本利润率必须在0-1000%之间")
    if max_percent is None:
        max_percent = min_percent
    if max_percent < min_percent or max_percent > 1000:
        raise ValueError("SKU成本利润率上限不能小于下限，且不能超过1000%")
    result = deepcopy(settings or {})
    activity = result.setdefault("activity", {})
    activity["cost_profit_percent_min"] = round(float(min_percent), 2)
    activity["cost_profit_percent_max"] = round(float(max_percent), 2)
    return result
