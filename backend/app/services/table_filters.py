from __future__ import annotations

import json
import re
from typing import Any, Iterable, Optional


FILTER_OPERATORS = {
    "contains",
    "not_contains",
    "equals",
    "not_equals",
    "starts_with",
    "ends_with",
    "is_empty",
    "not_empty",
    "gt",
    "gte",
    "lt",
    "lte",
}
VALUELESS_OPERATORS = {"is_empty", "not_empty"}
MAX_FILTERS = 40
MAX_COLUMN_LENGTH = 255
MAX_VALUE_LENGTH = 500
_MULTI_VALUE_SPLIT_RE = re.compile(r"[,，\n\r;；、]+")


def is_multi_value_column(column: Any) -> bool:
    text = str(column or "").strip().casefold()
    return "sku" in text and "清单" in text


def split_multi_value(column: Any, value: Any) -> list[str]:
    text = "" if value is None else str(value).strip()
    if not text:
        return []
    if not is_multi_value_column(column):
        return [text]
    result: list[str] = []
    seen: set[str] = set()
    for part in _MULTI_VALUE_SPLIT_RE.split(text):
        token = part.strip()
        if token and token not in seen:
            seen.add(token)
            result.append(token)
    return result


def parse_table_filters(raw: Any, match: str = "all") -> tuple[list[dict[str, str]], str]:
    """Parse JSON filters from a query string and validate their shape."""
    normalized_match = "any" if str(match or "").strip().lower() == "any" else "all"
    if raw in (None, ""):
        return [], normalized_match
    if isinstance(raw, str):
        if not raw.strip():
            return [], normalized_match
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError("筛选条件格式不正确") from exc
    else:
        payload = raw
    if not isinstance(payload, list):
        raise ValueError("筛选条件必须是数组")
    if len(payload) > MAX_FILTERS:
        raise ValueError(f"筛选条件最多 {MAX_FILTERS} 条")
    parsed: list[dict[str, str]] = []
    for item in payload:
        if not isinstance(item, dict):
            raise ValueError("筛选条件格式不正确")
        column = str(item.get("column") or "").strip()
        operator = str(item.get("operator") or "").strip()
        if not column:
            raise ValueError("筛选条件缺少列名")
        if len(column) > MAX_COLUMN_LENGTH:
            raise ValueError("筛选列名过长")
        if operator not in FILTER_OPERATORS:
            raise ValueError(f"不支持的筛选操作：{operator or '空'}")
        value = str(item.get("value") if item.get("value") is not None else "").strip()
        if operator not in VALUELESS_OPERATORS and not value:
            raise ValueError(f"条件「{column}」需要填写筛选值")
        if len(value) > MAX_VALUE_LENGTH:
            raise ValueError(f"条件「{column}」的筛选值过长")
        parsed.append(
            {
                "column": column,
                "operator": operator,
                "value": value,
            }
        )
    return parsed, normalized_match


def _to_number(value: str) -> Optional[float]:
    text = str(value or "").strip().replace(",", "")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _compare_values(actual: str, expected: str, operator: str) -> bool:
    if not actual:
        return False
    left_number = _to_number(actual)
    right_number = _to_number(expected)
    if left_number is not None and right_number is not None:
        left: Any = left_number
        right: Any = right_number
    else:
        left = actual.casefold()
        right = expected.casefold()
    if operator == "gt":
        return left > right
    if operator == "gte":
        return left >= right
    if operator == "lt":
        return left < right
    if operator == "lte":
        return left <= right
    return False


def matches_filter_value(value: Any, condition: dict[str, str]) -> bool:
    column = str(condition.get("column") or "")
    operator = str(condition.get("operator") or "")
    expected = str(condition.get("value") or "").strip()
    actual = "" if value is None else str(value).strip()
    actual_folded = actual.casefold()
    expected_folded = expected.casefold()
    if operator == "is_empty":
        return not actual
    if operator == "not_empty":
        return bool(actual)
    if operator == "contains":
        return expected_folded in actual_folded
    if operator == "not_contains":
        return expected_folded not in actual_folded
    if is_multi_value_column(column):
        tokens = [token.casefold() for token in split_multi_value(column, actual)]
        if operator == "equals":
            return expected_folded in tokens
        if operator == "not_equals":
            return expected_folded not in tokens
        if operator == "starts_with":
            return any(token.startswith(expected_folded) for token in tokens)
        if operator == "ends_with":
            return any(token.endswith(expected_folded) for token in tokens)
    if operator == "equals":
        return actual_folded == expected_folded
    if operator == "not_equals":
        return actual_folded != expected_folded
    if operator == "starts_with":
        return actual_folded.startswith(expected_folded)
    if operator == "ends_with":
        return actual_folded.endswith(expected_folded)
    if operator in {"gt", "gte", "lt", "lte"}:
        return _compare_values(actual, expected, operator)
    return False


def matches_table_filters(
    fields: Any,
    filters: Optional[Iterable[dict[str, str]]],
    match: str = "all",
) -> bool:
    conditions = [item for item in (filters or []) if isinstance(item, dict)]
    if not conditions:
        return True
    field_map = fields if isinstance(fields, dict) else {}

    def check(condition: dict[str, str]) -> bool:
        column = str(condition.get("column") or "")
        return matches_filter_value(field_map.get(column), condition)

    results = (check(condition) for condition in conditions)
    if str(match or "").lower() == "any":
        return any(results)
    return all(results)
