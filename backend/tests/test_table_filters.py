import pytest

from app.services.inventory import filter_catalog_items
from app.services.table_filters import matches_table_filters, parse_table_filters


def test_parse_table_filters_validates_and_normalizes():
    filters, match = parse_table_filters(
        '[{"column":"目的国","operator":"equals","value":" 德国 "},'
        '{"column":"创建日期","operator":"gte","value":"2026/01/01"}]',
        "ANY",
    )
    assert match == "any"
    assert filters == [
        {"column": "目的国", "operator": "equals", "value": "德国"},
        {"column": "创建日期", "operator": "gte", "value": "2026/01/01"},
    ]

    with pytest.raises(ValueError, match="格式"):
        parse_table_filters("{bad json")
    with pytest.raises(ValueError, match="筛选值"):
        parse_table_filters('[{"column":"目的国","operator":"equals","value":""}]')
    with pytest.raises(ValueError, match="不支持"):
        parse_table_filters('[{"column":"目的国","operator":"regex","value":"DE"}]')


def test_matches_table_filters_supports_all_and_any_conditions():
    fields = {"目的国": "德国", "创建日期": "2026/01/05", "供应商": "中山家力宝"}
    assert matches_table_filters(
        fields,
        [
            {"column": "目的国", "operator": "equals", "value": "德国"},
            {"column": "创建日期", "operator": "gte", "value": "2026/01/01"},
        ],
    )
    assert not matches_table_filters(
        fields,
        [
            {"column": "目的国", "operator": "equals", "value": "英国"},
            {"column": "创建日期", "operator": "gte", "value": "2026/01/01"},
        ],
    )
    assert matches_table_filters(
        fields,
        [
            {"column": "目的国", "operator": "equals", "value": "英国"},
            {"column": "创建日期", "operator": "gte", "value": "2026/01/01"},
        ],
        "any",
    )
    assert matches_table_filters(
        fields,
        [{"column": "供应商", "operator": "contains", "value": "家力"}],
    )
    assert matches_table_filters(
        fields,
        [{"column": "不存在字段", "operator": "is_empty", "value": ""}],
    )


def test_filter_catalog_items_applies_generic_column_filters():
    catalog = {
        "SKU-1": {
            "sku": "SKU-1",
            "set_type": "单品",
            "fields": {"目的国": "德国", "创建日期": "2026/01/05", "供应商": "中山家力宝"},
        },
        "SKU-2": {
            "sku": "SKU-2",
            "set_type": "套装",
            "fields": {"目的国": "英国", "创建日期": "2025/12/20", "供应商": "宁波工厂"},
        },
    }
    filtered = filter_catalog_items(
        catalog,
        filters=[
            {"column": "目的国", "operator": "equals", "value": "德国"},
            {"column": "创建日期", "operator": "gte", "value": "2026/01/01"},
        ],
        filter_match="all",
    )
    assert [item["sku"] for item in filtered] == ["SKU-1"]

    either = filter_catalog_items(
        catalog,
        filters=[
            {"column": "目的国", "operator": "equals", "value": "英国"},
            {"column": "供应商", "operator": "contains", "value": "宁波"},
        ],
        filter_match="any",
    )
    assert [item["sku"] for item in either] == ["SKU-2"]
