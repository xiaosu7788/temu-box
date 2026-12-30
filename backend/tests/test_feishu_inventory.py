import socket
import urllib.request

import pytest

from app.database import delete_feishu_inventory_snapshot, save_feishu_inventory_snapshot
from app.services import feishu_inventory
from app.services.inventory import build_inventory_filter_options, filter_catalog_items, resolve_profile


def test_feishu_inventory_maps_new_columns_without_excel_parser():
    records = [
        {
            "record_id": "rec1",
            "fields": {
                "子SKU编码": "k18-001-pk",
                "不含税采购价": "120",
                "子SKU产品名": "婴儿床",
                "父SKU编码": "K18-001",
                "供应商": ["测试供应商"],
                "品牌(印刷)": "UBRAVOO",
                "产品状态": "在售",
            },
        },
        {
            "record_id": "rec2",
            "fields": {
                "子SKU编码": "K18-001-PK",
                "不含税采购价": 118,
                "子SKU产品名": "重复记录",
                "外箱长CM": 120,
            },
        },
        {"record_id": "rec3", "fields": {"子SKU产品名": "无编码记录"}},
    ]

    catalog, skipped = feishu_inventory.map_records(records)

    assert skipped == 1
    assert list(catalog) == ["K18-001-PK"]
    assert catalog["K18-001-PK"]["price"] == 118
    assert catalog["K18-001-PK"]["product_name"] == "婴儿床"
    assert catalog["K18-001-PK"]["parent_sku"] == "K18-001"
    assert catalog["K18-001-PK"]["source_sheet"] == "SKU基础信息表"
    assert catalog["K18-001-PK"]["record_id"] == "rec1"
    assert catalog["K18-001-PK"]["fields"]["外箱长CM"] == "120"
    assert catalog["K18-001-PK"]["fields"]["供应商"] == "测试供应商"
    assert feishu_inventory.collect_columns(records) == [
        "子SKU编码",
        "不含税采购价",
        "子SKU产品名",
        "父SKU编码",
        "供应商",
        "品牌(印刷)",
        "产品状态",
        "外箱长CM",
    ]


def test_feishu_inventory_filter_keeps_new_fields_and_existing_contract():
    catalog, _ = feishu_inventory.map_records(
        [
            {
                "record_id": "rec1",
                "fields": {
                    "子SKU编码": "SKU-001",
                    "不含税采购价": 20,
                    "子SKU产品名": "床头柜",
                    "供应商": "供应商A",
                    "品牌(印刷)": "BRAND",
                    "产品状态": "在售",
                    "头程成本-DE": "12.5",
                },
            }
        ]
    )

    items = filter_catalog_items(catalog, query="床头柜")
    assert len(items) == 1
    assert items[0]["sku"] == "SKU-001"
    assert items[0]["product_name"] == "床头柜"
    assert items[0]["source_sheet"] == "SKU基础信息表"
    assert items[0]["fields"]["头程成本-DE"] == "12.5"
    assert filter_catalog_items(catalog, query="12.5")
    assert resolve_profile("FEISHU")["source_type"] == "feishu"


