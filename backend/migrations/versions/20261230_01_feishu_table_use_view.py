"""飞书数据表支持按链接视图同步。"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20261230_01"
down_revision = "20261225_02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("feishu_table_sources") as batch:
        batch.add_column(
            sa.Column("use_view", sa.Boolean(), nullable=False, server_default=sa.false())
        )
    sources = sa.table(
        "feishu_table_sources",
        sa.column("table_role", sa.String()),
        sa.column("use_view", sa.Boolean()),
    )
    op.execute(
        sources.update()
        .where(sources.c.table_role == "inventory")
        .values(use_view=True)
    )


def downgrade() -> None:
    with op.batch_alter_table("feishu_table_sources") as batch:
        batch.drop_column("use_view")
