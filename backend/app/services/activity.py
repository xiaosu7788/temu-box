from __future__ import annotations

import io
import random
import re
from copy import copy
from pathlib import Path
from typing import Dict, Optional, Tuple

from openpyxl import load_workbook

from app.services import activity_cost


ACTIVITY_PRICE_BASE = {
    4: 42.0,
    5: 45.0,
    6: 48.0,
    8: 71.0,
    10: 75.0,
    12: 92.0,
}
SINGLE_SKC_RE = re.compile(r"-([0-9]+(?:\.[0-9]+)?)\s*$")
SET_SKC_RE = re.compile(r"^y\d+\s*-\s*(\d+)\s*piece\s*$", re.IGNORECASE)
HEADER_NAMES = {
    "skc": "SKC货号",
    "price": "活动申报价格",
    "spu_id": "SPU ID",
    "skc_id": "SKC ID",
    "sku_id": "SKU ID",
}
HEADER_ALIASES = {
    "skc": ("SKC货号", "SKC编码"),
    "sku": ("SKU货号", "SKU编码", "子SKU编码"),
    "price": ("活动申报价格",),
    "spu_id": ("SPU ID",),
    "skc_id": ("SKC ID",),
    "sku_id": ("SKU ID",),
    "site": ("站点", "站点名称", "活动站点", "活动国家", "国家", "国家/地区", "站点(国家)", "站点（国家）"),
}
ID_RULE_TYPES = ("SPU", "SKC", "SKU")
SINGLE_PARSE_MODES = {"first_segment", "last_segment", "after_marker"}
MAX_SINGLE_RULES = 20
MAX_PREVIEW_ROWS = 100
MAX_PREVIEW_PAGE_SIZE = 500
PREVIEW_RESULT_FILTERS = ("单品", "套装", "无法识别")
MAX_ID_PROFIT_RULES = 1000

MAX_UNRECOGNIZED_SKCS = 200
MAX_UNRECOGNIZED_ROWS_PER_SKC = 20
MAX_DROP_SKC_LIST = 500
MAX_DROP_SKC_LENGTH = 200
# 判定空 SKC 行是否「整行空白」时最多扫这么多列，防住被格式撑大的表
MAX_CONTENT_SCAN_COLUMNS = 60


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _find_headers(workbook, *, require_skc: bool = True) -> Tuple[object, int, Dict[str, int]]:
    for worksheet in workbook.worksheets:
        for row in range(1, min(worksheet.max_row, 30) + 1):
            columns = {}
            for column in range(1, worksheet.max_column + 1):
                value = _text(worksheet.cell(row, column).value)
                for key, aliases in HEADER_ALIASES.items():
                    if key not in columns and value in aliases:
                        columns[key] = column
            has_sku = ("skc" in columns) if require_skc else ({"skc", "sku"} & set(columns))
            if "price" in columns and has_sku:
                return worksheet, row, columns
    identifier_name = "SKC货号" if require_skc else "SKC货号/SKU货号"
    raise ValueError(f"未找到同时包含“{identifier_name}”和“活动申报价格”的工作表")


def _identifier_key(value: object) -> str:
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return _text(value).casefold()


def normalize_id_profit_rules(value: object) -> list[dict]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_ID_PROFIT_RULES:
        raise ValueError(f"ID利润条件最多可设置{MAX_ID_PROFIT_RULES}条")

    normalized = []
    seen = set()
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("ID利润条件格式不正确")
        id_type = _text(item.get("id_type")).upper()
        if id_type not in ID_RULE_TYPES:
            raise ValueError("ID类型只能是SPU、SKC或SKU")
        identifier = _text(item.get("id"))
        if not identifier or len(identifier) > 120:
            raise ValueError("ID不能为空且不能超过120个字符")
        key = (id_type, _identifier_key(identifier))
        if key in seen:
            raise ValueError(f"{id_type} ID“{identifier}”不能重复设置")
        seen.add(key)
        try:
            profit = float(item.get("profit", 0))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{id_type} ID“{identifier}”的利润调整值不正确") from exc
        if profit < -100000 or profit > 100000:
            raise ValueError("ID利润调整值必须在-100000到100000之间")
        normalized.append({"id_type": id_type, "id": identifier, "profit": round(profit, 2)})
    return normalized


def normalize_drop_skc_list(value: object) -> list[str]:
    """归一化「删除无法识别的 SKC」选择列表。

    未提供（None）时返回空列表，表示不删除任何行，与历史行为一致；
    按原文去重并保持顺序，空字符串保留，表示「删除 SKC 货号为空的无法识别行」；
    上限用于挡住异常请求。
    """
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError("要删除的SKC列表格式不正确")
    if len(value) > MAX_DROP_SKC_LIST:
        raise ValueError(f"一次最多只能删除{MAX_DROP_SKC_LIST}个无法识别的SKC")

    normalized = []
    seen = set()
    for item in value:
        if not isinstance(item, str):
            raise ValueError("要删除的SKC必须是文本")
        text = _text(item)
        if len(text) > MAX_DROP_SKC_LENGTH:
            raise ValueError(f"SKC不能超过{MAX_DROP_SKC_LENGTH}个字符")
        if text in seen:
            continue
        seen.add(text)
        normalized.append(text)
    return normalized


