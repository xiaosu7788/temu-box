"""泛欧定价差价计算。

算法与「泛欧定价差价基准表-基于泛欧运费差价20250808版本.xlsx」逐格对齐，
默认参数就是那张表的取值，改动参数请走后台「工具管理」，不要改这里的默认值
（默认值只在公司还没有保存过配置时使用）。

三个容易踩的点，实现里都保留了表里原来的行为：

1. **目的国运费**按 `basic + per_kg × ROUNDUP(实重)` 计算，件数向上取整。
2. **德国基准**用 `VLOOKUP(重量, 价卡, TRUE)` 的近似匹配 —— 取「不大于重量的最大档位」。
   所以 4kg 会取 3kg 档（3.8544），而不是 5kg 档。表里就是这么算的，
   默认 `german_ref_rule="floor"` 保持不变；要改成向上取整把配置里的值换成 `ceil`。
3. **德国物流成本**（用于展示）反过来是向上取档，且 DHL/入库/出库各自四舍五入到 2 位再相加。

`价差 = 目的国运费 − 德国 DHL 运费`，**不含操作费**：两边都在德国谷仓操作，费用相同互相抵消。
"""

from __future__ import annotations

import math
from typing import Optional

# 默认参数：完全来自 20250808 版基准表。
# basic / per_kg / german_price_card 里存的是**折扣前的原始价**，计算时统一乘 discount。
DEFAULT_CONFIG = {
    "discount": 0.88,
    "profit_rate": 0.30,
    "commission_rate": 0.15,
    "tax_rate": 0.20,
    # 成本侧与定价侧用不同的汇率（表里就这么用的，见 CHANGELOG 说明）
    "fx": {
        "cost_eur_rmb": 8.1,      # 成本/价差折算 RMB
        "cost_usd_rmb": 6.7,      # 成本折算 USD
        "price_eur_rmb": 7.55,    # 定价折算 RMB
        "price_eur_usd": 1.1388888889,  # 8.2 / 7.2
    },
    # 德国基准取档规则：floor = 取不大于重量的最大档（表里原行为）；ceil = 取不小于重量的最小档
    "german_ref_rule": "floor",
    "german_price_card": [
        {"kg": 1, "rate": 3.9},
        {"kg": 2, "rate": 4.09},
        {"kg": 3, "rate": 4.38},
        {"kg": 5, "rate": 4.64},
        {"kg": 10, "rate": 5.12},
        {"kg": 15, "rate": 5.75},
        {"kg": 20, "rate": 6.55},
        {"kg": 25, "rate": 7.44},
        {"kg": 31.5, "rate": 7.7},
    ],
    # 操作费是折后绝对值，不再乘 discount
    "german_inbound": [
        {"kg": 0.5, "fee": 0.2},
        {"kg": 1, "fee": 0.24},
        {"kg": 3, "fee": 0.35},
        {"kg": 5, "fee": 0.52},
        {"kg": 8, "fee": 0.72},
        {"kg": 10, "fee": 0.87},
        {"kg": 15, "fee": 1.09},
        {"kg": 22.5, "fee": 1.72},
        {"kg": 30, "fee": 1.94},
    ],
    "german_outbound": [
        {"kg": 0.5, "fee": 0.216},
        {"kg": 1, "fee": 0.224},
        {"kg": 3, "fee": 0.408},
        {"kg": 5, "fee": 0.56},
        {"kg": 8, "fee": 0.792},
        {"kg": 10, "fee": 0.96},
        {"kg": 15, "fee": 1.184},
        {"kg": 22.5, "fee": 1.872},
        {"kg": 30, "fee": 2.112},
    ],
    "tiers": [
        {
            "key": "T1",
            "label": "1档",
            "basic": 6.5,
            "per_kg": 0.32,
            "countries": [
                {"name": "卢森堡", "color": "green"},
                {"name": "斯洛文尼亚", "color": "green"},
                {"name": "斯洛伐克", "color": "green"},
                {"name": "匈牙利", "color": "green"},
                {"name": "比利时", "color": "green"},
                {"name": "荷兰", "color": "green"},
                {"name": "捷克共和国", "color": "green"},
                {"name": "波兰", "color": "green"},
                {"name": "奥地利", "color": "green"},
            ],
        },
        {
            "key": "T2",
            "label": "2档",
            "basic": 9,
            "per_kg": 0.6,
            "countries": [
                {"name": "拉脱维亚", "color": "yellow"},
                {"name": "罗马尼亚", "color": "yellow"},
                {"name": "意大利", "color": "green"},
                {"name": "法国", "color": "green"},
                {"name": "立陶宛", "color": "yellow"},
                {"name": "西班牙", "color": "green"},
                {"name": "摩纳哥", "color": "green"},
            ],
        },
        {
            "key": "T3",
            "label": "3档",
            "basic": 7.5,
            "per_kg": 0.8,
            "countries": [
                {"name": "葡萄牙", "color": "red"},
                {"name": "保加利亚", "color": "red"},
            ],
        },
        {
            "key": "T4",
            "label": "4档",
            "basic": 12,
            "per_kg": 0.4,
            "countries": [
                {"name": "爱沙尼亚", "color": "yellow"},
                {"name": "芬兰", "color": "yellow"},
                {"name": "丹麦", "color": "green"},
                {"name": "瑞典", "color": "yellow"},
            ],
        },
        {
            "key": "T5",
            "label": "5档",
            "basic": 8,
            "per_kg": 1.08,
            "countries": [
                {"name": "克罗地亚", "color": "yellow"},
                {"name": "爱尔兰", "color": "yellow"},
            ],
        },
        {
            "key": "T6",
            "label": "6档",
            "basic": 9,
            "per_kg": 1.5,
            "countries": [{"name": "希腊", "color": "red"}],
        },
        {
            "key": "T7",
            "label": "7档",
            "basic": None,
            "per_kg": None,
            "not_served": True,
            "countries": [
                {"name": "塞浦路斯", "color": "red"},
                {"name": "瑞士", "color": "red"},
                {"name": "英国", "color": "red"},
                {"name": "土耳其", "color": "red"},
                {"name": "白俄罗斯", "color": "red"},
                {"name": "冰岛", "color": "red"},
                {"name": "其他", "color": "red"},
            ],
        },
    ],
    "notes": [
        "本表适用于 DHL 可发和 DPD 部分可发产品（即 DHL 不可发产品）的各平台欧盟（除德国）各国与德国定价的价差计算。",
        "DHL 不可发产品（大于 120*60*60cm）：标绿国家全重量段、标黄国家实重 >= 10kg 时可参照本表定价。",
        "重量、价差利润率、佣金率是唯三可调值；重量按实重（不与体积重取大），价差利润率最低 18%，佣金率按平台佣金维护，半托管定价不受佣金率影响。",
    ],
}

