"""电商交付质量：固定叠字、品牌风格预设与商品档案。"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261219_14"
down_revision = "20261218_13"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "image_ecom_slots",
        sa.Column("render_json", sa.Text(), server_default="{}", nullable=False),
    )
    op.create_table(
        "image_ecom_style_presets",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("style_lock_json", sa.Text(), server_default="{}", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_image_ecom_style_presets_owner_id", "image_ecom_style_presets", ["owner_id"])
    op.create_index("ix_image_ecom_style_presets_created_at", "image_ecom_style_presets", ["created_at"])

    op.create_table(
        "image_ecom_product_archives",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("platform", sa.String(40), server_default="", nullable=False),
        sa.Column("category", sa.String(80), server_default="", nullable=False),
        sa.Column("copy_language", sa.String(16), server_default="auto", nullable=False),
        sa.Column("product_json", sa.Text(), server_default="{}", nullable=False),
        sa.Column("references_json", sa.Text(), server_default="[]", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_image_ecom_product_archives_owner_id", "image_ecom_product_archives", ["owner_id"])
    op.create_index("ix_image_ecom_product_archives_created_at", "image_ecom_product_archives", ["created_at"])


def downgrade() -> None:
    for name in (
        "ix_image_ecom_product_archives_created_at",
        "ix_image_ecom_product_archives_owner_id",
    ):
        op.drop_index(name, table_name="image_ecom_product_archives")
    op.drop_table("image_ecom_product_archives")
    for name in (
        "ix_image_ecom_style_presets_created_at",
        "ix_image_ecom_style_presets_owner_id",
    ):
        op.drop_index(name, table_name="image_ecom_style_presets")
    op.drop_table("image_ecom_style_presets")
    op.drop_column("image_ecom_slots", "render_json")
