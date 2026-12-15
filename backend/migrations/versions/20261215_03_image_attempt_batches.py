"""新增生图 attempt、批次与逐张输出状态。

Revision ID: 20261215_03
Revises: 20261215_02
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261215_03"
down_revision = "20261215_02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "image_job_attempts",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("job_id", sa.String(64), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="running"),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("channel_id", sa.String(64), nullable=True),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("provider_task_id", sa.String(200), nullable=True),
        sa.Column("worker_id", sa.String(120), nullable=True),
        sa.Column("request_fingerprint", sa.String(128), nullable=False, server_default=""),
        sa.Column("last_upstream_status", sa.String(64), nullable=True),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("error_message", sa.String(500), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("job_id", "attempt_no", name="uq_image_job_attempt_no"),
    )
    op.create_index("ix_image_job_attempts_job_id", "image_job_attempts", ["job_id"])
    op.create_index("ix_image_job_attempts_status", "image_job_attempts", ["status"])
    op.create_index("ix_image_job_attempts_channel_id", "image_job_attempts", ["channel_id"])

    op.create_table(
        "image_job_outputs",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("job_id", sa.String(64), nullable=False),
        sa.Column("request_index", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("asset_id", sa.String(64), nullable=True),
        sa.Column("error_message", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("job_id", "request_index", name="uq_image_job_output_slot"),
    )
    op.create_index("ix_image_job_outputs_job_id", "image_job_outputs", ["job_id"])
    op.create_index("ix_image_job_outputs_status", "image_job_outputs", ["status"])

    op.create_table(
        "image_job_batches",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("request_key", sa.String(160), nullable=False, server_default=""),
        sa.Column("status", sa.String(24), nullable=False, server_default="active"),
        sa.Column("prompts_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("params_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("prompt_counts_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("next_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_jobs", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("completed_jobs", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.String(500), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_image_job_batches_owner_id", "image_job_batches", ["owner_id"])
    op.create_index("ix_image_job_batches_status", "image_job_batches", ["status"])
    op.create_index(
        "uq_image_job_batches_owner_request_key",
        "image_job_batches",
        ["owner_id", "request_key"],
        unique=True,
        postgresql_where=sa.text("request_key <> ''"),
        sqlite_where=sa.text("request_key <> ''"),
    )


def downgrade() -> None:
    op.drop_index("uq_image_job_batches_owner_request_key", table_name="image_job_batches")
    op.drop_table("image_job_batches")
    op.drop_table("image_job_outputs")
    op.drop_table("image_job_attempts")
