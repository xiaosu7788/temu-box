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
            "use_view": False,
            "page_size": 20,
            "page_timeout": 45,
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

            deleted = client.delete(f"/api/admin/feishu-tables/{source['id']}")
            assert deleted.status_code == 200, deleted.text
            assert feishu_tables.list_tables(company_id, include_disabled=True) == []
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

    def fake_sync(_source_id, *, company_id=None, force=True):
        started.set()
        release.wait(2)
        return {"record_count": 0}

    monkeypatch.setattr(feishu_tables, "sync_source", fake_sync)
    try:
        result = feishu_tables.start_sync(int(source["id"]), company_id=company_id)
        assert result["started"] is True
        assert started.wait(1)
        assert feishu_tables.is_syncing(int(source["id"])) is True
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
