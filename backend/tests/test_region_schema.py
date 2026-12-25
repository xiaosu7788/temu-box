import pytest
import sqlalchemy as sa

from app.database import _ensure_region_company_scope_schema


def test_sqlite_region_code_becomes_unique_per_company(tmp_path):
    engine = sa.create_engine("sqlite:///" + (tmp_path / "legacy.db").as_posix())
    with engine.begin() as connection:
        connection.execute(sa.text(
            "CREATE TABLE regions ("
            "id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL, "
            "code VARCHAR(16) NOT NULL, name VARCHAR(80) NOT NULL, "
            "currency VARCHAR(8) NOT NULL, enabled BOOLEAN NOT NULL, "
            "is_default BOOLEAN NOT NULL, sort_order INTEGER NOT NULL, "
            "created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL, "
            "enabled_modules_json TEXT NOT NULL)"
        ))
        connection.execute(sa.text("CREATE UNIQUE INDEX ix_regions_code ON regions (code)"))
        connection.execute(sa.text(
            "INSERT INTO regions (id, company_id, code, name, currency, enabled, is_default, "
            "sort_order, created_at, updated_at, enabled_modules_json) "
            "VALUES (1, 1, 'EU', '欧区', 'CNY', 1, 1, 10, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, '[]')"
        ))

    _ensure_region_company_scope_schema(engine)
    inspector = sa.inspect(engine)
    indexes = {item["name"]: item for item in inspector.get_indexes("regions")}
    assert not indexes["ix_regions_code"]["unique"]
    assert any(
        set(item.get("column_names") or []) == {"company_id", "code"}
        for item in [*inspector.get_indexes("regions"), *inspector.get_unique_constraints("regions")]
    )

    with engine.begin() as connection:
        connection.execute(sa.text(
            "INSERT INTO regions (id, company_id, code, name, currency, enabled, is_default, "
            "sort_order, created_at, updated_at, enabled_modules_json) "
            "VALUES (2, 2, 'EU', '欧区', 'CNY', 1, 1, 100, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, '[]')"
        ))
    with pytest.raises(sa.exc.IntegrityError):
        with engine.begin() as connection:
            connection.execute(sa.text(
                "INSERT INTO regions (id, company_id, code, name, currency, enabled, is_default, "
                "sort_order, created_at, updated_at, enabled_modules_json) "
                "VALUES (3, 2, 'EU', '重复欧区', 'CNY', 1, 0, 100, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, '[]')"
            ))
    engine.dispose()
