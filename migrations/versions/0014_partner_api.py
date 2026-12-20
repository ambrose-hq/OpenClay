"""Persist write retries, sandbox settings and webhook subscriptions."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0014"
down_revision = "0013"


def owner():
    return sa.Column(
        "workspace_id",
        sa.Integer,
        sa.ForeignKey("workspaces.id"),
        nullable=False,
        server_default="1",
    )


def slack_trigger(condition):
    op.execute(f"""
        CREATE OR REPLACE FUNCTION queue_slack() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO slack_deliveries (event_id, workspace_id, integration_id)
            SELECT NEW.id, NEW.workspace_id, id FROM integrations
            WHERE workspace_id = NEW.workspace_id AND provider = 'slack'
              AND events ? NEW.type {condition} FOR KEY SHARE;
            RETURN NEW;
        END $$""")


def upgrade():
    op.add_column(
        "workspaces",
        sa.Column("test_mode", sa.Boolean, nullable=False, server_default="false"),
    )
    slack_trigger(
        "AND NOT (SELECT test_mode FROM workspaces WHERE id=NEW.workspace_id)"
    )
    op.create_table(
        "write_requests",
        owner(),
        sa.Column(
            "key_id",
            sa.Integer,
            sa.ForeignKey("access_keys.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("nonce", sa.String(64), primary_key=True),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
            index=True,
        ),
        sa.Column("response", sa.LargeBinary),
    )
    op.create_table(
        "webhooks",
        owner(),
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("url", sa.String, nullable=False),
        sa.Column("events", JSONB, nullable=False),
        sa.Column("ciphertext", sa.LargeBinary, nullable=False),
        sa.UniqueConstraint("workspace_id", "id"),
        sa.UniqueConstraint("workspace_id", "url"),
    )
    op.create_unique_constraint("event_workspace", "events", ["workspace_id", "id"])
    op.create_table(
        "webhook_deliveries",
        owner(),
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("event_id", sa.Integer, nullable=False),
        sa.Column("endpoint_id", sa.Integer, nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column(
            "next_attempt",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            index=True,
        ),
        sa.Column("status_code", sa.Integer),
        sa.Column("history", JSONB, nullable=False, server_default="[]"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "endpoint_id"],
            ["webhooks.workspace_id", "webhooks.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "event_id"], ["events.workspace_id", "events.id"]
        ),
    )
    op.execute("""
        CREATE FUNCTION queue_webhooks() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO webhook_deliveries (event_id, workspace_id, endpoint_id)
            SELECT NEW.id, NEW.workspace_id, id FROM webhooks
            WHERE workspace_id = NEW.workspace_id AND events ? NEW.type FOR KEY SHARE;
            RETURN NEW;
        END $$""")
    op.execute(
        "CREATE TRIGGER enqueue_webhooks AFTER INSERT ON events FOR EACH ROW EXECUTE FUNCTION queue_webhooks()"
    )


def downgrade():
    op.execute("DROP TRIGGER enqueue_webhooks ON events")
    op.execute("DROP FUNCTION queue_webhooks()")
    op.drop_table("webhook_deliveries")
    op.drop_constraint("event_workspace", "events")
    op.drop_table("webhooks")
    op.drop_table("write_requests")
    slack_trigger("")
    op.drop_column("workspaces", "test_mode")
