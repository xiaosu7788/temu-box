"""活动 ID 利润预设表

Revision ID: 20261208_01
Revises: 20261207_01
Create Date: 2026-12-08

用户把自己常用的「ID → 利润调整」条件存成预设，报活动时一键套用，不用每次重填。

按 (company_id, user_id) 隔离：预设跟着人走，换公司后不会串到别的公司；
同一用户下名称唯一。
"""

import sqlalchemy as sa
from alembic import op

revision = "20261208_01"
down_revision = "20261207_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    if sa.inspect(connection).has_table("activity_profit_presets"):
        return
    op.create_table(
        "activity_profit_presets",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("company_id", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=60), nullable=False),
        sa.Column("rules_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("company_id", "user_id", "name", name="uq_activity_profit_preset_name"),
    )
    op.create_index("ix_activity_profit_presets_company_id", "activity_profit_presets", ["company_id"])
    op.create_index("ix_activity_profit_presets_user_id", "activity_profit_presets", ["user_id"])


def downgrade() -> None:
    connection = op.get_bind()
    if not sa.inspect(connection).has_table("activity_profit_presets"):
        return
    op.drop_index("ix_activity_profit_presets_user_id", table_name="activity_profit_presets")
    op.drop_index("ix_activity_profit_presets_company_id", table_name="activity_profit_presets")
    op.drop_table("activity_profit_presets")