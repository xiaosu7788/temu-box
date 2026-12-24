"""飞书 Wiki 库存数据库快照。"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20261222_01"
down_revision = "20261221_17"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "feishu_inventory_snapshots",
        sa.Column("company_id", sa.Integer(), primary_key=True),
        sa.Column("source_name", sa.String(255), server_default="", nullable=False),
        sa.Column("node_title", sa.String(255), server_default="", nullable=False),
        sa.Column("columns_json", sa.Text(), server_default="[]", nullable=False),
        sa.Column("record_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("sku_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "feishu_inventory_items",
        sa.Column("company_id", sa.Integer(), primary_key=True),
        sa.Column("sku", sa.String(255), primary_key=True),
        sa.Column("position", sa.Integer(), server_default="0", nullable=False),
        sa.Column("payload_json", sa.Text(), server_default="{}", nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_feishu_inventory_items_company_id",
        "feishu_inventory_items",
        ["company_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_feishu_inventory_items_company_id", table_name="feishu_inventory_items")
    op.drop_table("feishu_inventory_items")
    op.drop_table("feishu_inventory_snapshots")
