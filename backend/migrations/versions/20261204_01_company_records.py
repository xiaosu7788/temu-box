"""任务 / 活动 / 审计记录按公司隔离

Revision ID: 20261204_01
Revises: 20261203_01
Create Date: 2026-12-04

给三张记录表补 company_id：
- tasks / activity_jobs：后台任务列表按公司过滤，切公司后看不到别家公司的任务
- audit_logs：记录「哪家公司的人做的」，审计列表按公司过滤

既有记录按 owner/actor 的 `users.company_id` 回填；找不到用户的兜底为 NULL
（列表中只有管理员不带公司视角时才看得到，等于「历史数据」）。
"""

import sqlalchemy as sa
from alembic import op

revision = "20261204_01"
down_revision = "20261203_01"
branch_labels = None
depends_on = None


def _columns(connection, table: str) -> set:
    return {c["name"] for c in sa.inspect(connection).get_columns(table)}


def upgrade() -> None:
    connection = op.get_bind()

    if "company_id" not in _columns(connection, "tasks"):
        op.add_column("tasks", sa.Column("company_id", sa.Integer(), nullable=True))
        op.create_index("ix_tasks_company_id", "tasks", ["company_id"], unique=False)
        connection.execute(sa.text(
            "UPDATE tasks SET company_id = "
            "(SELECT u.company_id FROM users u WHERE u.id = tasks.owner_id) "
            "WHERE company_id IS NULL"
        ))

    if "company_id" not in _columns(connection, "activity_jobs"):
        op.add_column("activity_jobs", sa.Column("company_id", sa.Integer(), nullable=True))
        op.create_index("ix_activity_jobs_company_id", "activity_jobs", ["company_id"], unique=False)
        connection.execute(sa.text(
            "UPDATE activity_jobs SET company_id = "
            "(SELECT u.company_id FROM users u WHERE u.id = activity_jobs.owner_id) "
            "WHERE company_id IS NULL"
        ))

    if "company_id" not in _columns(connection, "audit_logs"):
        op.add_column("audit_logs", sa.Column("company_id", sa.Integer(), nullable=True))
        op.create_index("ix_audit_logs_company_id", "audit_logs", ["company_id"], unique=False)
        connection.execute(sa.text(
            "UPDATE audit_logs SET company_id = "
            "(SELECT u.company_id FROM users u WHERE u.id = audit_logs.actor_id) "
            "WHERE company_id IS NULL"
        ))


def downgrade() -> None:
    connection = op.get_bind()
    for table in ("audit_logs", "activity_jobs", "tasks"):
        if "company_id" in _columns(connection, table):
            op.drop_index(f"ix_{table}_company_id", table_name=table)
            op.drop_column(table, "company_id")
