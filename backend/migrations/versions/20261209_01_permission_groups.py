"""全局共享权限组快照

Revision ID: 20261209_01
Revises: 20261208_01
Create Date: 2026-12-09

管理员保存可复用权限快照；用户套用时复制，不建立实时绑定。
"""

import sqlalchemy as sa
from alembic import op

revision = "20261209_01"
down_revision = "20261208_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    if sa.inspect(connection).has_table("permission_groups"):
        return
    op.create_table(
        "permission_groups",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("description", sa.String(length=240), nullable=False, server_default=""),
        sa.Column("permissions_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("name", name="uq_permission_groups_name"),
    )


def downgrade() -> None:
    connection = op.get_bind()
    if sa.inspect(connection).has_table("permission_groups"):
        op.drop_table("permission_groups")