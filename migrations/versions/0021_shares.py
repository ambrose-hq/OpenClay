"""Owner consent and read-only research snapshots."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0021"
down_revision = "0020"


def upgrade():
    op.create_table(
        "account_shares",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "workspace_id",
            sa.Integer,
            sa.ForeignKey("workspaces.id"),
            nullable=False,
            server_default="1",
        ),
        sa.Column(
            "target_workspace_id",
            sa.Integer,
            sa.ForeignKey("workspaces.id"),
            nullable=False,
            index=True,
        ),
        sa.Column("table_id", sa.Integer),
        sa.Column("granted_by", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "granted_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("accepted_by", sa.Integer, sa.ForeignKey("users.id")),
        sa.Column("accepted_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_by", sa.Integer, sa.ForeignKey("users.id")),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("accounts", JSONB, nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id", "table_id"], ["tables.workspace_id", "tables.id"]
        ),
        sa.CheckConstraint("workspace_id <> target_workspace_id"),
        sa.CheckConstraint("revoked_at IS NULL OR accounts = '[]'::jsonb"),
    )


def downgrade():
    op.drop_table("account_shares")
