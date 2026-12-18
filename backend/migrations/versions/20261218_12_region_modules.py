"""为区域增加业务范围：订单计算与批量活动。"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261218_12"
down_revision = "20261215_11"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "regions",
        sa.Column(
            "enabled_modules_json",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'[\"orders\",\"activities\"]'"),
        ),
    )


def downgrade() -> None:
    op.drop_column("regions", "enabled_modules_json")
