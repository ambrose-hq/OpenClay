"""Workspace-scoped table refresh schedules."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0016"
down_revision = "0015"


def upgrade():
    op.create_table(
        "schedules",
        sa.Column("table_id", sa.Integer, primary_key=True, autoincrement=False),
        sa.Column(
            "workspace_id",
            sa.Integer,
            sa.ForeignKey("workspaces.id"),
            nullable=False,
            server_default="1",
        ),
        sa.Column("next_run", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("settings", JSONB, nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id", "table_id"],
            ["tables.workspace_id", "tables.id"],
            ondelete="CASCADE",
        ),
    )


def downgrade():
    op.drop_table("schedules")