def match_id_profit_rule(identifier_values: dict, rules: list[dict]) -> Optional[dict]:
    indexed = {
        (rule["id_type"], _identifier_key(rule["id"])): rule
        for rule in rules
    }
    for id_type in ID_RULE_TYPES:
        identifier = _identifier_key(identifier_values.get(id_type))
        if not identifier:
            continue
        rule = indexed.get((id_type, identifier))
        if rule:
            return {**rule, "matched_id": _text(identifier_values.get(id_type))}
    return None


def normalize_parse_config(config: object, allowed_pieces=None) -> Optional[dict]:
    if config is None:
        return None
    if not isinstance(config, dict):
        raise ValueError("SKC识别规则格式不正确")
    if allowed_pieces is None:
        # 已归一化的配置自带档位信息；旧格式配置回落到系统基础档位
        embedded = config.get("allowed_pieces")
        if isinstance(embedded, list) and embedded:
            allowed = frozenset(embedded)
        else:
            allowed = frozenset(ACTIVITY_PRICE_BASE)
    else:
        allowed = frozenset(allowed_pieces)

    raw_keywords = config.get("set_keywords", [])
    if not isinstance(raw_keywords, list) or len(raw_keywords) > 20:
        raise ValueError("套装标识最多可设置20个")
    keywords = []
    for item in raw_keywords:
        keyword = _text(item)
        if len(keyword) > 32:
            raise ValueError("单个套装标识不能超过32个字符")
        if keyword not in keywords:
            keywords.append(keyword)

    raw_mappings = config.get("set_mappings", [])
    if not isinstance(raw_mappings, list) or len(raw_mappings) > 50:
        raise ValueError("套装固定映射最多可设置50个")
    mappings = []
    for item in raw_mappings:
        if not isinstance(item, dict):
            raise ValueError("套装固定映射格式不正确")
        pattern = _text(item.get("pattern"))
        if not pattern or len(pattern) > 64:
            raise ValueError("套装固定映射内容不能为空且不能超过64个字符")
        try:
            pieces = int(item.get("pieces"))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"固定映射“{pattern}”的件数不正确") from exc
        if pieces not in allowed:
            raise ValueError(f"固定映射“{pattern}”的{pieces}件套尚未配置活动价")
        mappings.append({"pattern": pattern, "pieces": pieces})

    if not allowed and (keywords or mappings):
        raise ValueError("该品类无套装档位，不能配置套装识别规则")
    single_rules = _normalize_single_rules(config)

    return {
        "set_keywords": keywords,
        "set_mappings": mappings,
        "single_rules": single_rules,
        # 兼容字段：旧前端仍按单条读取。优先回显传入的旧字段，
        # 新格式（只给 single_rules）时回落到第一条规则，避免出现空值。
        "single_mode": _text(config.get("single_mode")) or single_rules[0]["mode"],
        "single_delimiter": _text(config.get("single_delimiter")) or single_rules[0].get("delimiter", ""),
        "single_marker": _text(config.get("single_marker")) or single_rules[0].get("marker", ""),
        "allowed_pieces": sorted(allowed),
    }


def _normalize_single_rules(config: dict) -> list[dict]:
    """单品货值提取规则：支持多条，按顺序依次尝试（先匹配先用）。

    - 新格式 single_rules: [{"mode": ..., "delimiter"/"marker": ...}, ...]
    - 旧格式 single_mode/single_delimiter/single_marker 自动转成只有一条的列表
    """
    raw_rules = config.get("single_rules")
    if raw_rules is None:
        # 旧格式兼容：单条规则
        raw_rules = [{
            "mode": config.get("single_mode"),
            "delimiter": config.get("single_delimiter"),
            "marker": config.get("single_marker"),
        }]
    if not isinstance(raw_rules, list) or not raw_rules:
        raise ValueError("单品货值提取规则至少需要配置1条")
    if len(raw_rules) > MAX_SINGLE_RULES:
        raise ValueError(f"单品货值提取规则最多可设置{MAX_SINGLE_RULES}条")

    rules = []
    seen = set()
    for index, item in enumerate(raw_rules, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"第{index}条单品货值提取规则格式不正确")
        mode = _text(item.get("mode")) or "last_segment"
        if mode not in SINGLE_PARSE_MODES:
            raise ValueError(f"第{index}条单品货值提取方式不正确")
        delimiter = _text(item.get("delimiter"))
        marker = _text(item.get("marker"))
        if mode in {"first_segment", "last_segment"}:
            if not delimiter or len(delimiter) > 10:
                raise ValueError(f"第{index}条单品分隔符不能为空且不能超过10个字符")
            rule = {"mode": mode, "delimiter": delimiter}
        else:
            if not marker or len(marker) > 32:
                raise ValueError(f"第{index}条单品指定文字不能为空且不能超过32个字符")
            rule = {"mode": mode, "marker": marker}
        key = (rule["mode"], rule.get("delimiter", ""), rule.get("marker", ""))
        if key in seen:
            raise ValueError(f"第{index}条单品货值提取规则与前面的规则重复")
        seen.add(key)
        rules.append(rule)
    return rules


