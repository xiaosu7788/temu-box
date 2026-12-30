from datetime import datetime, timedelta, timezone

from app.database import (
    delete_feishu_inventory_snapshot,
    get_feishu_inventory_snapshot,
    load_feishu_inventory,
    save_feishu_inventory_snapshot,
)
from app.services import feishu_inventory, feishu_sync, system


def test_feishu_snapshot_roundtrip_preserves_fields_and_columns():
    company_id = 987655
    delete_feishu_inventory_snapshot(company_id)
    catalog = {
        "SKU-001": {
            "sku": "SKU-001",
            "price": 12.5,
            "fields": {
                "子SKU编码": "SKU-001",
                "发货地": "德国",
                "成本核算-德国-海外仓履约（自动）": "12.5",
            },
        }
    }
    try:
        saved = save_feishu_inventory_snapshot(
            company_id,
            catalog,
            ["子SKU编码", "成本核算-德国-海外仓履约（自动）", "发货地"],
            source_name="SKU基础信息表",
            record_count=1,
        )
        snapshot, loaded = load_feishu_inventory(company_id)

        assert saved["sku_count"] == 1
        assert snapshot is not None
        assert snapshot["columns"] == [
            "子SKU编码",
            "成本核算-德国-海外仓履约（自动）",
            "发货地",
        ]
        assert loaded == catalog
        assert get_feishu_inventory_snapshot(company_id)["record_count"] == 1
    finally:
        delete_feishu_inventory_snapshot(company_id)


def test_feishu_load_catalog_reads_database_without_requesting_feishu(monkeypatch):
    company_id = 987656
    delete_feishu_inventory_snapshot(company_id)
    catalog = {
        "SKU-DB": {
            "sku": "SKU-DB",
            "price": 8,
            "fields": {"子SKU编码": "SKU-DB", "子SKU产品名": "数据库商品"},
        }
    }
    save_feishu_inventory_snapshot(company_id, catalog, ["子SKU编码", "子SKU产品名"])
    monkeypatch.setattr(
        feishu_inventory,
        "_fetch_catalog",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("数据库已有快照时不应请求飞书")
        ),
    )
    try:
        loaded = feishu_inventory.load_catalog(company_id)
        assert loaded["SKU-DB"]["fields"]["子SKU产品名"] == "数据库商品"
    finally:
        delete_feishu_inventory_snapshot(company_id)


def test_feishu_catalog_cache_reuses_snapshot_and_reloads_after_save(monkeypatch):
    company_id = 987657
    feishu_inventory.invalidate_cache(company_id)
    calls = []
    original = feishu_inventory.load_feishu_inventory

    def counting_load(cid):
        calls.append(cid)
        return original(cid)

    monkeypatch.setattr(feishu_inventory, "load_feishu_inventory", counting_load)
    try:
        save_feishu_inventory_snapshot(
            company_id,
            {"SKU-1": {"sku": "SKU-1", "fields": {"子SKU编码": "SKU-1"}}},
            ["子SKU编码"],
        )
        first = feishu_inventory.load_catalog(company_id)
        second = feishu_inventory.load_catalog(company_id)
        assert first == second
        assert len(calls) == 1

        save_feishu_inventory_snapshot(
            company_id,
            {"SKU-2": {"sku": "SKU-2", "fields": {"子SKU编码": "SKU-2"}}},
            ["子SKU编码"],
        )
        refreshed = feishu_inventory.load_catalog(company_id)
        assert "SKU-2" in refreshed
        assert len(calls) == 2
    finally:
        feishu_inventory.invalidate_cache(company_id)


def test_feishu_daily_sync_interval_is_due_after_interval(monkeypatch):
    scheduler = feishu_sync.FeishuSyncScheduler()
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(
        feishu_sync,
        "get_feishu_inventory_snapshot",
        lambda _company_id: {"synced_at": now.isoformat()},
    )
    assert scheduler._is_due(1, 24) is False

    monkeypatch.setattr(
        feishu_sync,
        "get_feishu_inventory_snapshot",
        lambda _company_id: {"synced_at": (now - timedelta(hours=25)).isoformat()},
    )
    assert scheduler._is_due(1, 24) is True


def test_feishu_sync_schedule_settings_can_be_updated():
    original = system.get()
    try:
        updated = system.update(
            {
                "feishu_sync_enabled": False,
                "feishu_sync_interval_hours": 12,
            }
        )
        assert updated["feishu_sync_enabled"] is False
        assert updated["feishu_sync_interval_hours"] == 12
        assert system.get()["feishu_sync_interval_hours"] == 12
    finally:
        system.update(
            {
                "feishu_sync_enabled": original["feishu_sync_enabled"],
                "feishu_sync_interval_hours": original["feishu_sync_interval_hours"],
            }
        )
