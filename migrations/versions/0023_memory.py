"""Start empty. Previous evidence does not pin all question parameters."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0023"
down_revision = "0022"


def upgrade():
    op.create_table(
        "company_facts",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "workspace_id",
            sa.Integer,
            sa.ForeignKey("workspaces.id"),
            nullable=False,
            server_default="1",
        ),
        sa.Column("domain", sa.String, nullable=False),
        sa.Column("question_hash", sa.String(64), nullable=False),
        sa.Column("fact_key", sa.String, nullable=False),
        sa.Column("value_type", sa.String, nullable=False),
        sa.Column("value", JSONB, nullable=False),
        sa.Column("source_url", sa.String, nullable=False),
        sa.Column("quote", sa.String, nullable=False),
        sa.Column("provider", sa.String, nullable=False),
        sa.Column("model", sa.String),
        sa.Column("verification", JSONB),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cost", sa.Numeric(18, 8), nullable=False),
        sa.Column("test_mode", sa.Boolean, nullable=False),
        sa.Column("kind", sa.String, nullable=False),
        sa.Column("correction_id", sa.Integer, unique=True),
        sa.CheckConstraint(
            "(kind='researched' AND correction_id IS NULL) OR (kind='corrected' AND correction_id IS NOT NULL)"
        ),
        sa.CheckConstraint("cost>=0"),
    )
    op.create_index(
        "ix_company_question",
        "company_facts",
        ["workspace_id", "domain", "question_hash", "fetched_at"],
    )
    op.execute(
        "CREATE TRIGGER immutable BEFORE UPDATE OR TRUNCATE ON company_facts FOR EACH STATEMENT EXECUTE FUNCTION reject_history_change()"
    )
    # Intentionally no FK. Forgetting memory must not destroy immutable evidence.
    op.add_column("evidence", sa.Column("company_fact_id", sa.Integer))
    op.add_column(
        "evidence",
        sa.Column("from_memory", sa.Boolean, nullable=False, server_default="false"),
    )


def downgrade():
    op.drop_column("evidence", "from_memory")
    op.drop_column("evidence", "company_fact_id")
    op.drop_table("company_facts")