def parse_skc_detail(skc: object, parse_config: Optional[dict] = None, *, normalized: bool = False) -> Optional[dict]:
    value = _text(skc)
    if not value:
        return None

    if parse_config is not None:
        config = parse_config if normalized else normalize_parse_config(parse_config)
        folded_value = value.casefold()
        embedded = config.get("allowed_pieces") if isinstance(config, dict) else None
        # 空列表 = 无套装型品类（不识别任何套装）；缺失 = 旧格式，回落系统基础档位
        allowed_pieces = frozenset(embedded) if isinstance(embedded, list) else frozenset(ACTIVITY_PRICE_BASE)

        for mapping in config["set_mappings"]:
            if mapping["pattern"].casefold() in folded_value:
                return {"kind": "set", "value": float(mapping["pieces"]), "method": f"固定映射：{mapping['pattern']}"}

        for keyword in config["set_keywords"]:
            if keyword:
                match = re.search(rf"(\d+)\s*{re.escape(keyword)}", value, re.IGNORECASE)
                method = f"套装标识：{keyword}"
            else:
                match = re.search(r"(\d+)\s*$", value)
                method = "套装标识：空（末尾数字）"
            if match:
                pieces = int(match.group(1))
                if pieces not in allowed_pieces:
                    # 标识命中但件数不在该品类配置的档位里 → 这不是合法套装，
                    # 继续尝试后面的标识与单品规则（如 "1pc-10" 应识别为单品货值 10）
                    continue
                return {"kind": "set", "value": float(pieces), "method": method}

        # 多条规则按顺序依次尝试，先匹配先用（方案1）
        single_rules = config.get("single_rules")
        if not single_rules:
            # 兜底：未归一化的旧结构
            single_rules = [{
                "mode": config.get("single_mode", "last_segment"),
                "delimiter": config.get("single_delimiter", ""),
                "marker": config.get("single_marker", ""),
            }]
        for index, rule in enumerate(single_rules, start=1):
            mode = rule.get("mode")
            if mode == "first_segment":
                delimiter = rule.get("delimiter", "")
                candidate = value.split(delimiter, 1)[0] if delimiter and delimiter in value else ""
                method = f"第一个“{delimiter}”前的数字"
            elif mode == "last_segment":
                delimiter = rule.get("delimiter", "")
                candidate = value.rsplit(delimiter, 1)[-1] if delimiter and delimiter in value else ""
                method = f"最后一个“{delimiter}”后的数字"
            else:
                marker = rule.get("marker", "")
                match = re.search(rf"{re.escape(marker)}\s*([0-9]+(?:\.[0-9]+)?)", value, re.IGNORECASE) if marker else None
                candidate = match.group(1) if match else ""
                method = f"文字“{marker}”后的数字"
            if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", candidate.strip()):
                if len(single_rules) > 1:
                    method = f"{method}（第{index}条规则）"
                return {"kind": "single", "value": float(candidate), "method": method}
        return None

    set_match = SET_SKC_RE.fullmatch(value)
    if set_match:
        pieces = int(set_match.group(1))
        if pieces not in ACTIVITY_PRICE_BASE:
            return None
        return {"kind": "set", "value": float(pieces), "method": "系统套装格式"}

    single_match = SINGLE_SKC_RE.search(value)
    if single_match:
        return {"kind": "single", "value": float(single_match.group(1)), "method": "系统单品格式"}
    return None


def parse_skc(skc: object, parse_config: Optional[dict] = None, *, normalized: bool = False) -> Optional[Tuple[str, float]]:
    detail = parse_skc_detail(skc, parse_config, normalized=normalized)
    if not detail:
        return None
    return detail["kind"], detail["value"]


def activity_base_price(parsed: Tuple[str, float], settings=None, profit_adjustment: float = 0) -> float:
    kind, value = parsed
    activity_settings = (settings or {}).get("activity", {})
    if kind == "set":
        set_prices = activity_settings.get("set_prices", {})
        key = str(int(value))
        if key in set_prices:
            base = float(set_prices[key])
        elif int(value) in ACTIVITY_PRICE_BASE:
            base = ACTIVITY_PRICE_BASE[int(value)]
        else:
            raise ValueError(f"{int(value)}件套尚未配置活动价")
        return base + float(profit_adjustment)
    tiers = activity_settings.get("single_tiers", [{"min_price": 0, "profit": 0}])
    profit = max((float(tier.get("profit", 0)) for tier in tiers if value >= float(tier.get("min_price", 0))), default=0)
    return value + float(activity_settings.get("headcost", 5)) + float(activity_settings.get("operation_fee", 7)) + profit + float(profit_adjustment)


def _reference_price(value: object) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        price = float(value)
    except (TypeError, ValueError):
        return None
    return price if price >= 0 else None


def _header_last_column(worksheet, header_row: int) -> int:
    """表头实际用到的最右列（受 MAX_CONTENT_SCAN_COLUMNS 限制）。

    预览与正式处理都用它界定「整行是否有内容」的扫描范围，
    这样两边的空 SKC 判定口径保持一致。
    """
    limit = min(int(worksheet.max_column or 0), MAX_CONTENT_SCAN_COLUMNS)
    if not limit:
        return 0
    # read_only 模式下 ws.cell() 每次调用都会重扫 XML，这里只迭代一次表头行
    row_cells = next(
        worksheet.iter_rows(min_row=header_row, max_row=header_row, max_col=limit, values_only=True),
        (),
    )
    last = 0
    for index, value in enumerate(row_cells, start=1):
        if _text(value):
            last = index
    return last


