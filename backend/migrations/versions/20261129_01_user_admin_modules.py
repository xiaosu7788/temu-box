"""用户后台管理权限

Revision ID: 20261129_01
Revises: 20261127_01
Create Date: 2026-11-29

给 users 增加 admin_modules（JSON 数组，存后台模块 key）：
- "[]" = 没有任何后台权限（默认值，普通用户行为不变，后台仍只属于 role=admin）
- ["inventory","categories"] = 只开放这几个后台页面
- ["*"] = 全部可下放的后台模块（不含 users/system）

注意语义与 modules 不同：这里**没有**「未配置走默认」的兜底，空就是没有权限，
否则一旦启用校验，所有普通用户都会突然拿到后台入口。
"""

import sqlalchemy as sa
from alembic import op

revision = "20261129_01"
down_revision = "20261127_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("admin_modules", sa.Text(), nullable=False, server_default="[]"),
    )


def downgrade() -> None:
    op.drop_column("users", "admin_modules")
