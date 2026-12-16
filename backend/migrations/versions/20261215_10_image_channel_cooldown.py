"""增加生图渠道失败冷却状态。"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261215_10"
down_revision = "20261215_09"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("image_channels", sa.Column("cooldown_until", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_image_channels_cooldown_until", "image_channels", ["cooldown_until"])


def downgrade() -> None:
    op.drop_index("ix_image_channels_cooldown_until", table_name="image_channels")
    op.drop_column("image_channels", "cooldown_until")
