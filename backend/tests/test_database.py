from openpyxl import Workbook
from sqlalchemy import create_engine, text

from app.database import (
    create_company,
    create_inventory_item,
    delete_half_entry,
    delete_inventory_item,
    get_inventory_catalog,
    load_half_entries,
    merge_half_entries,
    save_inventory_catalog,
    upsert_half_entry,
)
from app.services.inventory import inventory_signature


def test_inventory_item_deletion_is_persisted():
    from app.database import Company, SessionLocal
    company = create_company("db-inventory", "库存测试公司")
    with SessionLocal.begin() as session:
        session.get(Company, company["id"]).inventory_profile = "A"
    signature = {"path": "test-inventory.xlsx", "size": 1, "mtime_ns": 1, "parser_version": 3}
    item = {"sku": "MB131-DELETE-01", "price": 17.1, "set_type": "单品"}
    save_inventory_catalog(signature, {item["sku"]: item}, company_id=company["id"])

    assert delete_inventory_item(item["sku"], company_id=company["id"]) is True
    assert item["sku"] not in get_inventory_catalog(company_id=company["id"])
    save_inventory_catalog(signature, {item["sku"]: item}, company_id=company["id"])
    assert item["sku"] in get_inventory_catalog(company_id=company["id"])


def test_database_catalog_round_trip(tmp_path):
    from app.database import Company, SessionLocal
    company = create_company("db-roundtrip", "库存往返公司")
    with SessionLocal.begin() as session:
        session.get(Company, company["id"]).inventory_profile = "A"
    catalog = {"MB131-DB": {"sku": "MB131-DB", "price": 17.1, "set_type": "单品", "source_sheet": "库存0", "source_row": 2, "source_column": 9}}
    source = tmp_path / "inventory.xlsx"
    workbook = Workbook()
    workbook.save(source)
    save_inventory_catalog(inventory_signature(source), catalog, company_id=company["id"])
    assert get_inventory_catalog(company_id=company["id"])["MB131-DB"]["price"] == 17.1


def test_half_headcost_database_round_trip():
    from app.database import ensure_default_company

    company_id = ensure_default_company()
    added, total = merge_half_entries(company_id, {"MB131-HALF": "6件套"})
    assert added == 1
    assert total >= 1
    assert load_half_entries(company_id)["MB131-HALF"] == "6件套"
    assert delete_half_entry(company_id, "MB131-HALF") is True


def _make_category_schema_database(path, *, conflicting: bool = False):
    legacy = create_engine(f"sqlite:///{path.as_posix()}")
    with legacy.begin() as conn:
        conn.execute(text("CREATE TABLE companies (id INTEGER PRIMARY KEY, code TEXT, name TEXT, inventory_profile TEXT, business_profile TEXT, business_set_types TEXT)"))
        conn.execute(text("INSERT INTO companies VALUES (1,'default','默认','A','set_based','[4,5,6,8,10,12]')"))
        conn.execute(text("CREATE TABLE categories (id INTEGER PRIMARY KEY, company_id INTEGER, code TEXT, name TEXT, template_type TEXT, set_types TEXT, inventory_category TEXT, is_default BOOLEAN, sort_order INTEGER)"))
        conn.execute(text("INSERT INTO categories VALUES (1,1,'A','默认档案','set_based','[4,5,6,8,10,12]','A',1,0),(2,1,'B','非默认档案','no_set','[]','B',0,1)"))
        conn.execute(text("CREATE TABLE region_configs (id INTEGER PRIMARY KEY, company_id INTEGER, region_id INTEGER, category_id INTEGER, module TEXT, strategy TEXT, config_json TEXT, version INTEGER, updated_by INTEGER, updated_at DATETIME)"))
        conn.execute(text("INSERT INTO region_configs VALUES (1,1,1,1,'order','standard_order_v1','{}',3,NULL,'2026-01-01 00:00:00')"))
        conn.execute(text("CREATE TABLE half_headcost_skus (category_id INTEGER, company_id INTEGER, sku TEXT, set_type TEXT, updated_at DATETIME, inventory_category TEXT)"))
        conflict_value = "'4件套'" if conflicting else "'单品'"
        conn.execute(text(
            "INSERT INTO half_headcost_skus VALUES (1,1,'DUP-SKU','单品','2026-01-01 00:00:00','A'), "
            f"(1,1,'DUP-SKU',{conflict_value},'2026-01-01 00:00:00','B'), "
            "(2,1,'DUP-SKU','非默认值','2026-01-01 00:00:00','A')"
        ))
        conn.execute(text("CREATE TABLE activity_jobs (id TEXT PRIMARY KEY, filename TEXT, config_snapshot TEXT, category_code TEXT, category_name TEXT)"))
        conn.execute(text("INSERT INTO activity_jobs VALUES ('legacy-job','legacy.xlsx','{}','A','默认档案')"))
        conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, categories TEXT)"))
        conn.execute(text("INSERT INTO users VALUES (1,'[\"A\"]')"))
    legacy.dispose()


def test_ensure_category_schema_migrates_legacy_category_data_to_company_profile(tmp_path, monkeypatch):
    """SQLite 旧库按默认业务档案折叠到 company+region / company+SKU。"""
    import app.database as db

    legacy_db = tmp_path / "legacy.db"
    _make_category_schema_database(legacy_db)

    monkeypatch.setattr(db, "engine", create_engine(f"sqlite:///{legacy_db.as_posix()}"))
    db._ensure_category_schema()
    db._ensure_category_schema()

    with db.engine.begin() as conn:
        profile = conn.execute(text("SELECT business_profile,inventory_profile FROM companies WHERE id=1")).first()
        assert profile == ("set_based", "A")
        config = conn.execute(text("SELECT company_id,region_id,module,version FROM region_configs")).first()
        assert config == (1, 1, "order", 3)
        headcost = conn.execute(text("SELECT company_id,sku,set_type FROM half_headcost_skus")).all()
        assert headcost == [(1, "DUP-SKU", "单品")]
        assert conn.execute(text("SELECT sku FROM legacy_half_headcost_skus_20261210 WHERE category_id=2")).all() == [("DUP-SKU",)]
        assert not db.sa_inspect(conn).has_table("categories")
        assert db.sa_inspect(conn).has_table("legacy_business_categories_20261210")
    db.engine.dispose()


def test_ensure_category_schema_aborts_before_collapsing_conflicting_headcost(tmp_path, monkeypatch):
    import app.database as db
    import pytest

    legacy_db = tmp_path / "legacy-conflict.db"
    _make_category_schema_database(legacy_db, conflicting=True)
    monkeypatch.setattr(db, "engine", create_engine(f"sqlite:///{legacy_db.as_posix()}"))

    with pytest.raises(RuntimeError, match="DUP-SKU"):
        db._ensure_category_schema()

    with db.engine.connect() as connection:
        assert db.sa_inspect(connection).has_table("categories")
        assert db.sa_inspect(connection).has_table("half_headcost_skus")
        assert connection.execute(text("SELECT COUNT(*) FROM half_headcost_skus")).scalar_one() == 3
    db.engine.dispose()
