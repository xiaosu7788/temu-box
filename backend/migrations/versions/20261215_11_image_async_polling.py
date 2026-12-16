"""持久化生图上游轮询时间。"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261215_11"
down_revision = "20261215_10"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "image_job_attempts",
        sa.Column("next_poll_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_image_job_attempts_next_poll_at",
        "image_job_attempts",
        ["next_poll_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_image_job_attempts_next_poll_at", table_name="image_job_attempts")
    op.drop_column("image_job_attempts", "next_poll_at")
