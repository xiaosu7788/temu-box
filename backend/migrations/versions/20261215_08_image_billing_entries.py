"""新增生图供应商月账单记录。"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261215_08"
down_revision = "20261215_07"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "image_billing_entries",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("period", sa.String(7), nullable=False),
        sa.Column("channel_id", sa.String(64), nullable=True),
        sa.Column("channel_name", sa.String(120), nullable=False, server_default=""),
        sa.Column("currency", sa.String(3), nullable=False, server_default="USD"),
        sa.Column("amount_cents", sa.Integer(), nullable=False),
        sa.Column("reference", sa.String(240), nullable=False, server_default=""),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_image_billing_entries_period", "image_billing_entries", ["period"])
    op.create_index("ix_image_billing_entries_channel_id", "image_billing_entries", ["channel_id"])
    op.create_index("ix_image_billing_entries_created_at", "image_billing_entries", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_image_billing_entries_created_at", table_name="image_billing_entries")
    op.drop_index("ix_image_billing_entries_channel_id", table_name="image_billing_entries")
    op.drop_index("ix_image_billing_entries_period", table_name="image_billing_entries")
    op.drop_table("image_billing_entries")
