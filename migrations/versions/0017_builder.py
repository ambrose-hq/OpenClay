"""Persist model proposal receipts independently of table creation."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0017"
down_revision = "0016"


def upgrade():
    op.create_table(
        "proposal_receipts",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.Integer,
            sa.ForeignKey("workspaces.id"),
            nullable=False,
            server_default="1",
        ),
        sa.Column("goal_hash", sa.String(64), nullable=False),
        sa.Column("test_mode", sa.Boolean, nullable=False),
        sa.Column("provider", sa.String, nullable=False),
        sa.Column("model", sa.String, nullable=False),
        sa.Column("cost", sa.Numeric(18, 8), nullable=False),
        sa.Column("status", sa.String, nullable=False),
        sa.Column("recipe", JSONB),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )


def downgrade():
    op.drop_table("proposal_receipts")
