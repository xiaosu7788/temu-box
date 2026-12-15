"""为生图任务增加 Worker 租约与幂等约束。

Revision ID: 20261215_02
Revises: 20261215_01
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261215_02"
down_revision = "20261215_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("image_jobs", sa.Column("worker_id", sa.String(120), nullable=True))
    op.add_column("image_jobs", sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("image_jobs", sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("image_jobs", sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_image_jobs_worker_id", "image_jobs", ["worker_id"])
    op.create_index("ix_image_jobs_lease_until", "image_jobs", ["lease_until"])
    op.create_index("ix_image_jobs_next_run_at", "image_jobs", ["next_run_at"])
    # 空 request_key 表示没有幂等键，只有显式幂等键参与唯一约束。
    op.create_index(
        "uq_image_jobs_owner_request_key",
        "image_jobs",
        ["owner_id", "request_key"],
        unique=True,
        postgresql_where=sa.text("request_key <> ''"),
        sqlite_where=sa.text("request_key <> ''"),
    )


def downgrade() -> None:
    op.drop_index("uq_image_jobs_owner_request_key", table_name="image_jobs")
    op.drop_index("ix_image_jobs_next_run_at", table_name="image_jobs")
    op.drop_index("ix_image_jobs_lease_until", table_name="image_jobs")
    op.drop_index("ix_image_jobs_worker_id", table_name="image_jobs")
    op.drop_column("image_jobs", "next_run_at")
    op.drop_column("image_jobs", "last_heartbeat_at")
    op.drop_column("image_jobs", "lease_until")
    op.drop_column("image_jobs", "worker_id")
