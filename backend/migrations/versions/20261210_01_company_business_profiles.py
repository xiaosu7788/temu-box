"""移除业务品类，配置与头程名单按公司归属。

Revision ID: 20261210_01
Revises: 20261209_01
"""
from __future__ import annotations

import json

import sqlalchemy as sa
from alembic import op

revision = "20261210_01"
down_revision = "20261209_01"
branch_labels = None
depends_on = None


def _has_table(connection, name: str) -> bool:
    return sa.inspect(connection).has_table(name)


def _columns(connection, name: str) -> set[str]:
    return {column["name"] for column in sa.inspect(connection).get_columns(name)}


def _ensure_company_columns(connection) -> None:
    columns = _columns(connection, "companies")
    if "inventory_profile" not in columns:
        op.add_column("companies", sa.Column("inventory_profile", sa.String(32), nullable=True))
    if "business_profile" not in columns:
        op.add_column("companies", sa.Column("business_profile", sa.String(20), nullable=False, server_default=""))
    if "business_set_types" not in columns:
        op.add_column("companies", sa.Column("business_set_types", sa.Text(), nullable=False, server_default="[]"))


def _archive_company_business_profiles(connection) -> None:
    columns = _columns(connection, "companies")
    if not {"business_profile", "business_set_types"}.issubset(columns):
        return
    archive = "legacy_company_business_profiles_20261214"
    if not _has_table(connection, archive):
        connection.execute(sa.text(
            f"CREATE TABLE {archive} AS SELECT id,code,business_profile,business_set_types FROM companies"
        ))


def _check_conflicts(connection) -> None:
    for table, value_column in (("half_headcost_skus", "set_type"), ("weight_headcost_skus", "weight_g")):
        if not _has_table(connection, table) or not _has_table(connection, "categories"):
            continue
        # 头程名单按已确认的默认业务档案迁移，并保留该档案下所有 A/B 历史行；
        # 同一 SKU 值不同则在替换表前中止，避免静默覆盖。
        sql = sa.text(
            f"SELECT c.company_id, h.sku, (COUNT(DISTINCT h.{value_column}) + "
            f"MAX(CASE WHEN h.{value_column} IS NULL THEN 1 ELSE 0 END)) AS variants "
            f"FROM {table} h JOIN categories c ON c.id=h.category_id "
            "WHERE c.is_default IS TRUE AND c.company_id=(SELECT id FROM companies WHERE code='default') "
            f"GROUP BY c.company_id, h.sku HAVING (COUNT(DISTINCT h.{value_column}) + "
            f"MAX(CASE WHEN h.{value_column} IS NULL THEN 1 ELSE 0 END)) > 1 "
            "ORDER BY c.company_id, h.sku LIMIT 20"
        )
        conflicts = connection.execute(sql).all()
        if conflicts:
            detail = ", ".join(f"company={row[0]} sku={row[1]} ({row[2]} values)" for row in conflicts)
            raise RuntimeError(f"公司默认业务档案归并 {table} 检测到冲突，请先确认 SKU 值：{detail}")

    if _has_table(connection, "inventory_items"):
        columns = _columns(connection, "inventory_items")
        if "category" in columns and _has_table(connection, "companies"):
            rows = connection.execute(sa.text(
                "SELECT i.company_id, i.sku, i.price, i.set_type, i.source_sheet, i.source_row, i.source_column, i.manual_combo "
                "FROM inventory_items i JOIN companies c ON c.id=i.company_id "
                "WHERE i.category=COALESCE(NULLIF(c.inventory_profile,''),i.category) ORDER BY i.company_id, i.sku"
            )).all()
        else:
            rows = connection.execute(sa.text(
                "SELECT company_id, sku, price, set_type, source_sheet, source_row, source_column, manual_combo "
                "FROM inventory_items ORDER BY company_id, sku"
            )).all()
        grouped: dict[tuple[int, str], set[tuple]] = {}
        for row in rows:
            key = (int(row[0]), str(row[1]))
            grouped.setdefault(key, set()).add(tuple(row[2:]))
        conflicts = [key for key, variants in grouped.items() if len(variants) > 1]
        if conflicts:
            detail = ", ".join(f"company={company_id} sku={sku}" for company_id, sku in conflicts[:20])
            raise RuntimeError(f"库存 profile 合并检测到 SKU 数据冲突，请先确认：{detail}")


