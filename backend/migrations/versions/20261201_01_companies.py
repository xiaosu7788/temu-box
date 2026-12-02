"""公司分组（数据域）

Revision ID: 20261201_01
Revises: 20261129_01
Create Date: 2026-12-01

新增 companies 表与 users.company_id：

- 公司是「数据域」：用户绑定公司后只能访问该公司的业务数据。
- 升级时创建默认公司（code=default），并把所有既有用户归到它——
  只有一家公司时「只看本公司数据」恒成立，业务表现与升级前完全一致。
- 本迁移只做「公司 + 用户归属」，品类/区域/库存等业务表的 company_id 在后续迁移接入。
"""

import sqlalchemy as sa
from alembic import op

revision = "20261201_01"
down_revision = "20261129_01"
branch_labels = None
depends_on = None

DEFAULT_COMPANY_CODE = "default"
DEFAULT_COMPANY_NAME = "默认公司"


def upgrade() -> None:
    op.create_table(
        "companies",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True, nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="active"),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_companies_code", "companies", ["code"], unique=True)

    op.add_column("users", sa.Column("company_id", sa.Integer(), nullable=True))
    op.create_index("ix_users_company_id", "users", ["company_id"], unique=False)

    # 默认公司 + 回填：老用户全部归到默认公司（单公司时等同于不隔离）
    connection = op.get_bind()
    existing = connection.execute(
        sa.text("SELECT id FROM companies WHERE code = :code"), {"code": DEFAULT_COMPANY_CODE}
    ).fetchone()
    if existing is None:
        connection.execute(
            sa.text(
                "INSERT INTO companies (code, name, status, note) "
                "VALUES (:code, :name, 'active', '升级时自动创建')"
            ),
            {"code": DEFAULT_COMPANY_CODE, "name": DEFAULT_COMPANY_NAME},
        )
        existing = connection.execute(
            sa.text("SELECT id FROM companies WHERE code = :code"), {"code": DEFAULT_COMPANY_CODE}
        ).fetchone()
    connection.execute(
        sa.text("UPDATE users SET company_id = :company_id WHERE company_id IS NULL"),
        {"company_id": existing[0]},
    )


def downgrade() -> None:
    op.drop_index("ix_users_company_id", table_name="users")
    op.drop_column("users", "company_id")
    op.drop_index("ix_companies_code", table_name="companies")
    op.drop_table("companies")
