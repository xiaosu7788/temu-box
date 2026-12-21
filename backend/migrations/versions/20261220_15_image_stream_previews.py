"""运行中生图任务的临时预览。"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261220_15"
down_revision = "20261219_14"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "image_job_previews",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("job_id", sa.String(64), nullable=False),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("request_index", sa.Integer(), nullable=False),
        sa.Column("storage_key", sa.String(1024), nullable=False),
        sa.Column("mime", sa.String(64), server_default="image/webp", nullable=False),
        sa.Column("bytes", sa.Integer(), server_default="0", nullable=False),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("partial_index", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("job_id", "request_index", name="uq_image_job_preview_slot"),
    )
    op.create_index("ix_image_job_previews_job_id", "image_job_previews", ["job_id"])
    op.create_index("ix_image_job_previews_owner_id", "image_job_previews", ["owner_id"])


def downgrade() -> None:
    op.drop_index("ix_image_job_previews_owner_id", table_name="image_job_previews")
    op.drop_index("ix_image_job_previews_job_id", table_name="image_job_previews")
    op.drop_table("image_job_previews")
