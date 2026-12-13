"""initial storage

Revision ID: 0001
Revises:
Create Date: 2026-12-12 20:17:08.589630

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "recipe_versions",
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("spec", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint("content_hash"),
    )
    op.create_table(
        "response_cache",
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("response", sa.LargeBinary(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cost", sa.Numeric(precision=18, scale=8), nullable=False),
        sa.Column("ttl_seconds", sa.Integer(), nullable=False),
        sa.CheckConstraint("ttl_seconds >= 0 AND cost >= 0"),
        sa.PrimaryKeyConstraint("request_hash"),
    )
    op.create_table(
        "tables",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("row_key_field", sa.String(), nullable=False),
        sa.Column("key_type", sa.String(), nullable=False),
        sa.Column(
            "input_fields", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.CheckConstraint("key_type IN ('text', 'domain')"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "columns",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("table_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("recipe_version_hash", sa.String(length=64), nullable=False),
        sa.CheckConstraint("kind IN ('research', 'reasoning')"),
        sa.ForeignKeyConstraint(
            ["recipe_version_hash"],
            ["recipe_versions.content_hash"],
        ),
        sa.ForeignKeyConstraint(
            ["table_id"],
            ["tables.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("table_id", "id"),
        sa.UniqueConstraint("table_id", "name"),
    )
    op.create_table(
        "rows",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("table_id", sa.Integer(), nullable=False),
        sa.Column("row_key", sa.String(), nullable=False),
        sa.Column("inputs", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "segment_tags", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["table_id"],
            ["tables.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("table_id", "id"),
        sa.UniqueConstraint("table_id", "row_key"),
    )
    op.create_table(
        "scenarios",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("table_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("versions", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.CheckConstraint("status IN ('draft','applied')"),
        sa.ForeignKeyConstraint(
            ["table_id"],
            ["tables.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "cell_runs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("table_id", sa.Integer(), nullable=False),
        sa.Column("row_id", sa.Integer(), nullable=False),
        sa.Column("column_id", sa.Integer(), nullable=False),
        sa.Column("recipe_version_hash", sa.String(length=64), nullable=False),
        sa.Column("input_hash", sa.String(length=64), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "evidence_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("mode", sa.String(), nullable=False),
        sa.Column("cost", sa.Numeric(precision=18, scale=8), nullable=False),
        sa.Column("model", sa.String(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("jsonb_typeof(evidence_ids) = 'array'"),
        sa.CheckConstraint("mode IN ('replay','refresh','formula') AND cost >= 0"),
        sa.ForeignKeyConstraint(
            ["recipe_version_hash"],
            ["recipe_versions.content_hash"],
        ),
        sa.ForeignKeyConstraint(
            ["table_id", "column_id"],
            ["columns.table_id", "columns.id"],
        ),
        sa.ForeignKeyConstraint(
            ["table_id", "row_id"],
            ["rows.table_id", "rows.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("row_id", "column_id", "id"),
    )
    op.create_index(
        "ix_cell_inputs",
        "cell_runs",
        ["row_id", "column_id", "input_hash"],
        unique=False,
    )
    op.create_table(
        "runs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("table_id", sa.Integer(), nullable=False),
        sa.Column("scenario_id", sa.Integer(), nullable=True),
        sa.Column("scope", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("budget", sa.Numeric(precision=18, scale=8), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column(
            "checkpoint", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.CheckConstraint("budget >= 0"),
        sa.ForeignKeyConstraint(
            ["scenario_id"],
            ["scenarios.id"],
        ),
        sa.ForeignKeyConstraint(
            ["table_id"],
            ["tables.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("table_id", "id"),
    )
    op.create_table(
        "cells",
        sa.Column("row_id", sa.Integer(), nullable=False),
        sa.Column("column_id", sa.Integer(), nullable=False),
        sa.Column("latest_run_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["row_id", "column_id", "latest_run_id"],
            ["cell_runs.row_id", "cell_runs.column_id", "cell_runs.id"],
        ),
        sa.PrimaryKeyConstraint("row_id", "column_id"),
    )
    op.create_table(
        "evidence",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("table_id", sa.Integer(), nullable=False),
        sa.Column("row_id", sa.Integer(), nullable=False),
        sa.Column("fact_key", sa.String(), nullable=False),
        sa.Column("value_type", sa.String(), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("source_url", sa.String(), nullable=False),
        sa.Column("quote", sa.String(), nullable=False),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cost", sa.Numeric(precision=18, scale=8), nullable=False),
        sa.Column("research_run_id", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "\n            CASE value_type\n              WHEN 'number' THEN jsonb_typeof(value) = 'number'\n              WHEN 'bool' THEN jsonb_typeof(value) = 'boolean'\n              WHEN 'string' THEN jsonb_typeof(value) = 'string'\n              WHEN 'list' THEN jsonb_typeof(value) = 'array'\n              WHEN 'date' THEN jsonb_typeof(value) = 'string'\n                AND (value #>> '{}') ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'\n                AND (value #>> '{}')::date IS NOT NULL\n              ELSE false\n            END\n        ",
            name="typed_fact",
        ),
        sa.CheckConstraint(
            "cost >= 0 AND btrim(source_url) <> '' AND btrim(provider) <> ''"
        ),
        sa.ForeignKeyConstraint(
            ["table_id", "research_run_id"],
            ["runs.table_id", "runs.id"],
        ),
        sa.ForeignKeyConstraint(
            ["table_id", "row_id"],
            ["rows.table_id", "rows.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_evidence_facts",
        "evidence",
        ["row_id", "fact_key", "fetched_at"],
        unique=False,
    )

    op.execute("""
        CREATE FUNCTION reject_history_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'immutable history in %', TG_TABLE_NAME;
        END
        $$
    """)
    for table in ("evidence", "cell_runs", "recipe_versions"):
        op.execute(f"""
            CREATE TRIGGER immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON {table}
            FOR EACH STATEMENT EXECUTE FUNCTION reject_history_change()
        """)

    # A concurrent insert can complete out of order. Never move the pointer back.
    op.execute("""
        CREATE FUNCTION advance_cell() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO cells (row_id, column_id, latest_run_id)
            VALUES (NEW.row_id, NEW.column_id, NEW.id)
            ON CONFLICT (row_id, column_id) DO UPDATE SET latest_run_id = NEW.id
            WHERE cells.latest_run_id < NEW.id;
            RETURN NEW;
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER new_cell_run AFTER INSERT ON cell_runs
        FOR EACH ROW EXECUTE FUNCTION advance_cell()
    """)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_evidence_facts", table_name="evidence")
    op.drop_table("evidence")
    op.drop_table("cells")
    op.drop_table("runs")
    op.drop_index("ix_cell_inputs", table_name="cell_runs")
    op.drop_table("cell_runs")
    op.drop_table("scenarios")
    op.drop_table("rows")
    op.drop_table("columns")
    op.drop_table("tables")
    op.drop_table("response_cache")
    op.drop_table("recipe_versions")
    op.execute("DROP FUNCTION advance_cell()")
    op.execute("DROP FUNCTION reject_history_change()")
