"""Mailboxes, queued emails and opt-outs."""

import sqlalchemy as sa
from alembic import op

revision = "0024"
down_revision = "0023"


def owned():
    return [
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "workspace_id",
            sa.Integer,
            sa.ForeignKey("workspaces.id"),
            nullable=False,
            server_default="1",
        ),
    ]


def moment(name, **options):
    return sa.Column(name, sa.DateTime(timezone=True), **options)


def upgrade():
    now = {"nullable": False, "server_default": sa.func.now()}
    op.create_table(
        "mailboxes",
        *owned(),
        sa.Column("host", sa.String, nullable=False),
        sa.Column("port", sa.Integer, nullable=False),
        sa.Column("username", sa.String, nullable=False),
        sa.Column("ciphertext", sa.LargeBinary, nullable=False),
        sa.Column("from_address", sa.String, nullable=False),
        sa.Column("from_name", sa.String, nullable=False),
        sa.Column("postal_address", sa.String, nullable=False),
        sa.Column("daily_limit", sa.Integer, nullable=False),
        moment("next_send", **now),
        sa.Column("error", sa.String),
        sa.UniqueConstraint("workspace_id"),
        sa.CheckConstraint("port IN (465, 587)"),
        sa.CheckConstraint("daily_limit BETWEEN 1 AND 200"),
    )
    op.create_table(
        "emails",
        *owned(),
        # Intentionally no FK. Deleting a table must not reset the daily limit.
        sa.Column("table_id", sa.Integer, nullable=False),
        sa.Column("row_id", sa.Integer, nullable=False),
        sa.Column("message_hash", sa.String(64), nullable=False),
        sa.Column("test_mode", sa.Boolean, nullable=False),
        sa.Column("address", sa.String, nullable=False),
        sa.Column("subject", sa.String, nullable=False),
        sa.Column("body", sa.String, nullable=False),
        sa.Column("unsubscribe_url", sa.String, nullable=False),
        sa.Column("status", sa.String, nullable=False),
        sa.Column("reason", sa.String),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        moment("created_at", **now),
        moment("next_attempt", **now),
        moment("attempted_at"),
        sa.CheckConstraint(
            "status IN ('queued','sending','sent','unknown','failed','cancelled')"
        ),
        sa.CheckConstraint("NOT test_mode OR status = 'sent'"),
    )
    op.create_index("ix_emails_table", "emails", ["workspace_id", "table_id", "id"])
    op.create_index("ix_emails_attempted", "emails", ["workspace_id", "attempted_at"])
    op.create_index(
        "ix_emails_pending",
        "emails",
        ["workspace_id", "status", "next_attempt"],
        postgresql_where=sa.text("status IN ('queued','sending')"),
    )
    op.create_index(
        "ix_emails_once",
        "emails",
        ["workspace_id", "table_id", "message_hash", "address", "test_mode"],
        unique=True,
        postgresql_where=sa.text("status NOT IN ('failed','cancelled')"),
    )
    op.create_table(
        "email_opt_outs",
        *owned(),
        sa.Column("address", sa.String, nullable=False),
        sa.Column("source", sa.String, nullable=False),
        moment("created_at", **now),
        sa.UniqueConstraint("workspace_id", "address"),
        sa.CheckConstraint("source IN ('unsubscribed','added')"),
    )


def downgrade():
    op.drop_table("email_opt_outs")
    op.drop_table("emails")
    op.drop_table("mailboxes")
