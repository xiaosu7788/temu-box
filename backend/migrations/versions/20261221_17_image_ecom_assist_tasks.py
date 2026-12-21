"""电商 AI 商品识别与套图策划后台任务。"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20261221_17"
down_revision = "20261221_16"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "image_ecom_assist_tasks",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), server_default="queued", nullable=False),
        sa.Column("payload_json", sa.Text(), server_default="{}", nullable=False),
        sa.Column("result_json", sa.Text(), server_default="", nullable=False),
        sa.Column("error_code", sa.String(80), server_default="", nullable=False),
        sa.Column("error_message", sa.Text(), server_default="", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_image_ecom_assist_tasks_owner_id", "image_ecom_assist_tasks", ["owner_id"])
    op.create_index("ix_image_ecom_assist_tasks_status", "image_ecom_assist_tasks", ["status"])
    op.create_index("ix_image_ecom_assist_tasks_created_at", "image_ecom_assist_tasks", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_image_ecom_assist_tasks_created_at", table_name="image_ecom_assist_tasks")
    op.drop_index("ix_image_ecom_assist_tasks_status", table_name="image_ecom_assist_tasks")
    op.drop_index("ix_image_ecom_assist_tasks_owner_id", table_name="image_ecom_assist_tasks")
    op.drop_table("image_ecom_assist_tasks")
