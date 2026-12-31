import threading
import time

import pytest

from fastapi.testclient import TestClient

from app.main import app
from app.database import (
    create_company,
    create_user,
    delete_feishu_table_source,
    ensure_feishu_primary_table_source,
    list_feishu_table_sources,
)
from app.services import feishu_inventory, feishu_tables
from app.services.auth import hash_password


def _cleanup_company(company_id: int) -> None:
    for source in list_feishu_table_sources(company_id):
        delete_feishu_table_source(int(source["id"]))


def test_feishu_tables_crud_and_primary_protection():
    company_id = 987701
    _cleanup_company(company_id)
    try:
        primary = ensure_feishu_primary_table_source(
            company_id,
            "https://example.feishu.cn/wiki/primary-token?table=tblPrimary&view=vewPrimary",
            "SKU基础信息表",
        )
        assert primary and primary["is_primary"] is True
        custom = feishu_tables.create_table(
            company_id,
            "供应商管理",
            "https://example.feishu.cn/wiki/vendor-token?table=tblVendor&view=vewVendor",
        )

        tables = feishu_tables.list_tables(company_id)
        assert [table["name"] for table in tables] == ["SKU基础信息表", "供应商管理"]
        assert tables[0]["is_primary"] is True
        assert tables[1]["table_role"] == "custom"
        assert tables[1]["use_view"] is True

        with pytest.raises(feishu_tables.FeishuTableError, match="已经接入"):
            feishu_tables.create_table(
                company_id,
                "重复表",
                "https://example.feishu.cn/wiki/vendor-token?table=tblVendor&view=vewVendor",
            )
        with pytest.raises(feishu_tables.FeishuTableError, match="不能删除"):
            feishu_tables.delete_table(company_id, int(primary["id"]))
        with pytest.raises(feishu_tables.FeishuTableError, match="不能停用"):
            feishu_tables.update_table(
                company_id,
                int(primary["id"]),
                name="SKU基础信息表",
                wiki_url=primary["wiki_url"],
                enabled=False,
            )

        updated = feishu_tables.update_table(
            company_id,
            int(custom["id"]),
            name="供应商资料",
            wiki_url=custom["wiki_url"],
            enabled=False,
        )
        assert updated["name"] == "供应商资料"
        assert updated["enabled"] is False
        assert [table["name"] for table in feishu_tables.list_tables(company_id)] == ["SKU基础信息表"]
        assert len(feishu_tables.list_tables(company_id, include_disabled=True)) == 2

        feishu_tables.delete_table(company_id, int(custom["id"]))
        assert [table["id"] for table in feishu_tables.list_tables(company_id, include_disabled=True)] == [
            int(primary["id"])
        ]
    finally:
        _cleanup_company(company_id)



def test_feishu_custom_table_sync_search_and_pagination(monkeypatch):
    company_id = 987702
    _cleanup_company(company_id)
    try:
        source = feishu_tables.create_table(
            company_id,
            "供应商管理",
            "https://example.feishu.cn/wiki/vendor-token?table=tblVendor&view=vewVendor",
        )
        captured_sync_options: dict = {}

        def fake_fetch(_url, **kwargs):
            captured_sync_options.update(kwargs)
            return (
                [
                    {
                        "record_id": "rec-a",
                        "fields": {"供应商": "中山家力宝", "发货地": "广东中山"},
                    },
                    {
                        "record_id": "rec-b",
                        "fields": {"供应商": "宁波工厂", "发货地": "浙江宁波"},
                    },
                ],
                "供应商管理",
            )

        monkeypatch.setattr(
            feishu_inventory,
            "fetch_raw_records",
            fake_fetch,
        )

        synced = feishu_tables.sync_source(int(source["id"]), company_id=company_id)
        assert synced["record_count"] == 2
        assert synced["last_error"] == ""
        assert captured_sync_options == {
            "use_view": True,
            "page_size": 500,
            "page_timeout": 45,
            "progress": None,
            "format_fields": True,
        }

        result = feishu_tables.get_records(company_id, int(source["id"]), query="中山", page=1, page_size=10)
        assert result["total"] == 1
        assert result["columns"] == ["供应商", "发货地"]
        assert result["items"][0]["fields"]["供应商"] == "中山家力宝"
        assert result["items"][0]["product_name"] == "中山家力宝"

        all_records = feishu_tables.get_records(company_id, int(source["id"]), page=1, page_size=10)
        assert all_records["total"] == 2
        assert [item["sku"] for item in all_records["items"]] == ["rec-a", "rec-b"]
    finally:
        _cleanup_company(company_id)


