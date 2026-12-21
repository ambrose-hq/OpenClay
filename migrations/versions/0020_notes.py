"""Explicit workspace notes by canonical company domain."""

import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"


def upgrade():
    op.create_table(
        "account_notes",
        sa.Column(
            "workspace_id", sa.Integer, sa.ForeignKey("workspaces.id"), primary_key=True
        ),
        sa.Column("domain", sa.String, primary_key=True),
        sa.Column("text", sa.String, nullable=False),
    )


def downgrade():
    op.drop_table("account_notes")
