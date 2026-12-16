"""为生图渠道保存协议与模型级路由配置。"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261215_05"
down_revision = "20261215_04"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "image_channels",
        sa.Column("models_json", sa.Text(), nullable=False, server_default="[]"),
    )
    op.add_column("image_channels", sa.Column("protocol", sa.String(24), nullable=False, server_default="openai"))
    op.add_column("image_channels", sa.Column("auth_mode", sa.String(24), nullable=False, server_default="bearer"))
    op.add_column("image_channels", sa.Column("auth_header", sa.String(120), nullable=True))
    op.add_column("image_channels", sa.Column("auth_prefix", sa.String(64), nullable=True))
    op.add_column("image_channels", sa.Column("create_path", sa.String(500), nullable=True))
    op.add_column("image_channels", sa.Column("edit_path", sa.String(500), nullable=True))
    op.add_column("image_channels", sa.Column("query_path", sa.String(500), nullable=True))
    op.add_column("image_channels", sa.Column("model_routes_json", sa.Text(), nullable=False, server_default="[]"))
    op.add_column("image_channels", sa.Column("api_key_updated_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("image_channels", sa.Column("cost_per_image_cents", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("image_channels", sa.Column("cost_currency", sa.String(3), nullable=False, server_default="USD"))


def downgrade() -> None:
    op.drop_column("image_channels", "edit_path")
    op.drop_column("image_channels", "create_path")
    op.drop_column("image_channels", "query_path")
    op.drop_column("image_channels", "model_routes_json")
    op.drop_column("image_channels", "cost_currency")
    op.drop_column("image_channels", "cost_per_image_cents")
    op.drop_column("image_channels", "api_key_updated_at")
    op.drop_column("image_channels", "auth_prefix")
    op.drop_column("image_channels", "auth_header")
    op.drop_column("image_channels", "auth_mode")
    op.drop_column("image_channels", "protocol")
    op.drop_column("image_channels", "models_json")
