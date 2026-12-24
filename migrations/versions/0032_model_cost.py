"""Attribute future response costs to the actual model."""

import sqlalchemy as sa
from alembic import op

revision = "0032"
down_revision = "0031"


def upgrade():
    op.add_column("response_cache", sa.Column("model", sa.String(), nullable=True))


def downgrade():
    op.drop_column("response_cache", "model")
