"""Workspace credentials and opt-in notification queue."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0012"
down_revision = "0011"


def upgrade():
    op.create_table(
        "integrations",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "workspace_id", sa.Integer, sa.ForeignKey("workspaces.id"), nullable=False
        ),
        sa.Column("provider", sa.String, nullable=False),
        sa.Column("ciphertext", sa.LargeBinary, nullable=False),
        sa.Column("suffix", sa.String(4), nullable=False),
        sa.Column("events", JSONB, nullable=False),
        sa.UniqueConstraint("workspace_id", "provider"),
        sa.UniqueConstraint("workspace_id", "id"),
        sa.CheckConstraint("provider IN ('hubspot','salesforce','slack')"),
    )
    op.create_table(
        "slack_deliveries",
        sa.Column(
            "event_id",
            sa.Integer,
            sa.ForeignKey("events.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "workspace_id", sa.Integer, sa.ForeignKey("workspaces.id"), nullable=False
        ),
        sa.Column("integration_id", sa.Integer, nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column(
            "next_attempt",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            index=True,
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "integration_id"],
            ["integrations.workspace_id", "integrations.id"],
            ondelete="CASCADE",
        ),
    )
    # Capture subscriptions at event creation, even for producers outside the worker.
    op.execute("""
        CREATE FUNCTION queue_slack() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO slack_deliveries (event_id, workspace_id, integration_id)
            SELECT NEW.id, NEW.workspace_id, id FROM integrations
            WHERE workspace_id = NEW.workspace_id AND provider = 'slack'
              AND events ? NEW.type FOR KEY SHARE;
            RETURN NEW;
        END $$""")
    op.execute("""CREATE TRIGGER queue_slack_delivery AFTER INSERT ON events
        FOR EACH ROW EXECUTE FUNCTION queue_slack()""")


def downgrade():
    op.execute("DROP TRIGGER queue_slack_delivery ON events")
    op.execute("DROP FUNCTION queue_slack()")
    op.drop_table("slack_deliveries")
    op.drop_table("integrations")
