"""Persist per-segment rules, result provenance and cell failure reasons."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0007"
down_revision = "0006"


def upgrade():
    op.add_column(
        "columns",
        sa.Column("segment_rules", JSONB, nullable=False, server_default="[]"),
    )
    op.add_column("cell_runs", sa.Column("segment", sa.String()))
    op.add_column("jobs", sa.Column("reason", sa.String()))


def downgrade():
    op.drop_column("jobs", "reason")
    op.drop_column("cell_runs", "segment")
    op.drop_column("columns", "segment_rules")
