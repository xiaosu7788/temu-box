"""库存数据按公司隔离

Revision ID: 20261203_01
Revises: 20261202_01
Create Date: 2026-12-03

- inventory_versions 增加 company_id（每家公司一份库存表，版本「当前」状态独立）
- inventory_items 主键改为 (company_id, sku, category)：不同公司的同名 SKU 互不覆盖
- inventory_exclusions 主键改为 (company_id, sku)

既有数据全部归默认公司（code=default）。SQLite 无法原地改主键，走整表重建；
PostgreSQL 直接换主键约束。
"""

import sqlalchemy as sa
from alembic import op

revision = "20261203_01"
down_revision = "20261202_01"
branch_labels = None
depends_on = None

DEFAULT_COMPANY_CODE = "default"


def _primary_key_name(connection, table: str):
    """查询表真实的主键约束名。

    不能写死 `xxx_pkey`：现场库的约束名可能是 `xxx_pkey1` 之类的历史遗留
    （重命名表/手工建表都会留下这种名字）。写死会直接报
    `constraint "xxx_pkey" of relation "xxx" does not exist`。
    """
    row = connection.execute(
        sa.text(
            "SELECT conname FROM pg_constraint "
            "WHERE conrelid = CAST(:t AS regclass) AND contype = 'p'"
        ),
        {"t": table},
    ).fetchone()
    return row[0] if row else None


def _swap_primary_key(connection, table: str, columns: list[str]) -> None:
    """把主键换成 columns（PostgreSQL）。约束名沿用现场已有的名字。"""
    current = _primary_key_name(connection, table)
    if current:
        op.drop_constraint(current, table, type_="primary")
    op.create_primary_key(current or f"{table}_pkey", table, columns)


def _default_company_id(connection) -> int:
    row = connection.execute(
        sa.text("SELECT id FROM companies WHERE code = :code"), {"code": DEFAULT_COMPANY_CODE}
    ).fetchone()
    if row is None:
        connection.execute(
            sa.text(
                "INSERT INTO companies (code, name, status, note) "
                "VALUES (:code, '默认公司', 'active', '升级时自动创建')"
            ),
            {"code": DEFAULT_COMPANY_CODE},
        )
        row = connection.execute(
            sa.text("SELECT id FROM companies WHERE code = :code"), {"code": DEFAULT_COMPANY_CODE}
        ).fetchone()
    return int(row[0])


def _column_names(connection, table: str) -> set:
    return {c["name"] for c in sa.inspect(connection).get_columns(table)}


def upgrade() -> None:
    connection = op.get_bind()
    cid = _default_company_id(connection)
    dialect = connection.dialect.name

    # ---------- inventory_versions：加列即可 ----------
    if "company_id" not in _column_names(connection, "inventory_versions"):
        op.add_column(
            "inventory_versions",
            sa.Column("company_id", sa.Integer(), nullable=False, server_default=str(cid)),
        )
        op.create_index("ix_inventory_versions_company_id", "inventory_versions", ["company_id"], unique=False)
        connection.execute(sa.text("UPDATE inventory_versions SET company_id = :cid"), {"cid": cid})

    # ---------- inventory_items：主键含 company_id ----------
    if "company_id" not in _column_names(connection, "inventory_items"):
        if dialect == "sqlite":
            connection.execute(sa.text("ALTER TABLE inventory_items RENAME TO inventory_items_legacy"))
            connection.execute(sa.text(
                "CREATE TABLE inventory_items ("
                "company_id INTEGER NOT NULL DEFAULT " + str(cid) + ", "
                "sku VARCHAR(255) NOT NULL, "
                "category VARCHAR(16) NOT NULL DEFAULT 'A', "
                "price FLOAT, set_type VARCHAR(64), source_sheet VARCHAR(255), "
                "source_row INTEGER, source_column INTEGER, inventory_version_id INTEGER, "
                "manual_combo BOOLEAN NOT NULL DEFAULT 0, updated_at DATETIME, "
                "PRIMARY KEY (company_id, sku, category))"
            ))
            connection.execute(sa.text(
                "INSERT INTO inventory_items (company_id, sku, category, price, set_type, source_sheet, "
                "source_row, source_column, inventory_version_id, manual_combo, updated_at) "
                "SELECT " + str(cid) + ", sku, COALESCE(category, 'A'), price, set_type, source_sheet, "
                "source_row, source_column, inventory_version_id, COALESCE(manual_combo, 0), updated_at "
                "FROM inventory_items_legacy"
            ))
            connection.execute(sa.text("DROP TABLE inventory_items_legacy"))
            connection.execute(sa.text("CREATE INDEX ix_inventory_items_company_id ON inventory_items (company_id)"))
            connection.execute(sa.text("CREATE INDEX ix_inventory_items_category ON inventory_items (category)"))
        else:
            op.add_column(
                "inventory_items",
                sa.Column("company_id", sa.Integer(), nullable=False, server_default=str(cid)),
            )
            _swap_primary_key(connection, "inventory_items", ["company_id", "sku", "category"])
            op.create_index("ix_inventory_items_company_id", "inventory_items", ["company_id"], unique=False)
            connection.execute(sa.text("UPDATE inventory_items SET company_id = :cid"), {"cid": cid})

    # ---------- inventory_exclusions：主键含 company_id ----------
    if "company_id" not in _column_names(connection, "inventory_exclusions"):
        if dialect == "sqlite":
            connection.execute(sa.text("ALTER TABLE inventory_exclusions RENAME TO inventory_exclusions_legacy"))
            connection.execute(sa.text(
                "CREATE TABLE inventory_exclusions ("
                "company_id INTEGER NOT NULL DEFAULT " + str(cid) + ", "
                "sku VARCHAR(255) NOT NULL, created_at DATETIME, "
                "PRIMARY KEY (company_id, sku))"
            ))
            connection.execute(sa.text(
                "INSERT INTO inventory_exclusions (company_id, sku, created_at) "
                "SELECT " + str(cid) + ", sku, created_at FROM inventory_exclusions_legacy"
            ))
            connection.execute(sa.text("DROP TABLE inventory_exclusions_legacy"))
            connection.execute(sa.text("CREATE INDEX ix_inventory_exclusions_company_id ON inventory_exclusions (company_id)"))
        else:
            op.add_column(
                "inventory_exclusions",
                sa.Column("company_id", sa.Integer(), nullable=False, server_default=str(cid)),
            )
            _swap_primary_key(connection, "inventory_exclusions", ["company_id", "sku"])
            op.create_index("ix_inventory_exclusions_company_id", "inventory_exclusions", ["company_id"], unique=False)
            connection.execute(sa.text("UPDATE inventory_exclusions SET company_id = :cid"), {"cid": cid})


