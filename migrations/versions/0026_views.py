"""Store named table queries without copying row data."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0026"
down_revision = "0025"


def upgrade():
    op.create_table(
        "table_views",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "workspace_id",
            sa.Integer,
            sa.ForeignKey("workspaces.id"),
            nullable=False,
            server_default="1",
        ),
        sa.Column("table_id", sa.Integer, nullable=False),
        sa.Column("name", sa.String, nullable=False),
        sa.Column("query", JSONB, nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id", "table_id"],
            ["tables.workspace_id", "tables.id"],
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("table_id", "name"),
    )


def downgrade():
    op.drop_table("table_views")
