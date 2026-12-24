"""Save reusable column definitions in a workspace."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0030"
down_revision = "0029"


def upgrade():
    op.create_table(
        "column_groups",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "workspace_id",
            sa.Integer,
            sa.ForeignKey("workspaces.id"),
            nullable=False,
            server_default="1",
        ),
        sa.Column("name", sa.String, nullable=False),
        sa.Column("recipe", JSONB, nullable=False),
        sa.UniqueConstraint("workspace_id", "name"),
    )


def downgrade():
    op.drop_table("column_groups")
