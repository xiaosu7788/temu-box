"""同步 region_configs 主键序列，修复历史重建表后的主键冲突。

Revision ID: 20261225_01
Revises: 20261222_01
Create Date: 2026-12-25
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20261225_01"
down_revision = "20261222_01"
branch_labels = None
depends_on = None


def _sync_region_config_sequence(connection) -> None:
    if connection.dialect.name != "postgresql":
        return
    sequence_name = connection.execute(
        sa.text("SELECT pg_get_serial_sequence('region_configs', 'id')")
    ).scalar()
    if not sequence_name:
        return
    connection.execute(
        sa.text(
            "SELECT setval("
            "CAST(:sequence_name AS regclass), "
            "GREATEST(COALESCE((SELECT MAX(id) FROM region_configs), 1), 1), "
            "EXISTS (SELECT 1 FROM region_configs)"
            ")"
        ),
        {"sequence_name": sequence_name},
    )


def upgrade() -> None:
    _sync_region_config_sequence(op.get_bind())


def downgrade() -> None:
    pass
