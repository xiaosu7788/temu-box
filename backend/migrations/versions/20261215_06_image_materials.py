"""新增独立持久化的生图素材库。"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261215_06"
down_revision = "20261215_05"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "image_materials",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("storage_key", sa.String(1024), nullable=False, unique=True),
        sa.Column("source_asset_id", sa.String(64), nullable=True),
        sa.Column("source_job_id", sa.String(64), nullable=True),
        sa.Column("mime", sa.String(64), nullable=False, server_default="image/png"),
        sa.Column("bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("filename", sa.String(255), nullable=False, server_default="material.png"),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_image_materials_owner_id", "image_materials", ["owner_id"])
    op.create_index("ix_image_materials_source_asset_id", "image_materials", ["source_asset_id"])
    op.create_index("ix_image_materials_source_job_id", "image_materials", ["source_job_id"])
    op.create_index("ix_image_materials_last_used_at", "image_materials", ["last_used_at"])
    op.create_index("ix_image_materials_created_at", "image_materials", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_image_materials_created_at", table_name="image_materials")
    op.drop_index("ix_image_materials_last_used_at", table_name="image_materials")
    op.drop_index("ix_image_materials_source_job_id", table_name="image_materials")
    op.drop_index("ix_image_materials_source_asset_id", table_name="image_materials")
    op.drop_index("ix_image_materials_owner_id", table_name="image_materials")
    op.drop_table("image_materials")
