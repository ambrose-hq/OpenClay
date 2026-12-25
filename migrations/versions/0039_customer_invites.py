"""Companies invited by the people who run the server."""

import sqlalchemy as sa
from alembic import op

revision = "0039"
down_revision = "0038"


def upgrade():
    op.create_table(
        "customer_invites",
        sa.Column("email", sa.String, primary_key=True),
        sa.Column("company", sa.String, nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("joined_at", sa.DateTime(timezone=True)),
    )


def downgrade():
    op.drop_table("customer_invites")
