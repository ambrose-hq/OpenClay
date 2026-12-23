"""Single-use recipient invites and scheduler retry state."""

import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"


def upgrade():
    op.create_table(
        "share_invites",
        sa.Column(
            "workspace_id", sa.Integer, sa.ForeignKey("workspaces.id"), primary_key=True
        ),
        sa.Column("digest", sa.String(64), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.add_column(
        "schedules",
        sa.Column("retry_count", sa.Integer, nullable=False, server_default="0"),
    )


def downgrade():
    op.drop_column("schedules", "retry_count")
    op.drop_table("share_invites")
