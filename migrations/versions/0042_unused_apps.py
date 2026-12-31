"""Forget apps that registered to connect but were never allowed."""

import sqlalchemy as sa
from alembic import op

revision = "0042"
down_revision = "0041"


def upgrade():
    # The apps already registered may be in use, so they stay.
    op.add_column(
        "oauth_clients", sa.Column("unused_until", sa.DateTime(timezone=True))
    )
    op.create_index(
        "ix_oauth_clients_unused_until", "oauth_clients", ["unused_until"]
    )


def downgrade():
    op.drop_index("ix_oauth_clients_unused_until", "oauth_clients")
    op.drop_column("oauth_clients", "unused_until")
