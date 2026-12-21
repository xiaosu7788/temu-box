import sqlalchemy as sa

from app.database import _safe_add_column_sql


def test_safe_add_column_quotes_text_and_json_defaults():
    column = sa.Column(
        "render_json",
        sa.Text(),
        nullable=False,
        server_default="{}",
    )
    ddl = _safe_add_column_sql("image_ecom_slots", column)
    assert ddl == "ALTER TABLE image_ecom_slots ADD COLUMN render_json TEXT DEFAULT '{}' NOT NULL"