def test_feishu_custom_table_sync_failure_is_recorded(monkeypatch):
    company_id = 987703
    _cleanup_company(company_id)
    try:
        source = feishu_tables.create_table(
            company_id,
            "异常表",
            "https://example.feishu.cn/wiki/broken-token?table=tblBroken&view=vewBroken",
        )

        def fail(_url, **_kwargs):
            raise feishu_inventory.FeishuInventoryError("飞书接口不可用")

        monkeypatch.setattr(feishu_inventory, "fetch_raw_records", fail)
        with pytest.raises(feishu_inventory.FeishuInventoryError, match="飞书接口不可用"):
            feishu_tables.sync_source(int(source["id"]), company_id=company_id)

        stored = next(
            table for table in feishu_tables.list_tables(company_id, include_disabled=True)
            if table["id"] == source["id"]
        )
        assert "飞书接口不可用" in stored["last_error"]
    finally:
        _cleanup_company(company_id)


def test_feishu_custom_table_records_support_multi_condition_filters(monkeypatch):
    company_id = 987708
    _cleanup_company(company_id)
    try:
        source = feishu_tables.create_table(
            company_id,
            "筛选测试",
            "https://example.feishu.cn/wiki/filter-token?table=tblFilter&view=vewFilter",
        )

        def fake_fetch(_url, **kwargs):
            return (
                [
                    {
                        "record_id": "rec-1",
                        "fields": {"目的国": "德国", "创建日期": "2026/01/05", "供应商": "中山家力宝"},
                    },
                    {
                        "record_id": "rec-2",
                        "fields": {"目的国": "英国", "创建日期": "2025/12/20", "供应商": "宁波工厂"},
                    },
                    {
                        "record_id": "rec-3",
                        "fields": {"目的国": "德国", "创建日期": "2025/12/20", "供应商": "宁波工厂"},
                    },
                ],
                "筛选测试",
            )

        monkeypatch.setattr(feishu_inventory, "fetch_raw_records", fake_fetch)
        feishu_tables.sync_source(int(source["id"]), company_id=company_id)

        column_values = feishu_tables.list_column_values(
            company_id,
            int(source["id"]),
            "目的国",
        )
        assert column_values == {"column": "目的国", "values": ["德国", "英国"]}

        all_match = feishu_tables.get_records(
            company_id,
            int(source["id"]),
            filters=[
                {"column": "目的国", "operator": "equals", "value": "德国"},
                {"column": "创建日期", "operator": "gte", "value": "2026/01/01"},
            ],
            filter_match="all",
        )
        assert [item["sku"] for item in all_match["items"]] == ["rec-1"]

        any_match = feishu_tables.get_records(
            company_id,
            int(source["id"]),
            filters=[
                {"column": "目的国", "operator": "equals", "value": "英国"},
                {"column": "供应商", "operator": "contains", "value": "中山"},
            ],
            filter_match="any",
        )
        assert [item["sku"] for item in any_match["items"]] == ["rec-1", "rec-2"]
    finally:
        _cleanup_company(company_id)


def test_feishu_sku_list_column_splits_values_and_matches_exact_sku(monkeypatch):
    company_id = 987709
    _cleanup_company(company_id)
    try:
        source = feishu_tables.create_table(
            company_id,
            "发货批次",
            "https://example.feishu.cn/wiki/batch-token?table=tblBatch&view=vewBatch",
        )

        def fake_fetch(_url, **_kwargs):
            return (
                [
                    {
                        "record_id": "rec-batch-1",
                        "fields": {
                            "实际柜号（货代提供）": "CSNU5722069",
                            "货件子SKU清单": "K85-250530-01-GY, K85-250728-01",
                        },
                    },
                    {
                        "record_id": "rec-batch-2",
                        "fields": {
                            "实际柜号（货代提供）": "CMAU5674303",
                            "货件子SKU清单": "K85-250728-01",
                        },
                    },
                ],
                "发货批次",
            )

        monkeypatch.setattr(feishu_inventory, "fetch_raw_records", fake_fetch)
        feishu_tables.sync_source(int(source["id"]), company_id=company_id)

        column_values = feishu_tables.list_column_values(company_id, int(source["id"]), "货件子SKU清单")
        assert column_values["values"] == ["K85-250530-01-GY", "K85-250728-01"]

        result = feishu_tables.get_records(
            company_id,
            int(source["id"]),
            filters=[{"column": "货件子SKU清单", "operator": "equals", "value": "K85-250728-01"}],
        )
        assert [item["sku"] for item in result["items"]] == ["rec-batch-2", "rec-batch-1"]
    finally:
        _cleanup_company(company_id)


