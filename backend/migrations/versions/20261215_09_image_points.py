"""新增生图积分规则、用户余额与幂等账本。"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261215_09"
down_revision = "20261215_08"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "image_points_rules",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("default_base_points", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("quality_multipliers_json", sa.Text(), nullable=False, server_default='{"auto":100,"low":50,"medium":100,"high":200}'),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "image_point_accounts",
        sa.Column("owner_id", sa.Integer(), primary_key=True),
        sa.Column("balance", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "image_point_transactions",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("transaction_key", sa.String(160), nullable=False),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("job_id", sa.String(64), nullable=True),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("delta", sa.Integer(), nullable=False),
        sa.Column("balance_after", sa.Integer(), nullable=False),
        sa.Column("note", sa.String(300), nullable=False, server_default=""),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("transaction_key", name="uq_image_point_transaction_key"),
    )
    op.create_index("ix_image_point_transactions_owner_id", "image_point_transactions", ["owner_id"])
    op.create_index("ix_image_point_transactions_job_id", "image_point_transactions", ["job_id"])
    op.create_index("ix_image_point_transactions_kind", "image_point_transactions", ["kind"])
    op.create_index("ix_image_point_transactions_created_at", "image_point_transactions", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_image_point_transactions_created_at", table_name="image_point_transactions")
    op.drop_index("ix_image_point_transactions_kind", table_name="image_point_transactions")
    op.drop_index("ix_image_point_transactions_job_id", table_name="image_point_transactions")
    op.drop_index("ix_image_point_transactions_owner_id", table_name="image_point_transactions")
    op.drop_table("image_point_transactions")
    op.drop_table("image_point_accounts")
    op.drop_table("image_points_rules")
