"""Write-only row intake and opt-in automatic runs."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0033"
down_revision = "0032"


def upgrade():
    op.add_column("tables", sa.Column("incoming_hash", sa.String(64)))
    op.add_column("tables", sa.Column("incoming_mapping", JSONB))
    op.add_column("tables", sa.Column("auto_settings", JSONB))
    op.add_column(
        "rows",
        sa.Column("auto_pending", sa.Boolean(), nullable=False, server_default="false"),
    )
    op.create_index(
        "ix_rows_auto_pending",
        "rows",
        ["table_id", "id"],
        postgresql_where=sa.text("auto_pending"),
    )
    op.add_column("usage_charges", sa.Column("auto_table_id", sa.Integer()))
    op.create_table(
        "incoming_receipts",
        sa.Column(
            "workspace_id",
            sa.Integer,
            sa.ForeignKey("workspaces.id"),
            nullable=False,
            server_default="1",
        ),
        sa.Column("table_id", sa.Integer, primary_key=True, autoincrement=False),
        sa.Column("nonce", sa.String(64), primary_key=True),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "table_id"],
            ["tables.workspace_id", "tables.id"],
            ondelete="CASCADE",
        ),
    )
    op.execute("""
    CREATE FUNCTION mark_new_row() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        NEW.auto_pending := EXISTS (
          SELECT FROM tables WHERE id = NEW.table_id AND auto_settings IS NOT NULL
        );
        RETURN NEW;
    END $$""")
    op.execute(
        "CREATE TRIGGER mark_new BEFORE INSERT ON rows FOR EACH ROW EXECUTE FUNCTION mark_new_row()"
    )


def downgrade():
    op.execute("DROP TRIGGER mark_new ON rows")
    op.execute("DROP FUNCTION mark_new_row()")
    op.drop_table("incoming_receipts")
    op.drop_column("usage_charges", "auto_table_id")
    op.drop_column("rows", "auto_pending")
    op.drop_column("tables", "auto_settings")
    op.drop_column("tables", "incoming_mapping")
    op.drop_column("tables", "incoming_hash")
