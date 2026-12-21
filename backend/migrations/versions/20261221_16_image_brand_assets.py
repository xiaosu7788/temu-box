"""品牌资产库。"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20261221_16"
down_revision = "20261220_15"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "image_brand_assets",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("filename", sa.String(255), server_default="", nullable=False),
        sa.Column("storage_key", sa.String(1024), nullable=False),
        sa.Column("mime", sa.String(64), nullable=False),
        sa.Column("bytes", sa.Integer(), server_default="0", nullable=False),
        sa.Column("metadata_json", sa.Text(), server_default="{}", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_image_brand_assets_owner_id", "image_brand_assets", ["owner_id"])
    op.create_index("ix_image_brand_assets_kind", "image_brand_assets", ["kind"])
    op.create_index("ix_image_brand_assets_created_at", "image_brand_assets", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_image_brand_assets_created_at", table_name="image_brand_assets")
    op.drop_index("ix_image_brand_assets_kind", table_name="image_brand_assets")
    op.drop_index("ix_image_brand_assets_owner_id", table_name="image_brand_assets")
    op.drop_table("image_brand_assets")