def test_feishu_inventory_filters_supplier_origin_status_and_costs():
    catalog, _ = feishu_inventory.map_records(
        [
            {
                "record_id": "rec1",
                "fields": {
                    "子SKU编码": "SKU-001",
                    "子SKU产品名": "床头柜A",
                    "供应商": "供应商A",
                    "发货地": "河北邢台",
                    "产品状态": "在售",
                    "成本核算-德国-海外仓履约（自动）": "100.50",
                    "成本核算-英国-海外仓履约（自动）": "80",
                },
            },
            {
                "record_id": "rec2",
                "fields": {
                    "子SKU编码": "SKU-002",
                    "子SKU产品名": "床头柜B",
                    "供应商": "供应商B",
                    "发货地": "浙江金华",
                    "产品状态": "清仓",
                    "成本核算-德国-海外仓履约（自动）": "",
                    "成本核算-英国-海外仓履约（自动）": "120",
                },
            },
        ]
    )

    assert [item["sku"] for item in filter_catalog_items(
        catalog,
        supplier="供应商A",
        ship_from="河北邢台",
        product_status="在售",
        germany_cost_min=90,
        germany_cost_max=110,
        uk_cost_min=70,
        uk_cost_max=90,
    )] == ["SKU-001"]
    assert [item["sku"] for item in filter_catalog_items(catalog, germany_cost_min=0)] == ["SKU-001"]
    assert [item["sku"] for item in filter_catalog_items(catalog, product_status="清仓")] == ["SKU-002"]

    options = build_inventory_filter_options(catalog)
    assert options["suppliers"] == ["供应商A", "供应商B"]
    assert options["ship_from"] == ["河北邢台", "浙江金华"]
    assert options["product_statuses"] == ["在售", "清仓"]
    assert options["source_sheets"] == ["SKU基础信息表"]


def test_feishu_status_exposes_dynamic_columns(monkeypatch):
    records = [
        {
            "record_id": "rec1",
            "fields": {
                "子SKU编码": "SKU-001",
                "子SKU产品名": "床头柜",
                "头程成本-DE": "12.5",
            },
        }
    ]
    catalog, _ = feishu_inventory.map_records(records)
    monkeypatch.setattr(feishu_inventory, "is_configured", lambda: True)
    company_id = 987654
    delete_feishu_inventory_snapshot(company_id)
    save_feishu_inventory_snapshot(
        company_id,
        catalog,
        feishu_inventory.order_columns(feishu_inventory.collect_columns(records)),
        record_count=1,
    )

    try:
        result = feishu_inventory.status(company_id)

        assert result["source_type"] == "feishu"
        assert result["read_only"] is True
        assert result["exists"] is True
        assert result["columns"] == ["子SKU编码", "子SKU产品名", "头程成本-DE"]
    finally:
        delete_feishu_inventory_snapshot(company_id)


def test_feishu_oauth_refresh_uses_form_encoding(monkeypatch):
    captured = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return b'{"access_token":"token","expires_in":7200}'

    def fake_urlopen(request, timeout=0):
        captured["body"] = request.data.decode("utf-8")
        captured["content_type"] = request.headers.get("Content-type")
        return FakeResponse()

    monkeypatch.setattr(feishu_inventory.urllib.request, "urlopen", fake_urlopen)

    payload = feishu_inventory._request_form_json(
        "https://example.test/oauth/token",
        {"grant_type": "refresh_token", "client_id": "app", "refresh_token": "rt"},
    )

    assert payload["access_token"] == "token"
    assert "grant_type=refresh_token" in captured["body"]
    assert captured["content_type"] == "application/x-www-form-urlencoded"


def test_feishu_columns_put_requested_fields_first():
    columns = [
        "1688商品链接",
        "子SKU编码",
        "发货地",
        "供应商",
        "子SKU产品名",
        "成本核算-英国-海外仓履约（自动）",
        "成本核算-德国-海外仓履约（自动）",
        "原列A",
    ]

    assert feishu_inventory.order_columns(columns) == [
        "子SKU编码",
        "成本核算-德国-海外仓履约（自动）",
        "成本核算-英国-海外仓履约（自动）",
        "子SKU产品名",
        "供应商",
        "发货地",
        "1688商品链接",
        "原列A",
    ]


def test_feishu_link_field_keeps_url_for_frontend_click():
    value = feishu_inventory._flatten_value(
        {"link": "https://example.com/product/1", "text": "商品链接"}
    )
    assert value == "https://example.com/product/1"