def test_feishu_tables_admin_api_and_user_records(monkeypatch):
    company = create_company("feishu-api-test", "飞书多表接口测试")
    company_id = int(company["id"])
    username = "feishu_tables_api_admin"
    password = "FeishuTables123"
    create_user(
        username,
        hash_password(password),
        role="admin",
        status="approved",
        company_id=company_id,
    )
    _cleanup_company(company_id)
    try:
        with TestClient(app) as client:
            login = client.post("/api/auth/login", json={"username": username, "password": password})
            assert login.status_code == 200, login.text

            created = client.post(
                "/api/admin/feishu-tables",
                json={
                    "name": "供应商管理",
                    "wiki_url": "https://example.feishu.cn/wiki/api-token?table=tblApi&view=vewApi",
                    "enabled": True,
                },
            )
            assert created.status_code == 200, created.text
            source = created.json()["table"]

            monkeypatch.setattr(
                feishu_inventory,
                "fetch_raw_records",
                lambda _url, **_kwargs: (
                    [{"record_id": "rec-api", "fields": {"供应商": "中山家力宝"}}],
                    "供应商管理",
                ),
            )
            synced = client.post(f"/api/admin/feishu-tables/{source['id']}/sync")
            assert synced.status_code == 200, synced.text
            assert synced.json()["table"]["record_count"] == 1

            columns = client.put(
                f"/api/admin/feishu-tables/{source['id']}/columns",
                json={"columns": ["供应商"]},
            )
            assert columns.status_code == 200, columns.text
            assert columns.json()["columns"] == ["供应商"]
            widths = client.put(
                f"/api/admin/feishu-tables/{source['id']}/column-widths",
                json={"widths": {"供应商": 220}},
            )
            assert widths.status_code == 200, widths.text
            assert widths.json()["widths"] == {"供应商": 220}
            settings = client.get(f"/api/admin/feishu-tables/{source['id']}/column-settings")
            assert settings.status_code == 200, settings.text
            assert settings.json() == {"columns": ["供应商"], "widths": {"供应商": 220}}

            listed = client.get("/api/feishu-tables")
            assert listed.status_code == 200, listed.text
            assert [table["name"] for table in listed.json()["tables"]] == ["供应商管理"]

            records = client.get(
                f"/api/feishu-tables/{source['id']}/records",
                params={"query": "中山", "page": 1, "page_size": 10},
            )
            assert records.status_code == 200, records.text
            assert records.json()["total"] == 1
            assert records.json()["items"][0]["fields"]["供应商"] == "中山家力宝"

            filtered = client.get(
                f"/api/feishu-tables/{source['id']}/records",
                params={
                    "filters": '[{"column":"供应商","operator":"contains","value":"中山"}]',
                    "filter_match": "all",
                },
            )
            assert filtered.status_code == 200, filtered.text
            assert filtered.json()["total"] == 1

            values = client.get(
                f"/api/feishu-tables/{source['id']}/column-values",
                params={"column": "供应商"},
            )
            assert values.status_code == 200, values.text
            assert values.json() == {"column": "供应商", "values": ["中山家力宝"]}

            invalid_filter = client.get(
                f"/api/feishu-tables/{source['id']}/records",
                params={"filters": "{bad"},
            )
            assert invalid_filter.status_code == 400

            deleted = client.delete(f"/api/admin/feishu-tables/{source['id']}")
            assert deleted.status_code == 200, deleted.text
            assert feishu_tables.list_tables(company_id, include_disabled=True) == []
    finally:
        _cleanup_company(company_id)


def test_feishu_custom_table_can_disable_view_sync(monkeypatch):
    company_id = 987706
    _cleanup_company(company_id)
    try:
        source = feishu_tables.create_table(
            company_id,
            "整表同步",
            "https://example.feishu.cn/wiki/full-token?table=tblFull&view=vewFull",
            use_view=False,
        )
        captured: dict = {}

        def fake_fetch(_url, **kwargs):
            captured.update(kwargs)
            return ([], "整表同步")

        monkeypatch.setattr(feishu_inventory, "fetch_raw_records", fake_fetch)
        feishu_tables.sync_source(int(source["id"]), company_id=company_id)
        assert source["use_view"] is False
        assert captured["use_view"] is False

        updated = feishu_tables.update_table(
            company_id,
            int(source["id"]),
            name=source["name"],
            wiki_url=source["wiki_url"],
            use_view=True,
        )
        assert updated["use_view"] is True
        feishu_tables.sync_source(int(source["id"]), company_id=company_id)
        assert captured["use_view"] is True
    finally:
        _cleanup_company(company_id)


