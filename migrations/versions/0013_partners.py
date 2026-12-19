"""Client workspaces, shared recipes, and monthly spend reservations."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0013"
down_revision = "0012"


def owner():
    return sa.Column(
        "workspace_id",
        sa.Integer,
        sa.ForeignKey("workspaces.id"),
        nullable=False,
        server_default="1",
    )


def upgrade():
    op.execute(
        "DELETE FROM slack_deliveries WHERE next_attempt IS NULL AND attempts >= 5"
    )
    op.add_column(
        "workspaces", sa.Column("parent_id", sa.Integer, sa.ForeignKey("workspaces.id"))
    )
    op.create_index("ix_workspaces_parent_id", "workspaces", ["parent_id"])
    op.add_column("workspaces", sa.Column("monthly_cap", sa.Numeric(18, 8)))
    op.create_check_constraint(
        "client_cap",
        "workspaces",
        "(parent_id IS NULL) = (monthly_cap IS NULL) AND monthly_cap >= 0",
    )
    op.create_unique_constraint("client_parent", "workspaces", ["parent_id", "id"])
    op.create_table(
        "shared_recipes",
        owner(),
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("template", JSONB, nullable=False),
        sa.UniqueConstraint("workspace_id", "id"),
    )
    op.create_table(
        "client_recipes",
        owner(),
        sa.Column("recipe_id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, primary_key=True),
        sa.Column("params", JSONB, nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id", "recipe_id"],
            ["shared_recipes.workspace_id", "shared_recipes.id"],
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "client_id"], ["workspaces.parent_id", "workspaces.id"]
        ),
    )
    op.create_table(
        "usage_charges",
        owner(),
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("column_name", sa.String, nullable=False),
        sa.Column("provider", sa.String, nullable=False),
        sa.Column("job_id", sa.Integer),
        sa.Column("step", sa.String),
        sa.Column("amount", sa.Numeric(18, 8), nullable=False),
        sa.Column("pending", sa.Boolean, nullable=False),
        sa.UniqueConstraint("workspace_id", "job_id", "step"),
        sa.CheckConstraint("amount >= 0"),
    )
    op.create_index("ix_usage_month", "usage_charges", ["workspace_id", "occurred_at"])


def downgrade():
    op.drop_table("usage_charges")
    op.drop_table("client_recipes")
    op.drop_table("shared_recipes")
    op.drop_constraint("client_parent", "workspaces")
    op.drop_constraint("client_cap", "workspaces")
    op.drop_column("workspaces", "monthly_cap")
    op.drop_column("workspaces", "parent_id")