def _row_has_content(worksheet, row: int, last_column: int) -> bool:
    """判断一行是否有实际数据（不看格式产生的空单元格）。

    SKC 列为空时要靠整行其它列区分「真正的数据行」和「Excel 撑大的空行」：
    只要任一列有内容（活动类型、价格、ID 等）就算数据行，整行空白才跳过。
    """
    return any(_text(worksheet.cell(row, column).value) for column in range(1, last_column + 1))


def _cells_have_content(row_cells) -> bool:
    """同 _row_has_content，但用于 read_only 模式的 iter_rows 结果，避免重复扫表。"""
    return any(_text(value) for value in row_cells)


def _cell_at(row_cells, column: int):
    """按 1-based 列号读取 iter_rows 结果；稀疏行返回的元组可能比表头短。"""
    if not column or column - 1 >= len(row_cells):
        return None
    return row_cells[column - 1]


def _uplifted_price(base: float, reference: float, uplift_limit: float) -> float:
    max_cents = min(int(round(max(0, uplift_limit) * 100)), int(round((reference - base) * 100)))
    if max_cents <= 0:
        return round(base, 2)
    uplift_cents = random.randint(1, max_cents)
    return round(base + uplift_cents / 100, 2)


def _delete_rows_bulk(worksheet, rows: list[int]) -> None:
    """批量删除指定行（1-based 行号，可乱序、可重复区间）。

    不用逐行 worksheet.delete_rows(row, 1)：openpyxl 每次调用都要把下方所有
    单元格整体上移，是 O(N²)。7355 行、2954 行待删除的表实测要 ~300 秒。

    这里改成「保留行整体上移覆盖 + 一次性删除尾部」：
      1. 按行号升序扫描，把需要保留的行依次写回目标位置（目标位置 ≤ 源位置，安全）；
      2. 剩余尾部行一次性 delete_rows 删掉。
    总代价 O(N)，实测同一张表降到 1 秒级。
    """
    if not rows:
        return
    total_rows = worksheet.max_row
    max_column = worksheet.max_column
    if not total_rows or not max_column:
        return

    delete_set = {row for row in rows if 1 <= row <= total_rows}
    if not delete_set:
        return

    write_row = 1
    for read_row in range(1, total_rows + 1):
        if read_row in delete_set:
            continue
        if write_row != read_row:
            # 整行搬移：逐个单元格复制值与样式，避免破坏数字格式
            for column in range(1, max_column + 1):
                source = worksheet.cell(read_row, column)
                target = worksheet.cell(write_row, column)
                target.value = source.value
                target.number_format = source.number_format
                target._style = copy(source._style)
        write_row += 1

    remaining = write_row - 1
    if remaining < total_rows:
        worksheet.delete_rows(remaining + 1, total_rows - remaining)


def settings_allowed_pieces(settings=None) -> frozenset[int]:
    """从成本参数中推导品类允许的套装件数（set_prices 的键）。

    - set_prices 为空字典（无套装型品类的合法状态）→ 空集，套装一律不识别
    - set_prices 键缺失（旧快照/旧格式参数）→ 回落到系统基础档位，
      保证历史数据中的套装识别规则仍然可用
    """
    activity = (settings or {}).get("activity", {})
    if not isinstance(activity, dict) or "set_prices" not in activity:
        return frozenset(ACTIVITY_PRICE_BASE)
    set_prices = activity.get("set_prices") or {}
    pieces = set()
    for key in set_prices:
        try:
            pieces.add(int(key))
        except (TypeError, ValueError):
            continue
    return frozenset(pieces)


def _random_price_between(low: float, high: float) -> float:
    low_cents = int(round(float(low) * 100))
    high_cents = max(low_cents, int(round(float(high) * 100)))
    return random.randint(low_cents, high_cents) / 100


def _filter_preview_items(
    items: list[dict],
    result_filter: Optional[str],
    site_filter: Optional[str],
) -> list[dict]:
    filtered = items
    if result_filter:
        filtered = [item for item in filtered if item["result"] == result_filter]
    normalized_site = _text(site_filter)
    if normalized_site:
        filtered = [item for item in filtered if _text(item.get("country")) == normalized_site]
    return filtered


