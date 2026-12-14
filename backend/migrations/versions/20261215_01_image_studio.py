"""新增生图工作台任务、结果、上传与渠道表。

Revision ID: 20261215_01
Revises: 20261210_01
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261215_01"
down_revision = "20261210_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "image_channels",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False, server_default="fake"),
        sa.Column("base_url", sa.String(1024), nullable=True),
        sa.Column("model", sa.String(200), nullable=False, server_default="temu-box-demo"),
        sa.Column("api_key_ciphertext", sa.Text(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("health_status", sa.String(20), nullable=False, server_default="healthy"),
        sa.Column("consecutive_failures", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.String(500), nullable=True),
        sa.Column("last_probe_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_probe_ok", sa.Boolean(), nullable=True),
        sa.Column("last_probe_message", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_image_channels_priority", "image_channels", ["enabled", "health_status", "priority"])

    op.create_table(
        "image_jobs",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("request_key", sa.String(160), nullable=False, server_default=""),
        sa.Column("status", sa.String(24), nullable=False, server_default="queued"),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("negative_prompt", sa.Text(), nullable=False, server_default=""),
        sa.Column("params_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("provider", sa.String(32), nullable=False, server_default="fake"),
        sa.Column("channel_id", sa.String(64), nullable=True),
        sa.Column("model", sa.String(200), nullable=False, server_default="temu-box-demo"),
        sa.Column("requested_images", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("progress", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("error_message", sa.String(500), nullable=True),
        sa.Column("retry_of_id", sa.String(64), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_image_jobs_owner_id", "image_jobs", ["owner_id"])
    op.create_index("ix_image_jobs_status", "image_jobs", ["status"])
    op.create_index("ix_image_jobs_request_key", "image_jobs", ["owner_id", "request_key"])
    op.create_index("ix_image_jobs_created_at", "image_jobs", ["created_at"])

    op.create_table(
        "image_assets",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("job_id", sa.String(64), nullable=False),
        sa.Column("storage_key", sa.String(1024), nullable=False, unique=True),
        sa.Column("mime", sa.String(64), nullable=False, server_default="image/png"),
        sa.Column("bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("actual_params_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("revised_prompt", sa.Text(), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_image_assets_owner_id", "image_assets", ["owner_id"])
    op.create_index("ix_image_assets_job_id", "image_assets", ["job_id"])

    op.create_table(
        "image_uploads",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("storage_key", sa.String(1024), nullable=False, unique=True),
        sa.Column("mime", sa.String(64), nullable=False),
        sa.Column("bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("filename", sa.String(255), nullable=False, server_default="reference.png"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_image_uploads_owner_id", "image_uploads", ["owner_id"])
    op.create_index("ix_image_uploads_created_at", "image_uploads", ["created_at"])


def downgrade() -> None:
    op.drop_table("image_uploads")
    op.drop_table("image_assets")
    op.drop_table("image_jobs")
    op.drop_table("image_channels")