# 重量输入上限（防止误输入把 32 行全算爆）
MAX_WEIGHT = 1000.0


def _round2(value: float) -> float:
    # Python 的 round 是银行家舍入，这里要的是表格里的四舍五入
    return math.floor(value * 100 + 0.5) / 100


def _pick_floor(rows: list[dict], weight: float, key: str) -> float:
    """取「不大于 weight 的最大档位」；小于最小档时用最小档（等价 VLOOKUP TRUE 的首行）。"""
    chosen = rows[0]
    for row in rows:
        if float(row[key]) <= weight:
            chosen = row
        else:
            break
    return float(chosen["rate"] if "rate" in chosen else chosen["fee"])


def _pick_ceil(rows: list[dict], weight: float, key: str) -> float:
    """取「不小于 weight 的最小档位」；超出最大档时用最大档。"""
    for row in rows:
        if float(row[key]) >= weight:
            return float(row["rate"] if "rate" in row else row["fee"])
    last = rows[-1]
    return float(last["rate"] if "rate" in last else last["fee"])


def german_reference(config: dict, weight: float) -> float:
    """价差里减掉的德国 DHL 运费（走 `german_ref_rule` 指定的取档方式）。"""
    rows = config["german_price_card"]
    rule = config.get("german_ref_rule", "floor")
    raw = _pick_ceil(rows, weight, "kg") if rule == "ceil" else _pick_floor(rows, weight, "kg")
    return raw * float(config["discount"])


def german_total_cost(config: dict, weight: float) -> dict:
    """德国本地发货总成本：DHL + 入库 + 出库，各自向上取档、四舍五入到 2 位后相加。"""
    discount = float(config["discount"])
    dhl = _round2(_pick_ceil(config["german_price_card"], weight, "kg") * discount)
    inbound = _round2(_pick_ceil(config["german_inbound"], weight, "kg"))
    outbound = _round2(_pick_ceil(config["german_outbound"], weight, "kg"))
    return {"dhl": dhl, "inbound": inbound, "outbound": outbound, "total": _round2(dhl + inbound + outbound)}