def _company_profile_source(connection) -> None:
    if not _has_table(connection, "categories"):
        # 淼龙继续采用既有完整档案与 A 解析器；其他公司的业务规则保持待定。
        connection.execute(sa.text(
            "UPDATE companies SET business_profile='set_based',business_set_types='[4,5,6,8,10,12]' "
            "WHERE code='default' AND (business_profile IS NULL OR business_profile='')"
        ))
        connection.execute(sa.text(
            "UPDATE companies SET business_profile='',business_set_types='[]' WHERE code<>'default'"
        ))
        connection.execute(sa.text(
            "UPDATE companies SET inventory_profile='A' "
            "WHERE inventory_profile IS NULL AND code='default'"
        ))
        if _has_table(connection, "inventory_items") and "category" in _columns(connection, "inventory_items"):
            connection.execute(sa.text(
                "UPDATE companies SET inventory_profile=(SELECT MIN(i.category) FROM inventory_items i "
                "WHERE i.company_id=companies.id) WHERE inventory_profile IS NULL AND EXISTS "
                "(SELECT 1 FROM inventory_items i WHERE i.company_id=companies.id)"
            ))
        return
    # 业务档案只迁移淼龙的默认规则，其他公司的旧档案保留在 legacy 表待后续确认。
    connection.execute(sa.text(
        "UPDATE companies SET "
        "business_profile=CASE WHEN companies.code='default' THEN COALESCE((SELECT template_type FROM categories c WHERE c.company_id=companies.id AND c.is_default IS TRUE "
        "ORDER BY c.sort_order, c.id LIMIT 1),'set_based') ELSE '' END, "
        "business_set_types=CASE WHEN companies.code<>'default' THEN '[]' "
        "WHEN COALESCE((SELECT template_type FROM categories c WHERE c.company_id=companies.id AND c.is_default IS TRUE "
        "ORDER BY c.sort_order, c.id LIMIT 1),'set_based')='custom_set' "
        "THEN COALESCE((SELECT NULLIF(set_types,'') FROM categories c WHERE c.company_id=companies.id AND c.is_default IS TRUE "
        "ORDER BY c.sort_order, c.id LIMIT 1),'[]') "
        "WHEN COALESCE((SELECT template_type FROM categories c WHERE c.company_id=companies.id AND c.is_default IS TRUE "
        "ORDER BY c.sort_order, c.id LIMIT 1),'set_based')='no_set' THEN '[]' "
        "ELSE '[4,5,6,8,10,12]' END, "
        "inventory_profile=CASE WHEN EXISTS (SELECT 1 FROM categories c WHERE c.company_id=companies.id AND c.is_default IS TRUE) "
        "THEN COALESCE((SELECT NULLIF(inventory_category,'') FROM categories c WHERE c.company_id=companies.id AND c.is_default IS TRUE "
        "ORDER BY c.sort_order, c.id LIMIT 1), 'A') ELSE inventory_profile END"
    ))
    # 没有旧业务品类的公司按旧库存表记录迁移；完全空的新公司保持 NULL。
    if _has_table(connection, "inventory_items"):
        connection.execute(sa.text(
            "UPDATE companies SET inventory_profile=(SELECT MIN(category) FROM inventory_items i "
            "WHERE i.company_id=companies.id) WHERE inventory_profile IS NULL AND EXISTS "
            "(SELECT 1 FROM inventory_items i WHERE i.company_id=companies.id)"
        ))


