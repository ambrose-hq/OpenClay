"""Bind Google subjects and store only digests of expiring sign-in links."""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"


def upgrade():
    op.add_column("users", sa.Column("google_subject", sa.String, unique=True))
    op.create_table(
        "sign_in_links",
        sa.Column("digest", sa.String(64), primary_key=True),
        sa.Column("email", sa.String, nullable=False, index=True),
        sa.Column("workspace_id", sa.Integer),
        sa.Column("inviter_id", sa.Integer),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.ForeignKeyConstraint(
            ["workspace_id", "inviter_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("(workspace_id IS NULL) = (inviter_id IS NULL)"),
    )


def downgrade():
    op.drop_table("sign_in_links")
    op.drop_column("users", "google_subject")
