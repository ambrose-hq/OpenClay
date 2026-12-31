"""Let a mailbox offer opting out by replying "stop" instead of a link."""

import sqlalchemy as sa
from alembic import op

revision = "0043"
down_revision = "0042"


def upgrade():
    op.add_column(
        "mailboxes",
        sa.Column("opt_out", sa.String, nullable=False, server_default="link"),
    )
    op.create_check_constraint(
        "mailboxes_opt_out_check",
        "mailboxes",
        "opt_out = 'link' OR (opt_out = 'reply' AND imap_host IS NOT NULL)",
    )


def downgrade():
    op.drop_column("mailboxes", "opt_out")
