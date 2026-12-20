"""Persist workspace events with the transaction that caused them."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0011"
down_revision = "0010"


def upgrade():
    op.create_table(
        "events",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "workspace_id", sa.Integer, sa.ForeignKey("workspaces.id"), nullable=False
        ),
        sa.Column("type", sa.String, nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("type IN ('run.finished','run.paused','alert.raised')"),
        sa.CheckConstraint("jsonb_typeof(payload) = 'object'"),
    )
    op.create_index("ix_events_workspace_id", "events", ["workspace_id", "id"])


def downgrade():
    op.drop_table("events")