def test_fetch_raw_records_retries_when_feishu_data_not_ready(monkeypatch):
    calls: list[str] = []
    record_attempts = 0

    def fake_request(url, **_kwargs):
        nonlocal record_attempts
        calls.append(url)
        if "/wiki/" in url:
            return {
                "data": {
                    "node": {
                        "obj_type": "bitable",
                        "obj_token": "app-token",
                        "title": "供应商管理",
                    }
                }
            }
        record_attempts += 1
        if record_attempts == 1:
            raise feishu_inventory.FeishuInventoryError(
                "飞书接口请求失败，HTTP 400，错误码 1254607: Data not ready, please try again later",
                code=1254607,
                http_status=400,
            )
        return {
            "data": {
                "items": [{"record_id": "rec1", "fields": {"供应商": "中山家力宝"}}],
                "has_more": False,
            }
        }

    monkeypatch.setattr(feishu_inventory, "_request_with_token", fake_request)
    monkeypatch.setattr(feishu_inventory.time, "sleep", lambda _seconds: None)

    records, title = feishu_inventory.fetch_raw_records(
        "https://example.feishu.cn/wiki/node?table=tbl&view=vew"
    )

    assert title == "供应商管理"
    assert records[0]["fields"]["供应商"] == "中山家力宝"
    assert record_attempts == 2
    assert len(calls) == 3


def test_request_json_converts_socket_timeout(monkeypatch):
    def raise_timeout(*_args, **_kwargs):
        raise socket.timeout("read timed out")

    monkeypatch.setattr(urllib.request, "urlopen", raise_timeout)

    with pytest.raises(feishu_inventory.FeishuInventoryError) as captured:
        feishu_inventory._request_json("https://open.feishu.cn/open-apis/bitable/v1/test")

    assert captured.value.http_status == 504
    assert "超时" in str(captured.value)


def test_fetch_raw_records_does_not_retry_timeout(monkeypatch):
    calls: list[str] = []

    def fake_request(url, **_kwargs):
        calls.append(url)
        if "/wiki/" in url:
            return {
                "data": {
                    "node": {
                        "obj_type": "bitable",
                        "obj_token": "app-token",
                        "title": "供应商管理",
                    }
                }
            }
        raise feishu_inventory.FeishuInventoryError(
            "请求飞书接口超时，请稍后重试",
            http_status=504,
        )

    monkeypatch.setattr(feishu_inventory, "_request_with_token", fake_request)
    monkeypatch.setattr(feishu_inventory.time, "sleep", lambda _seconds: None)

    with pytest.raises(feishu_inventory.FeishuInventoryError, match="超时"):
        feishu_inventory.fetch_raw_records(
            "https://example.feishu.cn/wiki/node?table=tbl&view=vew"
        )

    assert len(calls) == 2


def test_feishu_image_field_flattens_to_proxy_url():
    fields = feishu_inventory.flatten_record_fields(
        {
            "fields": {
                "白底图": [
                    {
                        "attachmentToken": "img-token",
                        "extra": "extra-value",
                        "mimeType": "image/jpeg",
                        "name": "white.jpg",
                    }
                ]
            }
        }
    )

    assert fields["白底图"] == "/api/feishu-media?token=img-token&extra=extra-value"


def test_feishu_media_download_uses_disk_cache(monkeypatch):
    monkeypatch.setattr(
        feishu_inventory,
        "MEDIA_CACHE_DIR",
        feishu_inventory.DATA_DIR / "cache" / "feishu-media-test",
    )
    calls = []

    def fake_request_bytes(url, *, access_token, timeout):
        calls.append(url)
        return b"\x89PNG\r\n\x1a\nimage-bytes", "image/png"

    monkeypatch.setattr(feishu_inventory, "_request_bytes", fake_request_bytes)
    monkeypatch.setattr(
        feishu_inventory,
        "get_user_access_token",
        lambda force_refresh=False: "test-token",
    )

    first = feishu_inventory.download_media("media-cache-token", "extra-a")
    second = feishu_inventory.download_media("media-cache-token", "extra-a")
    assert first == second == (b"\x89PNG\r\n\x1a\nimage-bytes", "image/png")
    assert len(calls) == 1

    feishu_inventory.download_media("media-cache-token", "extra-b")
    assert len(calls) == 2