def test_feishu_custom_table_records_cache_and_invalidation(monkeypatch):
    company_id = 987707
    _cleanup_company(company_id)
    try:
        source = feishu_tables.create_table(
            company_id,
            "缓存测试",
            "https://example.feishu.cn/wiki/cache-token?table=tblCache&view=vewCache",
        )
        dataset = [
            {
                "record_id": "rec1",
                "fields": {"SKU": "K1", "名称": "第一款"},
            }
        ]

        def fake_fetch(_url, **kwargs):
            return (dataset, "缓存测试")

        monkeypatch.setattr(feishu_inventory, "fetch_raw_records", fake_fetch)
        feishu_tables.sync_source(int(source["id"]), company_id=company_id)
        first = feishu_tables.get_records(company_id, int(source["id"]))
        assert first["total"] == 1

        real_load = feishu_tables.load_feishu_table_records

        def fail_load(*_args, **_kwargs):
            raise AssertionError("records should be served from cache")

        monkeypatch.setattr(feishu_tables, "load_feishu_table_records", fail_load)
        second = feishu_tables.get_records(company_id, int(source["id"]))
        assert second["total"] == 1

        monkeypatch.setattr(feishu_tables, "load_feishu_table_records", real_load)
        dataset = [
            {
                "record_id": "rec2",
                "fields": {"SKU": "K2", "名称": "第二款"},
            }
        ]
        feishu_tables.sync_source(int(source["id"]), company_id=company_id)
        third = feishu_tables.get_records(company_id, int(source["id"]))
        assert third["total"] == 1
        assert third["items"][0]["fields"]["SKU"] == "K2"
    finally:
        _cleanup_company(company_id)


def test_feishu_start_sync_runs_in_background(monkeypatch):
    company_id = 987704
    _cleanup_company(company_id)
    source = feishu_tables.create_table(
        company_id,
        "后台同步",
        "https://example.feishu.cn/wiki/background-token?table=tblBackground&view=vewBackground",
    )
    started = threading.Event()
    release = threading.Event()

    def fake_sync(_source_id, *, company_id=None, force=True, progress=None):
        started.set()
        if progress:
            progress(2, 1000)
        release.wait(2)
        return {"record_count": 0}

    monkeypatch.setattr(feishu_tables, "sync_source", fake_sync)
    try:
        result = feishu_tables.start_sync(int(source["id"]), company_id=company_id)
        assert result["started"] is True
        assert started.wait(1)
        assert feishu_tables.is_syncing(int(source["id"])) is True
        running = next(
            table
            for table in feishu_tables.list_tables(company_id, include_disabled=True)
            if int(table["id"]) == int(source["id"])
        )
        assert running["syncing"] is True
        assert running["sync_pages"] == 2
        assert running["sync_records"] == 1000
        release.set()
        deadline = time.time() + 2
        while feishu_tables.is_syncing(int(source["id"])) and time.time() < deadline:
            time.sleep(0.01)
        assert feishu_tables.is_syncing(int(source["id"])) is False
    finally:
        release.set()
        _cleanup_company(company_id)


def test_feishu_table_column_settings_are_isolated_per_source():
    company_id = 987705
    _cleanup_company(company_id)
    try:
        first = feishu_tables.create_table(
            company_id,
            "表A",
            "https://example.feishu.cn/wiki/table-a?table=tblA&view=vewA",
        )
        second = feishu_tables.create_table(
            company_id,
            "表B",
            "https://example.feishu.cn/wiki/table-b?table=tblB&view=vewB",
        )

        assert feishu_tables.save_column_order(
            company_id, int(first["id"]), ["产品名", "SKU"]
        ) == ["产品名", "SKU"]
        assert feishu_tables.save_column_widths(
            company_id, int(first["id"]), {"产品名": 240}
        ) == {"产品名": 240}

        assert feishu_tables.get_column_settings(company_id, int(first["id"])) == {
            "columns": ["产品名", "SKU"],
            "widths": {"产品名": 240},
        }
        assert feishu_tables.get_column_settings(company_id, int(second["id"])) == {
            "columns": [],
            "widths": {},
        }
    finally:
        _cleanup_company(company_id)


def test_user_records_use_saved_column_order_and_widths(monkeypatch):
    company_id = 987706
    _cleanup_company(company_id)
    try:
        source = feishu_tables.create_table(
            company_id,
            "展示配置表",
            "https://example.feishu.cn/wiki/display-settings?table=tblDisplay&view=vewDisplay",
        )
        monkeypatch.setattr(
            feishu_inventory,
            "fetch_raw_records",
            lambda _url, **_kwargs: (
                [
                    {
                        "record_id": "rec-display",
                        "fields": {"供应商": "中山家力宝", "发货地": "广东中山"},
                    }
                ],
                "展示配置表",
            ),
        )
        feishu_tables.sync_source(int(source["id"]), company_id=company_id)
        feishu_tables.save_column_order(company_id, int(source["id"]), ["发货地", "供应商"])
        feishu_tables.save_column_widths(company_id, int(source["id"]), {"发货地": 180})

        result = feishu_tables.get_records(company_id, int(source["id"]))
        assert result["columns"] == ["发货地", "供应商"]
        assert result["column_widths"] == {"发货地": 180}
    finally:
        _cleanup_company(company_id)
