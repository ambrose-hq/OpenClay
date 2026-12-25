"""Bounded table snapshots with independently deletable batches."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0035"
down_revision = "0034"


def workspace():
    return sa.Column(
        "workspace_id",
        sa.Integer,
        sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )


def upgrade():
    op.create_table(
        "table_versions",
        workspace(),
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("table_id", sa.Integer, nullable=False),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column("actor", sa.String(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("definition", JSONB, nullable=False),
        sa.UniqueConstraint("workspace_id", "id"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "table_id"],
            ["tables.workspace_id", "tables.id"],
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_versions_table", "table_versions", ["table_id", "id"])
    op.create_table(
        "version_parts",
        workspace(),
        sa.Column("version_id", sa.Integer, primary_key=True, autoincrement=False),
        sa.Column("part", sa.Integer, primary_key=True, autoincrement=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id", "version_id"],
            ["table_versions.workspace_id", "table_versions.id"],
            ondelete="CASCADE",
        ),
    )


def downgrade():
    op.drop_table("version_parts")
    op.drop_table("table_versions")
