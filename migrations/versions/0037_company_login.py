"""Company login: a verified email domain and the company's own sign-in provider."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0037"
down_revision = "0036"


def upgrade():
    op.create_table(
        "company_logins",
        sa.Column(
            "workspace_id",
            sa.Integer,
            sa.ForeignKey("workspaces.id"),
            primary_key=True,
            autoincrement=False,
        ),
        sa.Column("domain", sa.String, nullable=False),
        sa.Column("proof", sa.String, nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True)),
        sa.Column("issuer", sa.String, nullable=False),
        sa.Column("client_id", sa.String, nullable=False),
        sa.Column("ciphertext", sa.LargeBinary, nullable=False),
        sa.Column("endpoints", JSONB, nullable=False),
        sa.Column("worked_at", sa.DateTime(timezone=True)),
        sa.Column("required", sa.Boolean, nullable=False, server_default="false"),
        sa.CheckConstraint(
            "NOT required OR (verified_at IS NOT NULL AND worked_at IS NOT NULL)",
            name="company_login_proven",
        ),
    )
    op.create_index(
        "company_logins_domain",
        "company_logins",
        ["domain"],
        unique=True,
        postgresql_where=sa.text("verified_at IS NOT NULL"),
    )
    op.create_table(
        "company_identities",
        sa.Column("workspace_id", sa.Integer, primary_key=True, autoincrement=False),
        sa.Column("issuer", sa.String, primary_key=True),
        sa.Column("subject", sa.String, primary_key=True),
        sa.Column("user_id", sa.Integer, nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("workspace_id", "issuer", "user_id"),
    )
    op.add_column(
        "access_keys",
        sa.Column("company", sa.Boolean, nullable=False, server_default="false"),
    )


def downgrade():
    # A company session may only open its own workspace, which older code cannot tell.
    op.execute("DELETE FROM access_keys WHERE company")
    op.drop_column("access_keys", "company")
    op.drop_table("company_identities")
    op.drop_table("company_logins")