def downgrade() -> None:
    connection = op.get_bind()
    cid = _default_company_id(connection)
    dialect = connection.dialect.name

    if "company_id" in _column_names(connection, "inventory_exclusions"):
        if dialect == "sqlite":
            connection.execute(sa.text("ALTER TABLE inventory_exclusions RENAME TO inventory_exclusions_legacy"))
            connection.execute(sa.text(
                "CREATE TABLE inventory_exclusions (sku VARCHAR(255) NOT NULL, created_at DATETIME, "
                "PRIMARY KEY (sku))"
            ))
            connection.execute(sa.text(
                "INSERT OR IGNORE INTO inventory_exclusions (sku, created_at) "
                "SELECT sku, created_at FROM inventory_exclusions_legacy WHERE company_id = " + str(cid)
            ))
            connection.execute(sa.text("DROP TABLE inventory_exclusions_legacy"))
        else:
            pk = _primary_key_name(connection, "inventory_exclusions")
            if pk:
                op.drop_constraint(pk, "inventory_exclusions", type_="primary")
            op.drop_index("ix_inventory_exclusions_company_id", table_name="inventory_exclusions")
            op.drop_column("inventory_exclusions", "company_id")
            op.create_primary_key(pk or "inventory_exclusions_pkey", "inventory_exclusions", ["sku"])

    if "company_id" in _column_names(connection, "inventory_items"):
        if dialect == "sqlite":
            connection.execute(sa.text("ALTER TABLE inventory_items RENAME TO inventory_items_legacy"))
            connection.execute(sa.text(
                "CREATE TABLE inventory_items ("
                "sku VARCHAR(255) NOT NULL, category VARCHAR(16) NOT NULL DEFAULT 'A', "
                "price FLOAT, set_type VARCHAR(64), source_sheet VARCHAR(255), "
                "source_row INTEGER, source_column INTEGER, inventory_version_id INTEGER, "
                "manual_combo BOOLEAN NOT NULL DEFAULT 0, updated_at DATETIME, "
                "PRIMARY KEY (sku, category))"
            ))
            connection.execute(sa.text(
                "INSERT INTO inventory_items (sku, category, price, set_type, source_sheet, "
                "source_row, source_column, inventory_version_id, manual_combo, updated_at) "
                "SELECT sku, category, price, set_type, source_sheet, source_row, source_column, "
                "inventory_version_id, manual_combo, updated_at FROM inventory_items_legacy "
                "WHERE company_id = " + str(cid)
            ))
            connection.execute(sa.text("DROP TABLE inventory_items_legacy"))
        else:
            pk = _primary_key_name(connection, "inventory_items")
            if pk:
                op.drop_constraint(pk, "inventory_items", type_="primary")
            op.drop_index("ix_inventory_items_company_id", table_name="inventory_items")
            op.drop_column("inventory_items", "company_id")
            op.create_primary_key(pk or "inventory_items_pkey", "inventory_items", ["sku", "category"])

    if "company_id" in _column_names(connection, "inventory_versions"):
        op.drop_index("ix_inventory_versions_company_id", table_name="inventory_versions")
        op.drop_column("inventory_versions", "company_id")
