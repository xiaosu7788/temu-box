"""持久化生图逻辑模型、渠道权重与任务模型 ID。"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261215_07"
down_revision = "20261215_06"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "image_logical_models",
        sa.Column("id", sa.String(200), primary_key=True),
        sa.Column("nickname", sa.String(120), nullable=False, server_default=""),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("bindings_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("capabilities_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("fallback_chain_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("base_points", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.add_column("image_jobs", sa.Column("logical_model_id", sa.String(200), nullable=True))
    op.create_index("ix_image_jobs_logical_model_id", "image_jobs", ["logical_model_id"])


def downgrade() -> None:
    op.drop_index("ix_image_jobs_logical_model_id", table_name="image_jobs")
    op.drop_column("image_jobs", "logical_model_id")
    op.drop_table("image_logical_models")