def calculate(config: dict, weight: float) -> dict:
    """按重量算出每个档位的价差与三种定价差。"""
    weight = max(0.0, float(weight))
    billable = float(math.ceil(weight))  # 目的国续重按整公斤向上取整
    discount = float(config["discount"])
    profit = float(config["profit_rate"])
    commission = float(config["commission_rate"])
    tax = float(config["tax_rate"])
    fx = config["fx"]

    ref = german_reference(config, weight)
    german = german_total_cost(config, weight)

    rows = []
    # 第 0 档 = 德国本地基准：自己跟自己比，价差与三种加价恒为 0。
    # 放在最前面是为了让「加价多少」有一个直观的参照点。
    first_card = config["german_price_card"][0]
    rows.append(
        {
            "key": "T0",
            "label": "0档",
            "countries": ["德国"],
            "colors": ["green"],
            "not_served": False,
            "baseline": True,
            "basic": round(float(first_card["rate"]) * discount, 4),
            "per_kg": None,  # 德国按重量档位计费，没有「每公斤」线性价
            "dest_cost": round(german["dhl"], 4),
            "spread_eur": 0.0,
            "spread_rmb": 0.0,
            "half_eur": 0.0,
            "half_usd": 0.0,
            "half_rmb": 0.0,
            "self_eur": 0.0,
            "self_usd": 0.0,
            "local_half_eur": 0.0,
        }
    )

    for tier in config["tiers"]:
        countries = [c["name"] for c in tier.get("countries", [])]
        colors = sorted({c.get("color", "green") for c in tier.get("countries", [])})
        if tier.get("not_served"):
            rows.append(
                {
                    "key": tier["key"],
                    "label": tier["label"],
                    "countries": countries,
                    "colors": colors,
                    "not_served": True,
                    "baseline": False,
                    "basic": None,
                    "per_kg": None,
                    "dest_cost": None,
                    "spread_eur": None,
                    "spread_rmb": None,
                    "half_eur": None,
                    "half_usd": None,
                    "half_rmb": None,
                    "self_eur": None,
                    "self_usd": None,
                    "local_half_eur": None,
                }
            )
            continue

        basic = float(tier["basic"]) * discount
        per_kg = float(tier["per_kg"]) * discount
        dest_cost = basic + per_kg * billable
        spread = dest_cost - ref
        half_eur = spread / (1 - profit)
        self_eur = (1 + tax) * spread / (1 - profit - commission)
        rows.append(
            {
                "key": tier["key"],
                "label": tier["label"],
                "countries": countries,
                "colors": colors,
                "not_served": False,
                "baseline": False,
                "basic": round(basic, 4),
                "per_kg": round(per_kg, 4),
                "dest_cost": round(dest_cost, 4),
                "spread_eur": round(spread, 4),
                "spread_rmb": round(spread * float(fx["cost_eur_rmb"]), 4),
                "half_eur": round(half_eur, 5),
                "half_usd": round(half_eur * float(fx["price_eur_usd"]), 5),
                "half_rmb": round(half_eur * float(fx["price_eur_rmb"]), 4),
                "self_eur": round(self_eur, 4),
                "self_usd": round(self_eur * float(fx["price_eur_usd"]), 5),
                "local_half_eur": round((1 + tax) * spread / (1 - profit), 5),
            }
        )

    cost_rmb = german["total"] * float(fx["cost_eur_rmb"])
    return {
        "weight": weight,
        "billable_kg": billable,
        "german_reference": round(ref, 4),
        "german_cost": {**german, "rmb": round(cost_rmb, 4), "usd": round(cost_rmb / float(fx["cost_usd_rmb"]), 5)},
        "rates": {
            "discount": discount,
            "profit_rate": profit,
            "commission_rate": commission,
            "tax_rate": tax,
            "german_ref_rule": config.get("german_ref_rule", "floor"),
        },
        "rows": rows,
        "notes": list(config.get("notes") or []),
    }


# ==================== 配置校验 ====================

_NUMBER_FIELDS = ("discount", "profit_rate", "commission_rate", "tax_rate")


