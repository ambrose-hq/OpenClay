"""Defer input edits to active tables and expose automatic-run configuration failures."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0033a"
down_revision = "0033"


def upgrade():
    op.add_column("rows", sa.Column("pending_inputs", JSONB))
    op.create_index(
        "ix_rows_pending_inputs",
        "rows",
        ["table_id"],
        postgresql_where=sa.text("pending_inputs IS NOT NULL"),
    )
    op.add_column("tables", sa.Column("auto_error", sa.String()))


def downgrade():
    op.drop_column("tables", "auto_error")
    op.drop_column("rows", "pending_inputs")
