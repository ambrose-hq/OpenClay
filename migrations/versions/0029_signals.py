"""Deduplicate signal notifications in the producer transaction."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0029"
down_revision = "0028"


def upgrade():
    op.add_column("events", sa.Column("signal_key", sa.String(64)))
    op.add_column("events", sa.Column("signal_source", JSONB))
    op.create_unique_constraint(
        "uq_workspace_signal", "events", ["workspace_id", "signal_key"]
    )


def downgrade():
    op.drop_constraint("uq_workspace_signal", "events", type_="unique")
    op.drop_column("events", "signal_source")
    op.drop_column("events", "signal_key")
