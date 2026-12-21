"""新增电商套图项目与槽位表。"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261218_13"
down_revision = "20261218_12"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "image_ecom_projects",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("request_key", sa.String(160), server_default="", nullable=False),
        sa.Column("title", sa.String(160), nullable=False),
        sa.Column("platform", sa.String(40), server_default="", nullable=False),
        sa.Column("category", sa.String(80), server_default="", nullable=False),
        sa.Column("product_name", sa.String(160), nullable=False),
        sa.Column("product_json", sa.Text(), server_default="{}", nullable=False),
        sa.Column("style_lock_json", sa.Text(), server_default="{}", nullable=False),
        sa.Column("style_lock_hash", sa.String(64), server_default="", nullable=False),
        sa.Column("package_key", sa.String(64), server_default="", nullable=False),
        sa.Column("params_json", sa.Text(), server_default="{}", nullable=False),
        sa.Column("status", sa.String(24), server_default="creating", nullable=False),
        sa.Column("batch_id", sa.String(64), nullable=True),
        sa.Column("last_error", sa.String(500), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_image_ecom_projects_owner_id", "image_ecom_projects", ["owner_id"])
    op.create_index("ix_image_ecom_projects_request_key", "image_ecom_projects", ["request_key"])
    op.create_index("ix_image_ecom_projects_status", "image_ecom_projects", ["status"])
    op.create_index("ix_image_ecom_projects_batch_id", "image_ecom_projects", ["batch_id"])
    op.create_index("ix_image_ecom_projects_created_at", "image_ecom_projects", ["created_at"])
    op.create_index("ix_image_ecom_projects_updated_at", "image_ecom_projects", ["updated_at"])

    op.create_table(
        "image_ecom_slots",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("project_id", sa.String(64), nullable=False),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("slot_key", sa.String(80), nullable=False),
        sa.Column("section", sa.String(24), server_default="hero", nullable=False),
        sa.Column("order_index", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(160), nullable=False),
        sa.Column("template_id", sa.String(80), nullable=False),
        sa.Column("template_name", sa.String(160), nullable=False),
        sa.Column("template_version", sa.String(32), server_default="", nullable=False),
        sa.Column("variant", sa.String(80), server_default="", nullable=False),
        sa.Column("size", sa.String(32), server_default="1:1", nullable=False),
        sa.Column("candidate_count", sa.Integer(), server_default="1", nullable=False),
        sa.Column("use_reference", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("compiled_prompt", sa.Text(), nullable=False),
        sa.Column("negative_prompt", sa.Text(), server_default="", nullable=False),
        sa.Column("job_id", sa.String(64), nullable=True),
        sa.Column("selected_asset_id", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("project_id", "slot_key", name="uq_image_ecom_slot_project_key"),
    )
    op.create_index("ix_image_ecom_slots_project_id", "image_ecom_slots", ["project_id"])
    op.create_index("ix_image_ecom_slots_owner_id", "image_ecom_slots", ["owner_id"])
    op.create_index("ix_image_ecom_slots_job_id", "image_ecom_slots", ["job_id"])


def downgrade() -> None:
    for name in (
        "ix_image_ecom_slots_job_id",
        "ix_image_ecom_slots_owner_id",
        "ix_image_ecom_slots_project_id",
    ):
        op.drop_index(name, table_name="image_ecom_slots")
    op.drop_table("image_ecom_slots")
    for name in (
        "ix_image_ecom_projects_updated_at",
        "ix_image_ecom_projects_created_at",
        "ix_image_ecom_projects_batch_id",
        "ix_image_ecom_projects_status",
        "ix_image_ecom_projects_request_key",
        "ix_image_ecom_projects_owner_id",
    ):
        op.drop_index(name, table_name="image_ecom_projects")
    op.drop_table("image_ecom_projects")
