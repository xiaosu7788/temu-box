"""库存管理拆出「头程减半名单」「克重计算头程」两个细分权限

Revision ID: 20261206_01
Revises: 20261205_01
Create Date: 2026-12-06

权限 key 变了，但存量账号的授权是 JSON 数组，不补会**静默丢权限**：

- `users.modules` 里已有 `inventory` 的，补 `inventory_half` / `inventory_weight`
- `users.admin_modules` 里已有 `inventory` 的，补 `half_headcost` / `weight_headcost`

未配置（`[]` = 按默认全开）与显式全关（`["none"]`）不动。
"""

import json

import sqlalchemy as sa
from alembic import op

revision = "20261206_01"
down_revision = "20261205_01"
branch_labels = None
depends_on = None

# (列名, 旧父 key, 要补的子 key)
PAIRS = (
    ("modules", "inventory", ("inventory_half", "inventory_weight")),
    ("admin_modules", "inventory", ("half_headcost", "weight_headcost")),
)


def _load(raw) -> list:
    if not raw:
        return []
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return []
    return [str(x) for x in value] if isinstance(value, list) else []


def _dump(items: list) -> str:
    cleaned = []
    for item in items:
        text = str(item).strip()
        if text and text not in cleaned:
            cleaned.append(text)
    return json.dumps(cleaned, ensure_ascii=False)


def upgrade() -> None:
    connection = op.get_bind()
    if not sa.inspect(connection).has_table("users"):
        return
    columns = {c["name"] for c in sa.inspect(connection).get_columns("users")}
    for column, parent, subs in PAIRS:
        if column not in columns:
            continue
        rows = connection.execute(sa.text(f"SELECT id, {column} FROM users")).fetchall()
        for user_id, raw in rows:
            keys = _load(raw)
            if not keys or parent not in keys:
                continue
            missing = [key for key in subs if key not in keys]
            if not missing:
                continue
            connection.execute(
                sa.text(f"UPDATE users SET {column} = :value WHERE id = :id"),
                {"value": _dump(keys + missing), "id": user_id},
            )


def downgrade() -> None:
    connection = op.get_bind()
    if not sa.inspect(connection).has_table("users"):
        return
    columns = {c["name"] for c in sa.inspect(connection).get_columns("users")}
    for column, _parent, subs in PAIRS:
        if column not in columns:
            continue
        rows = connection.execute(sa.text(f"SELECT id, {column} FROM users")).fetchall()
        for user_id, raw in rows:
            keys = _load(raw)
            kept = [key for key in keys if key not in subs]
            if kept == keys:
                continue
            connection.execute(
                sa.text(f"UPDATE users SET {column} = :value WHERE id = :id"),
                {"value": _dump(kept), "id": user_id},
            )
