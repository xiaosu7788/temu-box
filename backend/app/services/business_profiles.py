"""公司级业务档案：决定订单/活动参数的套装档位结构。"""
from __future__ import annotations

import json
from typing import Optional


BUSINESS_PROFILES = {
    "set_based": {"label": "套装型", "description": "单品 + 4/5/6/8/10/12 件套完整档位"},
    "no_set": {"label": "无套装型", "description": "仅单品档位"},
    "custom_set": {"label": "自定义套装型", "description": "公司自选套装档位"},
}
BASE_ORDER_TIERS = ["单品", "4件套", "5件套", "6件套", "8件套", "10件套", "12件套"]
BASE_SET_KEYS = [4, 5, 6, 8, 10, 12]
BASE_SET_PRICES = {4: 42.0, 5: 45.0, 6: 48.0, 8: 71.0, 10: 75.0, 12: 92.0}
BASE_ORDER_HEADCOST = {"单品": 5.0, "4件套": 5.0, "5件套": 5.0, "6件套": 5.0, "8件套": 10.0, "10件套": 10.0, "12件套": 15.0}
MIN_SET_PIECES = 2
MAX_SET_PIECES = 30
MAX_CUSTOM_TIERS = 12


class BusinessProfileNotConfigured(Exception):
    """公司的业务规则尚未确定，不能套用其他公司的档案。"""


def normalize_set_types(value) -> list[int]:
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError("自定义套装型必须配置至少一个套装档位")
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError("套装档位格式不正确") from exc
    if not isinstance(value, list) or not value or len(value) > MAX_CUSTOM_TIERS:
        raise ValueError(f"自定义套装档位必须为 1-{MAX_CUSTOM_TIERS} 个")
    result: list[int] = []
    for item in value:
        try:
            pieces = int(item)
        except (TypeError, ValueError) as exc:
            raise ValueError("套装档位必须是整数（件数）") from exc
        if not MIN_SET_PIECES <= pieces <= MAX_SET_PIECES:
            raise ValueError(f"套装档位件数必须在 {MIN_SET_PIECES}-{MAX_SET_PIECES} 之间")
        if pieces not in result:
            result.append(pieces)
    return sorted(result)


def normalize_business_profile(profile: Optional[str], set_types=None) -> tuple[str, list[int]]:
    key = str(profile or "set_based").strip()
    if key not in BUSINESS_PROFILES:
        raise ValueError("业务档案只能是 set_based、no_set 或 custom_set")
    if key == "custom_set":
        return key, normalize_set_types(set_types)
    return key, list(BASE_SET_KEYS) if key == "set_based" else []


def resolve_tiers(profile: str, set_types=None) -> tuple[list[str], list[int]]:
    key, keys = normalize_business_profile(profile, set_types)
    if key == "no_set":
        return ["单品"], []
    if key == "custom_set":
        return ["单品"] + [f"{n}件套" for n in keys], keys
    return list(BASE_ORDER_TIERS), list(BASE_SET_KEYS)


def business_profile_defaults(profile: str = "set_based", set_types=None) -> dict:
    key, keys = normalize_business_profile(profile, set_types)
    order_tiers, _ = resolve_tiers(key, keys)
    headcost = {tier: BASE_ORDER_HEADCOST.get(tier, 5.0) for tier in order_tiers}
    set_prices = {str(pieces): BASE_SET_PRICES.get(pieces, 42.0) for pieces in keys}
    return {
        "order": {
            "headcost": headcost,
            "operation_fee": 7,
            "extra_item_fee": 2,
            "tail_fee": 0,
            "shipping_subsidy": 0,
        },
        "activity": {
            "headcost": 5,
            "operation_fee": 7,
            "uplift_limit": 1,
            "set_prices": set_prices,
            "single_tiers": [{"min_price": 0, "profit": 0}],
            "id_profit_rules": [],
            "cost_profit_percent_min": 30,
            "cost_profit_percent_max": None,
            "default_skc_rules": {
                "set_keywords": ["piece", "件套", "套装"] if keys else [],
                "set_mappings": [],
                "single_rules": [{"mode": "last_segment", "delimiter": "-"}],
            },
        },
    }


def company_business_profile(company_id: Optional[int] = None) -> dict:
    from app.database import Company, SessionLocal, _company_or_default

    with SessionLocal() as session:
        cid = _company_or_default(session, company_id)
        row = session.get(Company, cid)
        if row is None:
            raise ValueError("公司不存在")
        profile_value = row.business_profile
        if not profile_value:
            from app.config import FEISHU_INVENTORY_COMPANY_CODE

            if str(getattr(row, "inventory_profile", "") or "").upper() == "FEISHU" or (
                FEISHU_INVENTORY_COMPANY_CODE
                and str(row.code or "").lower() == FEISHU_INVENTORY_COMPANY_CODE
            ):
                profile_value = "no_set"
        if not row.business_profile:
            if not profile_value:
                raise BusinessProfileNotConfigured(f"「{row.name}」的业务处理规则尚未确定")
        try:
            set_types = json.loads(row.business_set_types or "[]")
        except (TypeError, json.JSONDecodeError):
            set_types = []
        profile, set_types = normalize_business_profile(profile_value, set_types)
        order_types, set_keys = resolve_tiers(profile, set_types)
        return {
            "company_id": cid,
            "profile": profile,
            "profile_label": BUSINESS_PROFILES[profile]["label"],
            "set_types": set_types,
            "order_types": order_types,
            "set_keys": set_keys,
        }
