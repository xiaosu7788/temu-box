"""飞书公司级多数据表配置与通用快照。"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20261225_02"
down_revision = "20261225_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "feishu_table_sources",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("wiki_url", sa.Text(), nullable=False, server_default=""),
        sa.Column("table_role", sa.String(32), nullable=False, server_default="custom"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("company_id", "wiki_url", name="uq_feishu_table_source_url"),
    )
    op.create_index("ix_feishu_table_sources_company_id", "feishu_table_sources", ["company_id"])

    op.create_table(
        "feishu_table_snapshots",
        sa.Column("source_id", sa.Integer(), primary_key=True),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("node_title", sa.String(255), nullable=False, server_default=""),
        sa.Column("columns_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("record_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_feishu_table_snapshots_company_id", "feishu_table_snapshots", ["company_id"])

    op.create_table(
        "feishu_table_records",
        sa.Column("source_id", sa.Integer(), primary_key=True),
        sa.Column("record_id", sa.String(255), primary_key=True),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("payload_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("feishu_table_records")
    op.drop_index("ix_feishu_table_snapshots_company_id", table_name="feishu_table_snapshots")
    op.drop_table("feishu_table_snapshots")
    op.drop_index("ix_feishu_table_sources_company_id", table_name="feishu_table_sources")
    op.drop_table("feishu_table_sources")
