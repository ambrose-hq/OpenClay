"""Retain the explanation on each immutable answer."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0018"
down_revision = "0017"


def upgrade():
    op.add_column("cell_runs", sa.Column("change", JSONB))


def downgrade():
    op.drop_column("cell_runs", "change")
