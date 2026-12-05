"""公司默认标记可切换

Revision ID: 20261205_01
Revises: 20261204_01
Create Date: 2026-12-05

companies 新增 is_default：

- 「默认公司」= 新账号默认归属的公司，管理员可以在页面上一键改到别家
- 与升级锚点（code=default，承载升级前历史数据）是两个概念：锚点代号仍锁定，
  但默认标记可以在各公司之间转移
- 升级时把锚点设为默认，保持既有行为
"""

import sqlalchemy as sa
from alembic import op

revision = "20261205_01"
down_revision = "20261204_01"
branch_labels = None
depends_on = None

DEFAULT_COMPANY_CODE = "default"


def _columns(connection, table: str) -> set:
    return {c["name"] for c in sa.inspect(connection).get_columns(table)}


def upgrade() -> None:
    connection = op.get_bind()
    if "is_default" not in _columns(connection, "companies"):
        op.add_column(
            "companies",
            sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        )
    # 一家默认公司都没有时，把锚点设为默认（保持升级前行为）
    # 注意用布尔字面量而不是 = 1：PostgreSQL 的 boolean 不接受整数比较
    existing = connection.execute(sa.text("SELECT 1 FROM companies WHERE is_default LIMIT 1")).fetchone()
    if existing is None:
        connection.execute(
            sa.text("UPDATE companies SET is_default = TRUE WHERE code = :code"),
            {"code": DEFAULT_COMPANY_CODE},
        )


def downgrade() -> None:
    connection = op.get_bind()
    if "is_default" in _columns(connection, "companies"):
        op.drop_column("companies", "is_default")
