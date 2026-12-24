"""An opt-in run condition separate from the column recipe."""

import sqlalchemy as sa
from alembic import op

revision = "0034"
down_revision = "0033"


def upgrade():
    op.add_column("columns", sa.Column("run_if", sa.String(2000)))


def downgrade():
    op.drop_column("columns", "run_if")
