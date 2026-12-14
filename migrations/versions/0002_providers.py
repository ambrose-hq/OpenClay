"""Encrypted credentials and provider cache accounting."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade():
    op.create_table(
        "provider_keys",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("provider", sa.String, nullable=False, unique=True),
        sa.Column("ciphertext", sa.LargeBinary, nullable=False),
    )
    op.add_column(
        "response_cache",
        sa.Column("hits", sa.Integer, nullable=False, server_default="0"),
    )
    op.add_column("response_cache", sa.Column("provider", sa.String))


def downgrade():
    op.drop_column("response_cache", "provider")
    op.drop_column("response_cache", "hits")
    op.drop_table("provider_keys")
