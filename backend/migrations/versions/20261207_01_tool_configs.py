"""工具箱参数表

Revision ID: 20261207_01
Revises: 20261206_01
Create Date: 2026-12-07

新建 `tool_configs`：存放各工具的参数（JSON），按公司隔离。

工具本身（名称/说明/分类/图标）是代码里的静态目录，不建表 —— 新增工具不用迁移；
只有「参数」需要落库，这样管理员改参数不用发版。没保存过参数时回退到代码里的默认值。
"""

import sqlalchemy as sa
from alembic import op

revision = "20261207_01"
down_revision = "20261206_01"
branch_labels = None
depends_on = None


def _columns(connection, table: str) -> set:
    return {c["name"] for c in sa.inspect(connection).get_columns(table)}


def upgrade() -> None:
    connection = op.get_bind()
    inspector = sa.inspect(connection)
    if inspector.has_table("tool_configs"):
        return
    op.create_table(
        "tool_configs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("company_id", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("tool_code", sa.String(length=64), nullable=False),
        sa.Column("config_json", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("company_id", "tool_code", name="uq_tool_config_company_code"),
    )
    op.create_index("ix_tool_configs_company_id", "tool_configs", ["company_id"])
    op.create_index("ix_tool_configs_tool_code", "tool_configs", ["tool_code"])


def downgrade() -> None:
    connection = op.get_bind()
    if not sa.inspect(connection).has_table("tool_configs"):
        return
    op.drop_index("ix_tool_configs_tool_code", table_name="tool_configs")
    op.drop_index("ix_tool_configs_company_id", table_name="tool_configs")
    op.drop_table("tool_configs")