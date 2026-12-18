"""Register MCP clients and bind rotating grants to one membership and resource."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0010"
down_revision = "0009"


def upgrade():
    op.create_table(
        "oauth_clients",
        sa.Column("id", sa.String, primary_key=True),
        sa.Column("name", sa.String, nullable=False),
        sa.Column("redirects", JSONB, nullable=False),
        sa.Column("method", sa.String, nullable=False),
        sa.Column("secret_digest", sa.String),
        sa.Column("refresh", sa.Boolean, nullable=False),
    )
    op.create_table(
        "oauth_grants",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("workspace_id", sa.Integer, nullable=False),
        sa.Column("user_id", sa.Integer, nullable=False),
        sa.Column(
            "client_id", sa.String, sa.ForeignKey("oauth_clients.id"), nullable=False
        ),
        sa.Column("redirect_uri", sa.String, nullable=False),
        sa.Column("resource", sa.String, nullable=False),
        sa.Column("state", sa.String),
        sa.Column("challenge", sa.String, nullable=False),
        sa.Column("session_digest", sa.String, nullable=False),
        sa.Column("consent_digest", sa.String, unique=True),
        sa.Column("code_digest", sa.String, unique=True),
        sa.Column("access_digest", sa.String, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("access_expires_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("workspace_id", "id"),
    )
    op.create_table(
        "oauth_refresh",
        sa.Column("digest", sa.String, primary_key=True),
        sa.Column("workspace_id", sa.Integer, nullable=False),
        sa.Column("grant_id", sa.Integer, nullable=False, index=True),
        sa.Column("used", sa.Boolean, nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id", "grant_id"],
            ["oauth_grants.workspace_id", "oauth_grants.id"],
            ondelete="CASCADE",
        ),
    )


def downgrade():
    op.drop_table("oauth_refresh")
    op.drop_table("oauth_grants")
    op.drop_table("oauth_clients")