def _cost_preview_result(
    workbook,
    worksheet,
    header_row: int,
    columns: Dict[str, int],
    settings,
    cost_context: dict,
    page: int,
    page_size: int,
    result_filter: Optional[str],
    effective_id_rules: list[dict],
    site_filter: Optional[str] = None,
) -> dict:
    activity_settings = (settings or {}).get("activity", {})
    global_min_percent, global_max_percent = activity_cost.profit_percent_bounds(settings)
    sku_profit_rates = activity_cost.sku_profit_rate_map(effective_id_rules)
    lookup_column = columns.get("sku") or columns["skc"]
    skc_column = columns.get("skc")
    price_column = columns["price"]
    site_column = columns.get("site")
    last_column = max(
        [lookup_column, price_column]
        + ([site_column] if site_column else [])
        + [columns[key] for key in ("spu_id", "skc_id", "sku_id") if key in columns]
    )
    content_last_column = max(last_column, _header_last_column(worksheet, header_row))
    default_site = cost_context.get("default_site") or ""
    items = []
    total = 0
    id_rule_matches = 0

    for row_index, row_cells in enumerate(
        worksheet.iter_rows(min_row=header_row + 1, max_col=content_last_column, values_only=True),
        start=header_row + 1,
    ):
        lookup_sku = _text(_cell_at(row_cells, lookup_column))
        skc_text = _text(_cell_at(row_cells, skc_column)) if skc_column else lookup_sku
        if not lookup_sku and not skc_text and not _cells_have_content(row_cells):
            continue
        total += 1
        reference = _reference_price(_cell_at(row_cells, price_column))
        site = _text(_cell_at(row_cells, site_column)) if site_column else ""
        identifiers = {
            id_type: _cell_at(row_cells, col)
            for col, id_type in (
                (columns.get("spu_id"), "SPU"),
                (columns.get("skc_id"), "SKC"),
                (columns.get("sku_id"), "SKU"),
            )
            if col
        }
        sku_code_text = lookup_sku or skc_text
        override_percent = sku_profit_rates.get(sku_code_text.casefold()) if sku_code_text else None
        if override_percent is not None:
            id_rule_matches += 1
        min_percent, max_percent = activity_cost.profit_percent_bounds(settings, override_percent)
        quote = activity_cost.quote_cost(cost_context, lookup_sku or skc_text, site, default_site)
        plan = activity_cost.plan_cost_price(quote, reference, min_percent, max_percent)
        cost_price = plan.get("cost_price")
        items.append(
            {
                "row": row_index,
                "skc": skc_text or lookup_sku,
                "lookup_sku": lookup_sku or skc_text,
                "country": quote.get("country") or None,
                "cost_price": round(cost_price, 2) if cost_price is not None else None,
                "spu_id": _text(identifiers.get("SPU")) or None,
                "skc_id": _text(identifiers.get("SKC")) or None,
                "sku_id": _text(identifiers.get("SKU")) or None,
                "result": "单品",
                "value": round(cost_price, 2) if cost_price is not None else None,
                "base_price": plan.get("min_price"),
                "reference_price": reference,
                "final_price_low": plan.get("final_low"),
                "final_price_high": plan.get("final_high"),
                "action": plan["action"],
                "reason": plan.get("reason") or None,
                "profit_adjustment": 0,
                "profit_percent_min": round(min_percent, 2),
                "profit_percent_max": round(max_percent, 2),
                "matched_id_type": "SKU" if override_percent is not None else None,
                "matched_id": sku_code_text if override_percent is not None else None,
                "matched_profit_percent": round(override_percent, 2) if override_percent is not None else None,
                "method": quote.get("method") or plan.get("reason") or "飞书SKU成本",
            }
        )

    site_options = list(dict.fromkeys(
        country for country in (_text(item.get("country")) for item in items) if country
    ))
    filtered = _filter_preview_items(items, result_filter, site_filter)
    safe_size = max(1, min(int(page_size or MAX_PREVIEW_ROWS), MAX_PREVIEW_PAGE_SIZE))
    total_items = len(filtered)
    total_pages = max(1, (total_items + safe_size - 1) // safe_size)
    safe_page = max(1, min(int(page or 1), total_pages))
    start = (safe_page - 1) * safe_size
    return {
        "sheet": worksheet.title,
        "header_row": header_row,
        "total_rows": total,
        "single_rows": total,
        "set_rows": 0,
        "unrecognized_rows": 0,
        "unrecognized_skc_total": 0,
        "unrecognized_skcs_truncated": False,
        "unrecognized_skcs": [],
        "id_profit_rule_matches": id_rule_matches,
        "uplift_limit": round(float(activity_settings.get("uplift_limit", 1)), 2),
        "pricing_mode": "inventory_cost",
        "cost_profit_percent_min": round(global_min_percent, 2),
        "cost_profit_percent_max": round(global_max_percent, 2),
        "page": safe_page,
        "page_size": safe_size,
        "total_items": total_items,
        "total_pages": total_pages,
        "result_filter": result_filter or None,
        "site_filter": _text(site_filter) or None,
        "site_options": site_options,
        "items": filtered[start:start + safe_size],
    }


def _cost_process_result(
    workbook,
    worksheet,
    header_row: int,
    columns: Dict[str, int],
    output_path: Path,
    settings,
    cost_context: dict,
    effective_id_rules: list[dict],
) -> dict:
    lookup_column = columns.get("sku") or columns["skc"]
    skc_column = columns.get("skc")
    price_column = columns["price"]
    site_column = columns.get("site")
    content_last_column = _header_last_column(worksheet, header_row)
    default_site = cost_context.get("default_site") or ""
    global_min_percent, global_max_percent = activity_cost.profit_percent_bounds(settings)
    sku_profit_rates = activity_cost.sku_profit_rate_map(effective_id_rules)
    input_data_rows = max(0, worksheet.max_row - header_row)
    rows_to_delete: list[int] = []
    processed = updated = unchanged = skipped = 0
    removed_missing_cost = removed_low_price = 0
    id_rule_matches = 0

    for row in range(header_row + 1, worksheet.max_row + 1):
        lookup_sku = _text(worksheet.cell(row, lookup_column).value)
        skc_text = _text(worksheet.cell(row, skc_column).value) if skc_column else lookup_sku
        if not lookup_sku and not skc_text and not _row_has_content(worksheet, row, content_last_column):
            continue
        reference = _reference_price(worksheet.cell(row, price_column).value)
        site = _text(worksheet.cell(row, site_column).value) if site_column else ""
        quote = activity_cost.quote_cost(cost_context, lookup_sku or skc_text, site, default_site)
        if not quote.get("available"):
            rows_to_delete.append(row)
            removed_missing_cost += 1
            continue
        if reference is None:
            skipped += 1
            continue
        processed += 1
        sku_code_text = lookup_sku or skc_text
        override_percent = sku_profit_rates.get(sku_code_text.casefold()) if sku_code_text else None
        if override_percent is not None:
            id_rule_matches += 1
        min_percent, max_percent = activity_cost.profit_percent_bounds(settings, override_percent)
        plan = activity_cost.plan_cost_price(quote, reference, min_percent, max_percent)
        action = plan["action"]
        if action == "将被删除":
            rows_to_delete.append(row)
            removed_low_price += 1
            continue
        if action == "不变":
            unchanged += 1
            continue
        if action == "调整":
            worksheet.cell(row, price_column).value = _random_price_between(
                plan["final_low"],
                plan["final_high"],
            )
            worksheet.cell(row, price_column).number_format = "0.00"
            updated += 1
            continue
        skipped += 1

    _delete_rows_bulk(worksheet, rows_to_delete)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(output_path)
    return {
        "sheet": worksheet.title,
        "header_row": header_row,
        "input_data_rows": input_data_rows,
        "processed_rows": processed,
        "updated_rows": updated,
        "unchanged_rows": unchanged,
        "removed_rows": len(rows_to_delete),
        "skipped_rows": skipped,
        "remaining_data_rows": input_data_rows - len(rows_to_delete),
        "removed_missing_cost_rows": removed_missing_cost,
        "removed_low_price_rows": removed_low_price,
        "uplift_limit": round(float((settings or {}).get("activity", {}).get("uplift_limit", 1)), 2),
        "pricing_mode": "inventory_cost",
        "cost_profit_percent_min": round(global_min_percent, 2),
        "cost_profit_percent_max": round(global_max_percent, 2),
        "custom_skc_rules": False,
        "id_profit_rule_matches": id_rule_matches,
        "custom_id_profit_rules": False,
        "dropped_unrecognized_rows": 0,
        "drop_all_unrecognized": False,
        "drop_unrecognized_skcs": [],
    }


def preview_activity_workbook(
    source: bytes,
    parse_config: Optional[dict] = None,
    settings=None,
    id_profit_rules: Optional[list[dict]] = None,
    page: int = 1,
    page_size: int = MAX_PREVIEW_ROWS,
    result_filter: Optional[str] = None,
    cost_context: Optional[dict] = None,
    site_filter: Optional[str] = None,
) -> dict:
    """预览识别结果。

    统计数字始终基于全表；明细按 page/page_size 分页返回（真分页，可翻到任意一行）。
    result_filter / site_filter 只影响明细与分页总数，不影响统计。
    """
    if not source:
        raise ValueError("上传的报名表为空")
    workbook = load_workbook(io.BytesIO(source), data_only=False, read_only=True, keep_links=False)
    try:
        worksheet, header_row, columns = _find_headers(workbook, require_skc=cost_context is None)
        if cost_context is not None:
            cost_id_rules = normalize_id_profit_rules(
                id_profit_rules if id_profit_rules is not None else ((settings or {}).get("activity", {}).get("id_profit_rules", []))
            )
            return _cost_preview_result(
                workbook,
                worksheet,
                header_row,
                columns,
                settings,
                cost_context,
                page,
                page_size,
                result_filter,
                cost_id_rules,
                site_filter,
            )
        activity_settings = (settings or {}).get("activity", {})
        effective_parse_config = parse_config if parse_config is not None else activity_settings.get("default_skc_rules")
        normalized = normalize_parse_config(effective_parse_config, allowed_pieces=settings_allowed_pieces(settings))
        effective_id_rules = normalize_id_profit_rules(
            id_profit_rules if id_profit_rules is not None else activity_settings.get("id_profit_rules", [])
        )
        skc_column = columns["skc"]
        price_column = columns["price"]
        site_column = columns.get("site")
        # 需要 SKC/价格列与三个 ID 列中最大者；iter_rows 只到这一列即可
        last_column = max(
            [skc_column, price_column]
            + ([site_column] if site_column else [])
            + [columns[k] for k in ("spu_id", "skc_id", "sku_id") if k in columns]
        )
        # 判定空 SKC 行是否整行空白时要把表头覆盖的列都算进去
        content_last_column = max(last_column, _header_last_column(worksheet, header_row))
        # 列号 → ID 规则类型（SPU/SKC/SKU），与 match_id_profit_rule 的键保持一致
        id_columns = {columns[key]: id_type for id_type, key in (("SPU", "spu_id"), ("SKC", "skc_id"), ("SKU", "sku_id")) if key in columns}
        uplift_limit = float(activity_settings.get("uplift_limit", 1))
        all_items = []
        total = single_rows = set_rows = unrecognized_rows = id_rule_matches = 0
        unrecognized_buckets: Dict[str, dict] = {}
        # read_only 模式下 ws.cell(row, col) 每次调用都重扫 XML 流（O(N²)），
        # 是预览慢的根因；iter_rows 顺序流式读取，一次扫完。
        for row_index, row_cells in enumerate(
            worksheet.iter_rows(min_row=header_row + 1, max_col=content_last_column, values_only=True),
            start=header_row + 1,
        ):
            skc = _cell_at(row_cells, skc_column)
            skc_text = _text(skc)
            # SKC 为空但价格/ID 有内容的行是真实数据行，按「无法识别」统计；
            # 整行空白只可能是 Excel 撑出来的空行，直接跳过。
            if not skc_text and not _cells_have_content(row_cells):
                continue
            total += 1
            site_text = _text(_cell_at(row_cells, site_column)) if site_column else ""
            country = activity_cost.resolve_country(site_text) or site_text
            detail = parse_skc_detail(skc, normalized, normalized=True)
            if detail:
                kind = detail["kind"]
                if kind == "set":
                    set_rows += 1
                else:
                    single_rows += 1
                result = "套装" if kind == "set" else "单品"
                identifiers = {id_type: _cell_at(row_cells, col) for col, id_type in id_columns.items()}
                matched_rule = match_id_profit_rule(identifiers, effective_id_rules)
                adjustment = float(matched_rule["profit"]) if matched_rule else 0
                if matched_rule:
                    id_rule_matches += 1
                base_price = activity_base_price((kind, detail["value"]), settings, adjustment)
                # 正式处理会把价格上浮到 (base, reference] 区间内（受 uplift_limit 封顶）；
                # 预览据此给出实际会写入的价格区间，并标出「参照价低于底价 → 该行会被删除」。
                reference = _reference_price(_cell_at(row_cells, price_column))
                if reference is None:
                    final_low = final_high = None
                    action = "无法识别"
                elif reference < base_price:
                    final_low = final_high = None
                    action = "将被删除"
                else:
                    cap = min(uplift_limit, max(0.0, reference - base_price))
                    final_low = round(base_price, 2)
                    final_high = round(base_price + cap, 2)
                    action = "不变" if abs(reference - base_price) < 0.000001 else "上浮"
                item = {
                    "row": row_index,
                    "skc": _text(skc),
                    "country": country or None,
                    "spu_id": _text(identifiers.get("SPU")) or None,
                    "skc_id": _text(identifiers.get("SKC")) or None,
                    "sku_id": _text(identifiers.get("SKU")) or None,
                    "result": result,
                    "value": detail["value"],
                    "base_price": round(base_price, 2),
                    "reference_price": reference,
                    "final_price_low": final_low,
                    "final_price_high": final_high,
                    "action": action,
                    "profit_adjustment": round(adjustment, 2),
                    "matched_id_type": matched_rule["id_type"] if matched_rule else None,
                    "matched_id": matched_rule["matched_id"] if matched_rule else None,
                    "method": detail["method"],
                }
            else:
                unrecognized_rows += 1
                bucket = unrecognized_buckets.get(skc_text)
                if bucket is None:
                    bucket = {"skc": skc_text, "count": 0, "rows": []}
                    unrecognized_buckets[skc_text] = bucket
                bucket["count"] += 1
                # 示例行号只留前若干条，避免极端表格把接口响应撑爆
                if len(bucket["rows"]) < MAX_UNRECOGNIZED_ROWS_PER_SKC:
                    bucket["rows"].append(row_index)
                item = {
                    "row": row_index,
                    "skc": skc_text,
                    "country": country or None,
                    "result": "无法识别",
                    "value": None,
                    "base_price": None,
                    "reference_price": _reference_price(_cell_at(row_cells, price_column)),
                    "final_price_low": None,
                    "final_price_high": None,
                    "action": "无法识别",
                    "method": "SKC货号为空" if not skc_text else "未匹配规则或套装件数未配置",
                }
            all_items.append(item)

        # 无法识别的 SKC 聚合（始终基于全表，不受 result_filter 与分页影响）。
        # 行数降序 + SKC 升序保证顺序稳定；列表长度与每个 SKC 的示例行号都有上限，
        # 被截断时由前端用 drop_all_unrecognized 兜底「删除全部」。
        unrecognized_ordered = sorted(unrecognized_buckets.values(), key=lambda bucket: (-bucket["count"], bucket["skc"]))
        unrecognized_skc_total = len(unrecognized_ordered)
        unrecognized_skcs_truncated = unrecognized_skc_total > MAX_UNRECOGNIZED_SKCS
        unrecognized_skcs = [
            {**bucket, "rows_truncated": bucket["count"] > len(bucket["rows"])}
            for bucket in unrecognized_ordered[:MAX_UNRECOGNIZED_SKCS]
        ]
        # 明细过滤（只影响明细，不影响上面的全量统计）
        site_options = list(dict.fromkeys(
            country for country in (_text(item.get("country")) for item in all_items) if country
        ))
        filtered = _filter_preview_items(all_items, result_filter, site_filter)
        safe_size = max(1, min(int(page_size or MAX_PREVIEW_ROWS), MAX_PREVIEW_PAGE_SIZE))
        total_items = len(filtered)
        total_pages = max(1, (total_items + safe_size - 1) // safe_size)
        safe_page = max(1, min(int(page or 1), total_pages))
        start = (safe_page - 1) * safe_size
        return {
            "sheet": worksheet.title,
            "header_row": header_row,
            "total_rows": total,
            "single_rows": single_rows,
            "set_rows": set_rows,
            "unrecognized_rows": unrecognized_rows,
            "unrecognized_skc_total": unrecognized_skc_total,
            "unrecognized_skcs_truncated": unrecognized_skcs_truncated,
            "unrecognized_skcs": unrecognized_skcs,
            "id_profit_rule_matches": id_rule_matches,
            "uplift_limit": round(uplift_limit, 2),
            "page": safe_page,
            "page_size": safe_size,
            "total_items": total_items,
            "total_pages": total_pages,
            "result_filter": result_filter or None,
            "site_filter": _text(site_filter) or None,
            "site_options": site_options,
            "items": filtered[start:start + safe_size],
        }
    finally:
        workbook.close()


def process_activity_workbook(
    source: bytes,
    output_path: Path,
    settings=None,
    parse_config: Optional[dict] = None,
    id_profit_rules: Optional[list[dict]] = None,
    drop_unrecognized_skcs: Optional[list[str]] = None,
    drop_all_unrecognized: bool = False,
    cost_context: Optional[dict] = None,
) -> dict:
    if not source:
        raise ValueError("上传的报名表为空")

    workbook = load_workbook(io.BytesIO(source), data_only=False, keep_links=False)
    try:
        worksheet, header_row, columns = _find_headers(workbook, require_skc=cost_context is None)
        if cost_context is not None:
            cost_id_rules = normalize_id_profit_rules(
                id_profit_rules if id_profit_rules is not None else ((settings or {}).get("activity", {}).get("id_profit_rules", []))
            )
            return _cost_process_result(
                workbook,
                worksheet,
                header_row,
                columns,
                output_path,
                settings,
                cost_context,
                cost_id_rules,
            )
        activity_settings = (settings or {}).get("activity", {})
        custom_parse_config = parse_config is not None
        effective_parse_config = parse_config if custom_parse_config else activity_settings.get("default_skc_rules")
        normalized_parse_config = normalize_parse_config(effective_parse_config, allowed_pieces=settings_allowed_pieces(settings))
        effective_id_rules = normalize_id_profit_rules(
            id_profit_rules if id_profit_rules is not None else activity_settings.get("id_profit_rules", [])
        )
        price_column = columns["price"]
        skc_column = columns["skc"]
        content_last_column = _header_last_column(worksheet, header_row)
        uplift_limit = float(activity_settings.get("uplift_limit", 1))
        rows_to_delete = []
        # 用户勾选要删除的 SKC，按原文精确匹配：识别结果是 SKC 文本的纯函数，
        # 同一文本结果必然相同，因此不会误删能识别出价格的行
        drop_skc_set = set(normalize_drop_skc_list(drop_unrecognized_skcs))
        drop_everything = bool(drop_all_unrecognized)
        dropped_unrecognized = 0
        updated = 0
        unchanged = 0
        skipped = 0
        processed = 0
        id_rule_matches = 0
        input_data_rows = max(0, worksheet.max_row - header_row)

        for row in range(header_row + 1, worksheet.max_row + 1):
            skc = worksheet.cell(row, skc_column).value
            skc_text = _text(skc)
            # 空 SKC 但行内还有其他内容 → 视为无法识别（可选删除）；整行空白才跳过
            if not skc_text and not _row_has_content(worksheet, row, content_last_column):
                continue
            parsed = parse_skc(skc, normalized_parse_config, normalized=True)
            reference = _reference_price(worksheet.cell(row, price_column).value)
            if parsed is None:
                # 识别失败的 SKC：只有用户明确选择（勾选该 SKC、或勾选删除全部）才删行；
                # 否则（用户主动取消默认删除）原样保留并计入 skipped
                if drop_everything or skc_text in drop_skc_set:
                    rows_to_delete.append(row)
                    dropped_unrecognized += 1
                else:
                    skipped += 1
                continue
            if reference is None:
                skipped += 1
                continue

            processed += 1
            identifiers = {
                id_type: worksheet.cell(row, columns[id_key]).value
                for id_type, id_key in (("SPU", "spu_id"), ("SKC", "skc_id"), ("SKU", "sku_id"))
                if id_key in columns
            }
            matched_rule = match_id_profit_rule(identifiers, effective_id_rules)
            adjustment = float(matched_rule["profit"]) if matched_rule else 0
            if matched_rule:
                id_rule_matches += 1
            base = activity_base_price(parsed, settings, adjustment)
            if reference < base:
                rows_to_delete.append(row)
                continue
            if abs(reference - base) < 0.000001:
                unchanged += 1
                continue

            worksheet.cell(row, price_column).value = _uplifted_price(base, reference, uplift_limit)
            worksheet.cell(row, price_column).number_format = "0.00"
            updated += 1

        _delete_rows_bulk(worksheet, rows_to_delete)

        output_path.parent.mkdir(parents=True, exist_ok=True)
        workbook.save(output_path)
        return {
            "sheet": worksheet.title,
            "header_row": header_row,
            "input_data_rows": input_data_rows,
            "processed_rows": processed,
            "updated_rows": updated,
            "unchanged_rows": unchanged,
            "removed_rows": len(rows_to_delete),
            "skipped_rows": skipped,
            "remaining_data_rows": input_data_rows - len(rows_to_delete),
            "uplift_limit": round(uplift_limit, 2),
            "custom_skc_rules": custom_parse_config,
            "id_profit_rule_matches": id_rule_matches,
            "custom_id_profit_rules": id_profit_rules is not None,
            "dropped_unrecognized_rows": dropped_unrecognized,
            "drop_all_unrecognized": drop_everything,
            "drop_unrecognized_skcs": sorted(drop_skc_set),
        }
    finally:
        workbook.close()
