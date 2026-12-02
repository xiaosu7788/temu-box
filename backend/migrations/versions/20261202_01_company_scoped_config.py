"""业务配置按公司隔离（品类 / 区域 / 区域配置 / 应用设置）

Revision ID: 20261202_01
Revises: 20261201_01
Create Date: 2026-12-02

把「业务配置」挂到公司下：

- categories：加 company_id，`code` 的唯一性从全局改为 (company_id, code)
- regions：加 company_id，同样改为公司内唯一（区域由各公司自己定义一套）
- region_configs：加 company_id，唯一键改为 (company_id, region_id, category_id, module)
- app_settings：主键从 (key) 改为 (company_id, key)；系统级设置固定挂在 company_id=0

既有数据全部回填到默认公司（code=default），因此升级后行为与升级前一致：
只有一家公司时，「只看本公司数据」恒成立。
"""

import sqlalchemy as sa
from alembic import op

revision = "20261202_01"
down_revision = "20261201_01"
branch_labels = None
depends_on = None

DEFAULT_COMPANY_CODE = "default"
SYSTEM_COMPANY_ID = 0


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


def _drop_single_column_unique(connection, table: str, column: str) -> None:
    """删掉「某一列上的唯一约束/唯一索引」（仅 PostgreSQL 等支持 ALTER 的库）。

    SQLite 无法原地删除约束（隐式唯一索引只能整表重建），因此 SQLite 分支保留旧的
    全局唯一：本地/测试库只有一家公司，行为不受影响；生产（PostgreSQL）才会真正
    放宽为「公司内唯一」。
    """
    if connection.dialect.name == "sqlite":
        return
    inspector = sa.inspect(connection)
    for constraint in inspector.get_unique_constraints(table):
        if list(constraint.get("column_names") or []) == [column]:
            op.drop_constraint(constraint["name"], table, type_="unique")
    for index in inspector.get_indexes(table):
        if index.get("unique") and list(index.get("column_names") or []) == [column]:
            op.drop_index(index["name"], table_name=table)


def _supports_constraint_alter(connection) -> bool:
    return connection.dialect.name != "sqlite"


def upgrade() -> None:
    connection = op.get_bind()
    cid = _default_company_id(connection)

    # ---------- categories ----------
    _drop_single_column_unique(connection, "categories", "code")
    op.add_column(
        "categories",
        sa.Column("company_id", sa.Integer(), nullable=False, server_default=str(cid)),
    )
    op.create_index("ix_categories_company_id", "categories", ["company_id"], unique=False)
    if _supports_constraint_alter(connection):
        op.create_unique_constraint("uq_categories_company_code", "categories", ["company_id", "code"])
    connection.execute(sa.text("UPDATE categories SET company_id = :cid"), {"cid": cid})

    # ---------- regions ----------
    _drop_single_column_unique(connection, "regions", "code")
    op.add_column(
        "regions",
        sa.Column("company_id", sa.Integer(), nullable=False, server_default=str(cid)),
    )
    op.create_index("ix_regions_company_id", "regions", ["company_id"], unique=False)
    if _supports_constraint_alter(connection):
        op.create_unique_constraint("uq_regions_company_code", "regions", ["company_id", "code"])
    connection.execute(sa.text("UPDATE regions SET company_id = :cid"), {"cid": cid})

    # ---------- region_configs ----------
    if _supports_constraint_alter(connection):
        inspector = sa.inspect(connection)
        for constraint in inspector.get_unique_constraints("region_configs"):
            op.drop_constraint(constraint["name"], "region_configs", type_="unique")
    op.add_column(
        "region_configs",
        sa.Column("company_id", sa.Integer(), nullable=False, server_default=str(cid)),
    )
    op.create_index("ix_region_configs_company_id", "region_configs", ["company_id"], unique=False)
    if _supports_constraint_alter(connection):
        op.create_unique_constraint(
            "uq_region_config_company_scope",
            "region_configs",
            ["company_id", "region_id", "category_id", "module"],
        )
    connection.execute(sa.text("UPDATE region_configs SET company_id = :cid"), {"cid": cid})

    # ---------- app_settings：主键改为 (company_id, key) ----------
    # 主键无法原地修改，走「建新表 → 搬数据 → 换名」。system 键是全局运维配置，
    # 归到 company_id=0，不随公司切换。
    op.create_table(
        "app_settings_new",
        sa.Column("company_id", sa.Integer(), nullable=False, server_default=str(cid)),
        sa.Column("key", sa.String(length=120), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("company_id", "key", name="pk_app_settings_company_key"),
    )
    connection.execute(
        sa.text(
            "INSERT INTO app_settings_new (company_id, key, value, updated_at) "
            "SELECT CASE WHEN key = 'system' THEN :sys ELSE :cid END, key, value, updated_at "
            "FROM app_settings"
        ),
        {"sys": SYSTEM_COMPANY_ID, "cid": cid},
    )
    op.drop_table("app_settings")
    op.rename_table("app_settings_new", "app_settings")


def downgrade() -> None:
    connection = op.get_bind()
    cid = _default_company_id(connection)

    # app_settings 回到单主键
    op.create_table(
        "app_settings_old",
        sa.Column("key", sa.String(length=120), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("key", name="pk_app_settings_key"),
    )
    connection.execute(
        sa.text(
            "INSERT INTO app_settings_old (key, value, updated_at) "
            "SELECT key, value, updated_at FROM app_settings WHERE company_id IN (:cid, :sys)"
        ),
        {"cid": cid, "sys": SYSTEM_COMPANY_ID},
    )
    op.drop_table("app_settings")
    op.rename_table("app_settings_old", "app_settings")

    if _supports_constraint_alter(connection):
        op.drop_constraint("uq_region_config_company_scope", "region_configs", type_="unique")
    op.drop_index("ix_region_configs_company_id", table_name="region_configs")
    op.drop_column("region_configs", "company_id")

    if _supports_constraint_alter(connection):
        op.drop_constraint("uq_regions_company_code", "regions", type_="unique")
    op.drop_index("ix_regions_company_id", table_name="regions")
    op.drop_column("regions", "company_id")
    if _supports_constraint_alter(connection):
        op.create_index("ix_regions_code", "regions", ["code"], unique=True)

    if _supports_constraint_alter(connection):
        op.drop_constraint("uq_categories_company_code", "categories", type_="unique")
    op.drop_index("ix_categories_company_id", table_name="categories")
    op.drop_column("categories", "company_id")
    if _supports_constraint_alter(connection):
        op.create_index("ix_categories_code", "categories", ["code"], unique=True)