def _collapse_region_configs(connection) -> None:
    if not _has_table(connection, "region_configs") or "category_id" not in _columns(connection, "region_configs"):
        return
    op.create_table(
        "region_configs_company_new",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("company_id", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("region_id", sa.Integer(), nullable=False),
        sa.Column("module", sa.String(20), nullable=False),
        sa.Column("strategy", sa.String(64), nullable=False),
        sa.Column("config_json", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("company_id", "region_id", "module", name="uq_region_config_company_region_module"),
    )
    if _has_table(connection, "categories"):
        connection.execute(sa.text(
            "INSERT INTO region_configs_company_new "
            "(id,company_id,region_id,module,strategy,config_json,version,updated_by,updated_at) "
            "SELECT id,company_id,region_id,module,strategy,config_json,version,updated_by,updated_at FROM ("
            "SELECT rc.*, ROW_NUMBER() OVER (PARTITION BY rc.company_id,rc.region_id,rc.module "
            "ORDER BY c.sort_order,c.id) AS rn "
            "FROM region_configs rc JOIN categories c ON c.id=rc.category_id "
            "WHERE c.is_default IS TRUE AND c.company_id=(SELECT id FROM companies WHERE code='default')"
            ") ranked WHERE rn=1"
        ))
    else:
        connection.execute(sa.text(
            "INSERT INTO region_configs_company_new "
            "(id,company_id,region_id,module,strategy,config_json,version,updated_by,updated_at) "
            "SELECT id,company_id,region_id,module,strategy,config_json,version,updated_by,updated_at FROM region_configs"
        ))
    op.drop_table("region_configs")
    op.rename_table("region_configs_company_new", "region_configs")
    op.create_index("ix_region_configs_company_id", "region_configs", ["company_id"], unique=False)
    op.create_index("ix_region_configs_region_id", "region_configs", ["region_id"], unique=False)


def _collapse_headcost_table(connection, table: str, value_column: str) -> None:
    if not _has_table(connection, table):
        return
    columns = _columns(connection, table)
    if "category_id" not in columns:
        return
    new_table = f"{table}_company_new"
    if table == "half_headcost_skus":
        value_type = sa.String(64)
        value_default = "单品"
    else:
        value_type = sa.Float()
        value_default = None
    op.create_table(
        new_table,
        sa.Column("company_id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("sku", sa.String(255), primary_key=True, nullable=False),
        sa.Column(value_column, value_type, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    query = sa.text(
        f"SELECT c.company_id,h.sku,h.{value_column},h.updated_at FROM {table} h "
        "JOIN categories c ON c.id=h.category_id "
        "WHERE c.is_default IS TRUE AND c.company_id=(SELECT id FROM companies WHERE code='default') "
        "ORDER BY c.company_id,c.sort_order,c.id"
    )
    selected: dict[tuple[int, str], tuple] = {}
    for row in connection.execute(query):
        selected.setdefault((int(row[0]), str(row[1])), (row[2], row[3]))
    for (company_id, sku), (value, updated_at) in selected.items():
        connection.execute(sa.text(
            f"INSERT INTO {new_table} (company_id,sku,{value_column},updated_at) "
            "VALUES (:company_id,:sku,:value,:updated_at)"
        ), {"company_id": company_id, "sku": sku, "value": value if value is not None else value_default, "updated_at": updated_at})
    op.drop_table(table)
    op.rename_table(new_table, table)
    op.create_index(f"ix_{table}_company_id", table, ["company_id"], unique=False)


def _collapse_inventory_profile(connection) -> None:
    if not _has_table(connection, "inventory_items"):
        return
    columns = _columns(connection, "inventory_items")
    if "category" not in columns:
        return
    old_table = "inventory_items_legacy_profile"
    # SQLite keeps explicit index names attached to the renamed table; clear them
    # before creating same-named company/SKU indexes on the replacement table.
    connection.execute(sa.text("DROP INDEX IF EXISTS ix_inventory_items_company_id"))
    connection.execute(sa.text("DROP INDEX IF EXISTS ix_inventory_items_sku"))
    connection.execute(sa.text("DROP INDEX IF EXISTS ix_inventory_items_category"))
    op.rename_table("inventory_items", old_table)
    op.create_table(
        "inventory_items",
        sa.Column("company_id", sa.Integer(), primary_key=True, nullable=False, server_default="1"),
        sa.Column("sku", sa.String(255), primary_key=True, nullable=False),
        sa.Column("price", sa.Float(), nullable=True),
        sa.Column("set_type", sa.String(64), nullable=True),
        sa.Column("source_sheet", sa.String(255), nullable=True),
        sa.Column("source_row", sa.Integer(), nullable=True),
        sa.Column("source_column", sa.Integer(), nullable=True),
        sa.Column("inventory_version_id", sa.Integer(), nullable=True),
        sa.Column("manual_combo", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    if "category" in columns and _has_table(connection, "companies"):
        rows = connection.execute(sa.text(
            "SELECT i.company_id,i.sku,i.price,i.set_type,i.source_sheet,i.source_row,i.source_column,i.inventory_version_id,i.manual_combo,i.updated_at "
            f"FROM {old_table} i JOIN companies c ON c.id=i.company_id "
            "WHERE i.category=COALESCE(NULLIF(c.inventory_profile,''),i.category) ORDER BY i.company_id,i.sku"
        )).all()
    else:
        rows = connection.execute(sa.text(
            "SELECT company_id,sku,price,set_type,source_sheet,source_row,source_column,inventory_version_id,manual_combo,updated_at "
            f"FROM {old_table} ORDER BY company_id,sku"
        )).all()
    for row in rows:
        connection.execute(sa.text(
            "INSERT INTO inventory_items (company_id,sku,price,set_type,source_sheet,source_row,source_column,inventory_version_id,manual_combo,updated_at) "
            "VALUES (:company_id,:sku,:price,:set_type,:sheet,:source_row,:source_column,:version,:manual_combo,:updated_at)"
        ), {"company_id": row[0], "sku": row[1], "price": row[2], "set_type": row[3], "sheet": row[4], "source_row": row[5], "source_column": row[6], "version": row[7], "manual_combo": row[8], "updated_at": row[9]})
    op.create_index("ix_inventory_items_company_id", "inventory_items", ["company_id"], unique=False)
    op.create_index("ix_inventory_items_sku", "inventory_items", ["sku"], unique=False)
    op.drop_table(old_table)


def _normalize_inventory_versions(connection) -> None:
    """Keep inventory-version current markers aligned with each company's selected parser profile."""
    if not _has_table(connection, "inventory_versions"):
        return
    columns = _columns(connection, "inventory_versions")
    if "category" not in columns or "company_id" not in columns:
        return
    rows = connection.execute(sa.text(
        "SELECT v.id,v.company_id,v.category,v.is_current,c.inventory_profile "
        "FROM inventory_versions v LEFT JOIN companies c ON c.id=v.company_id "
        "ORDER BY v.company_id,v.id DESC"
    )).all()
    current_by_company: dict[int, int] = {}
    # The highest version id is the latest parsed version for that profile; the
    # legacy current flag can point at a different profile and must not win.
    for version_id, company_id, parser_profile, _, company_profile in rows:
        if company_profile and parser_profile == company_profile:
            current_by_company.setdefault(int(company_id), int(version_id))
    for version_id, company_id, _, is_current, _ in rows:
        expected = current_by_company.get(int(company_id)) == int(version_id)
        if bool(is_current) != expected:
            connection.execute(sa.text(
                "UPDATE inventory_versions SET is_current=:current WHERE id=:id"
            ), {"current": expected, "id": version_id})
    connection.execute(sa.text("DROP INDEX IF EXISTS ix_inventory_versions_category"))
    op.drop_column("inventory_versions", "category")


def _migrate_settings_and_snapshots(connection) -> None:
    if _has_table(connection, "app_settings") and _has_table(connection, "categories"):
        archive = "legacy_activity_skc_rules_20261214"
        if not _has_table(connection, archive):
            connection.execute(sa.text(
                f"CREATE TABLE {archive} AS SELECT * FROM app_settings WHERE key LIKE 'activity_skc_rules:%'"
            ))
        rows = connection.execute(sa.text(
            "SELECT c.company_id,c.code,s.value,s.updated_at FROM categories c "
            "JOIN app_settings s ON s.company_id=c.company_id AND s.key=('activity_skc_rules:' || c.code) "
            "WHERE c.is_default IS TRUE AND c.company_id=(SELECT id FROM companies WHERE code='default')"
        )).all()
        for row in rows:
            connection.execute(sa.text(
                "INSERT INTO app_settings (company_id,key,value,updated_at) VALUES (:company_id,'activity_skc_rules',:value,:updated_at) "
                "ON CONFLICT (company_id,key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at"
            ), {"company_id": row[0], "value": row[2], "updated_at": row[3]})
        connection.execute(sa.text("DELETE FROM app_settings WHERE key LIKE 'activity_skc_rules:%'"))
    for table, id_column, payload_column in (("tasks", "id", "payload"), ("activity_jobs", "id", "config_snapshot")):
        if not _has_table(connection, table) or payload_column not in _columns(connection, table):
            continue
        rows = connection.execute(sa.text(f"SELECT {id_column},{payload_column} FROM {table}")).all()
        for row_id, raw in rows:
            try:
                value = json.loads(raw or "{}")
            except (TypeError, json.JSONDecodeError):
                continue
            if not isinstance(value, dict):
                continue
            category = value.pop("category", None)
            if category and isinstance(category, dict):
                value["business_profile"] = {
                    "profile": category.get("template_type", "set_based"),
                    "set_types": category.get("set_types") or [4, 5, 6, 8, 10, 12],
                }
            encoded = json.dumps(value, ensure_ascii=False)
            connection.execute(sa.text(f"UPDATE {table} SET {payload_column}=:value WHERE {id_column}=:id"), {"value": encoded, "id": row_id})
    if _has_table(connection, "permission_groups"):
        rows = connection.execute(sa.text("SELECT id,permissions_json FROM permission_groups")).all()
        for row_id, raw in rows:
            try:
                permissions = json.loads(raw or "{}")
            except (TypeError, json.JSONDecodeError):
                continue
            if isinstance(permissions, dict) and "categories" in permissions:
                permissions.pop("categories", None)
                connection.execute(sa.text("UPDATE permission_groups SET permissions_json=:value WHERE id=:id"), {"value": json.dumps(permissions, ensure_ascii=False), "id": row_id})


def upgrade() -> None:
    connection = op.get_bind()
    if not _has_table(connection, "companies"):
        return
    # 保留完整迁移前快照，便于从备份/档案表还原选择与冲突记录。
    for source, archive in (
        ("categories", "legacy_business_categories_20261210"),
        ("region_configs", "legacy_region_configs_20261210"),
        ("half_headcost_skus", "legacy_half_headcost_skus_20261210"),
        ("weight_headcost_skus", "legacy_weight_headcost_skus_20261210"),
        ("inventory_items", "legacy_inventory_items_20261210"),
        ("inventory_versions", "legacy_inventory_versions_20261210"),
        ("users", "legacy_users_category_scope_20261210"),
        ("permission_groups", "legacy_permission_groups_categories_20261210"),
        ("activity_jobs", "legacy_activity_jobs_categories_20261210"),
    ):
        if _has_table(connection, source) and not _has_table(connection, archive):
            connection.execute(sa.text(f"CREATE TABLE {archive} AS SELECT * FROM {source}"))
    _archive_company_business_profiles(connection)
    _ensure_company_columns(connection)
    _company_profile_source(connection)
    _check_conflicts(connection)
    _collapse_region_configs(connection)
    _collapse_headcost_table(connection, "half_headcost_skus", "set_type")
    _collapse_headcost_table(connection, "weight_headcost_skus", "weight_g")
    _collapse_inventory_profile(connection)
    _normalize_inventory_versions(connection)
    _migrate_settings_and_snapshots(connection)
    if _has_table(connection, "users") and "categories" in _columns(connection, "users"):
        op.drop_column("users", "categories")
    if _has_table(connection, "activity_jobs"):
        columns = _columns(connection, "activity_jobs")
        for name in ("category_code", "category_name"):
            if name in columns:
                op.drop_column("activity_jobs", name)
    if _has_table(connection, "categories"):
        op.drop_table("categories")


def downgrade() -> None:
    raise RuntimeError("20261210_01 不支持自动降级；请先从 legacy_*_20261210 档案表恢复，再按迁移前版本进行结构还原")
