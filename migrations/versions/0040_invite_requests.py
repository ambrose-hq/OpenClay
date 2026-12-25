"""People who asked for an invitation on the website."""

import sqlalchemy as sa
from alembic import op

revision = "0040"
down_revision = "0039"


def upgrade():
    op.create_table(
        "invite_requests",
        sa.Column("email", sa.String, primary_key=True),
        sa.Column("wants", sa.String, nullable=False),
        sa.Column("asked_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.drop_table("invite_requests")
