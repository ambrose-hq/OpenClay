"""Several mailboxes per workspace, and results for each batch of emails."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0036"
down_revision = "0035a"


def moment(name, **options):
    return sa.Column(name, sa.DateTime(timezone=True), **options)


def upgrade():
    now = {"nullable": False, "server_default": sa.func.now()}
    op.drop_constraint("mailboxes_workspace_id_key", "mailboxes")
    op.create_unique_constraint(
        "mailboxes_from_address_key", "mailboxes", ["workspace_id", "from_address"]
    )
    op.add_column("mailboxes", moment("next_check", **now))
    op.add_column("mailboxes", moment("checked_at"))
    op.create_table(
        "campaigns",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "workspace_id",
            sa.Integer,
            sa.ForeignKey("workspaces.id"),
            nullable=False,
            server_default="1",
        ),
        sa.Column("table_id", sa.Integer, nullable=False),
        sa.Column("test_mode", sa.Boolean, nullable=False),
        sa.Column("versions", JSONB, nullable=False),
        moment("created_at", **now),
    )
    op.create_index(
        "ix_campaigns_table", "campaigns", ["workspace_id", "table_id", "id"]
    )
    # A workspace had one mailbox until now. Its address carries over the daily limit.
    op.add_column("emails", sa.Column("from_address", sa.String))
    op.execute(
        "UPDATE emails SET from_address = COALESCE((SELECT from_address FROM mailboxes"
        " WHERE mailboxes.workspace_id = emails.workspace_id), '')"
    )
    op.alter_column("emails", "from_address", nullable=False)
    op.add_column("emails", sa.Column("campaign_id", sa.Integer))
    op.add_column("emails", sa.Column("version", sa.String))
    for name in ("replied_at", "bounced_at", "unsubscribed_at"):
        op.add_column("emails", moment(name))
    op.create_index(
        "ix_emails_campaign",
        "emails",
        ["workspace_id", "campaign_id"],
        postgresql_where=sa.text("campaign_id IS NOT NULL"),
    )


def downgrade():
    op.drop_index("ix_emails_campaign", "emails")
    for name in (
        "unsubscribed_at",
        "bounced_at",
        "replied_at",
        "version",
        "campaign_id",
        "from_address",
    ):
        op.drop_column("emails", name)
    op.drop_table("campaigns")
    op.drop_column("mailboxes", "checked_at")
    op.drop_column("mailboxes", "next_check")
    # Only the first mailbox fits again. The others have to be connected later.
    op.execute(
        "UPDATE emails SET status='cancelled', reason='The mailbox was disconnected'"
        " WHERE status='queued' AND workspace_id IN"
        " (SELECT workspace_id FROM mailboxes GROUP BY workspace_id HAVING count(*) > 1)"
    )
    op.execute(
        "DELETE FROM mailboxes a USING mailboxes b"
        " WHERE a.workspace_id = b.workspace_id AND a.id > b.id"
    )
    op.drop_constraint("mailboxes_from_address_key", "mailboxes")
    op.create_unique_constraint(
        "mailboxes_workspace_id_key", "mailboxes", ["workspace_id"]
    )
