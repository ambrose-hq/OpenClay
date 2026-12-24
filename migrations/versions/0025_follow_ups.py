"""Follow-up emails that wait for the one before and stop on a reply."""

import sqlalchemy as sa
from alembic import op

revision = "0025"
down_revision = "0024"


def upgrade():
    op.add_column("mailboxes", sa.Column("imap_host", sa.String))
    op.execute(
        "UPDATE mailboxes SET imap_host='imap.gmail.com' WHERE host='smtp.gmail.com'"
    )
    op.add_column("emails", sa.Column("thread_id", sa.Integer))
    op.add_column(
        "emails", sa.Column("step", sa.Integer, nullable=False, server_default="0")
    )
    op.add_column("emails", sa.Column("wait_days", sa.Integer))
    op.add_column("emails", sa.Column("message_id", sa.String))
    # A follow-up has no time until the email before it is sent.
    op.alter_column("emails", "next_attempt", nullable=True)
    op.create_index(
        "ix_emails_thread",
        "emails",
        ["workspace_id", "thread_id", "step"],
        postgresql_where=sa.text("thread_id IS NOT NULL"),
    )


def downgrade():
    op.execute(
        "UPDATE emails SET status='cancelled', reason='Cancelled', next_attempt=now()"
        " WHERE next_attempt IS NULL AND status='queued'"
    )
    op.execute("UPDATE emails SET next_attempt=now() WHERE next_attempt IS NULL")
    op.drop_index("ix_emails_thread", "emails")
    op.alter_column("emails", "next_attempt", nullable=False)
    for name in ("message_id", "wait_days", "step", "thread_id"):
        op.drop_column("emails", name)
    op.drop_column("mailboxes", "imap_host")