def _require_number(value, name: str, low: float, high: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} 必须是数字") from None
    if not (low <= number <= high):
        raise ValueError(f"{name} 必须在 {low} ~ {high} 之间")
    return number


def normalize_config(payload: dict, *, base: Optional[dict] = None) -> dict:
    """校验并规整配置。以 `base`（当前生效值）为底，只覆盖传进来的字段。"""
    source = base or DEFAULT_CONFIG
    result = {
        "discount": source["discount"],
        "profit_rate": source["profit_rate"],
        "commission_rate": source["commission_rate"],
        "tax_rate": source["tax_rate"],
        "fx": dict(source["fx"]),
        "german_ref_rule": source.get("german_ref_rule", "floor"),
        "german_price_card": [dict(row) for row in source["german_price_card"]],
        "german_inbound": [dict(row) for row in source["german_inbound"]],
        "german_outbound": [dict(row) for row in source["german_outbound"]],
        "tiers": [dict(tier) for tier in source["tiers"]],
        "notes": list(source.get("notes") or []),
    }

    if not isinstance(payload, dict):
        raise ValueError("配置必须是对象")

    for field in _NUMBER_FIELDS:
        if field in payload:
            result[field] = _require_number(payload[field], field, 0, 1)
    # 备注里写明利润率下限 18%
    if result["profit_rate"] < 0.18:
        raise ValueError("价差利润率不能低于 18%")
    if result["profit_rate"] + result["commission_rate"] >= 1:
        raise ValueError("价差利润率 + 佣金率 必须小于 100%")

    if "fx" in payload:
        fx = payload["fx"] or {}
        for key in ("cost_eur_rmb", "cost_usd_rmb", "price_eur_rmb", "price_eur_usd"):
            if key in fx:
                result["fx"][key] = _require_number(fx[key], f"汇率 {key}", 0.01, 100)
            elif key not in result["fx"]:
                raise ValueError(f"缺少汇率 {key}")

    if "german_ref_rule" in payload:
        rule = str(payload["german_ref_rule"])
        if rule not in ("floor", "ceil"):
            raise ValueError("德国基准取档规则只能是 floor 或 ceil")
        result["german_ref_rule"] = rule

    for field, key, name in (
        ("german_price_card", "rate", "德国 DHL 价卡"),
        ("german_inbound", "fee", "入库操作费"),
        ("german_outbound", "fee", "出库操作费"),
    ):
        if field not in payload:
            continue
        rows = payload[field]
        if not isinstance(rows, list) or not rows:
            raise ValueError(f"{name} 不能为空")
        cleaned = []
        for row in rows:
            kg = _require_number((row or {}).get("kg"), f"{name}的重量", 0, MAX_WEIGHT)
            value = _require_number((row or {}).get(key), name, 0, 100000)
            cleaned.append({"kg": kg, key: value})
        cleaned.sort(key=lambda item: item["kg"])
        result[field] = cleaned

    if "tiers" in payload:
        tiers = payload["tiers"]
        if not isinstance(tiers, list) or not tiers:
            raise ValueError("档位不能为空")
        cleaned_tiers = []
        for tier in tiers:
            tier = tier or {}
            key = str(tier.get("key") or "").strip()
            label = str(tier.get("label") or "").strip()
            if not key or not label:
                raise ValueError("档位必须有 key 和 label")
            countries = []
            for country in tier.get("countries") or []:
                country = country or {}
                name = str(country.get("name") or "").strip()
                if not name:
                    continue
                color = str(country.get("color") or "green")
                if color not in ("green", "yellow", "red"):
                    raise ValueError(f"国家 {name} 的颜色只能是 green / yellow / red")
                countries.append({"name": name, "color": color})
            not_served = bool(tier.get("not_served"))
            cleaned_tiers.append(
                {
                    "key": key,
                    "label": label,
                    "basic": None if not_served else _require_number(tier.get("basic"), f"{label} 起步价", 0, 100000),
                    "per_kg": None if not_served else _require_number(tier.get("per_kg"), f"{label} 每公斤价", 0, 100000),
                    "not_served": not_served,
                    "countries": countries,
                }
            )
        result["tiers"] = cleaned_tiers

    if "notes" in payload:
        result["notes"] = [str(note) for note in (payload["notes"] or []) if str(note).strip()]

    return result