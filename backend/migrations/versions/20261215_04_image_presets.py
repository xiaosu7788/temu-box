"""新增用户生图参数预设。"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261215_04"
down_revision = "20261215_03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "image_presets",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False, server_default=""),
        sa.Column("negative_prompt", sa.Text(), nullable=False, server_default=""),
        sa.Column("model", sa.String(200), nullable=False, server_default=""),
        sa.Column("size", sa.String(32), nullable=False, server_default="1:1"),
        sa.Column("quality", sa.String(16), nullable=False, server_default="auto"),
        sa.Column("output_format", sa.String(8), nullable=False, server_default="png"),
        sa.Column("count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("owner_id", "name", name="uq_image_preset_owner_name"),
    )
    op.create_index("ix_image_presets_owner_id", "image_presets", ["owner_id"])


def downgrade() -> None:
    op.drop_index("ix_image_presets_owner_id", table_name="image_presets")
    op.drop_table("image_presets")
