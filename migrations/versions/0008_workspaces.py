"""Partition existing data into a default workspace and add bearer identities."""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"

tables = (
    "tables",
    "rows",
    "columns",
    "runs",
    "scenarios",
    "cell_runs",
    "cells",
    "evidence",
    "cell_run_evidence",
    "jobs",
    "receipts",
    "recipe_versions",
    "response_cache",
    "provider_keys",
)
# Enforce ownership even for inserts made by triggers and bulk writers.
links = {
    "rows": {"table_id": "tables"},
    "columns": {"table_id": "tables"},
    "runs": {"table_id": "tables", "scenario_id": "scenarios"},
    "scenarios": {"table_id": "tables"},
    "cell_runs": {"table_id": "tables", "scenario_id": "scenarios"},
    "cells": {"latest_run_id": "cell_runs"},
    "evidence": {"table_id": "tables"},
    "cell_run_evidence": {"cell_run_id": "cell_runs", "evidence_id": "evidence"},
    "jobs": {"run_id": "runs", "row_id": "rows", "column_id": "columns"},
    "receipts": {"job_id": "jobs"},
}
# These relationships already use row/table composite constraints, not single IDs.
composite = {
    ("cell_runs", "table_id"),
    ("evidence", "table_id"),
    ("cells", "latest_run_id"),
}
parents = sorted({parent for refs in links.values() for parent in refs.values()})


def recipe_keys(scoped):
    for child in ("columns", "cell_runs"):
        op.drop_constraint(f"{child}_recipe_version_hash_fkey", child)
    prefix = ["workspace_id"] if scoped else []
    for table, key in (
        ("recipe_versions", "content_hash"),
        ("response_cache", "request_hash"),
    ):
        op.drop_constraint(f"{table}_pkey", table)
        op.create_primary_key(f"{table}_pkey", table, prefix + [key])
    for child in ("columns", "cell_runs"):
        op.create_foreign_key(
            f"{child}_recipe_version_hash_fkey",
            child,
            "recipe_versions",
            prefix + ["recipe_version_hash"],
            prefix + ["content_hash"],
        )


def triggers(scoped):
    column = ", workspace_id" if scoped else ""
    value = ", NEW.workspace_id" if scoped else ""
    op.execute(f"""
        CREATE OR REPLACE FUNCTION advance_cell() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO cells (row_id, column_id, latest_run_id{column})
            VALUES (NEW.row_id, NEW.column_id, NEW.id{value})
            ON CONFLICT (row_id, column_id) DO UPDATE SET latest_run_id = NEW.id
            WHERE cells.latest_run_id < NEW.id;
            RETURN NEW;
        END $$
    """)
    op.execute(f"""
        CREATE OR REPLACE FUNCTION link_evidence() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO cell_run_evidence (cell_run_id, evidence_id{column})
            SELECT DISTINCT NEW.id, v::int{value}
            FROM jsonb_array_elements_text(NEW.evidence_ids) v;
            IF EXISTS (SELECT 1 FROM cell_run_evidence l JOIN evidence e ON e.id=l.evidence_id
                       WHERE l.cell_run_id=NEW.id AND e.row_id<>NEW.row_id) THEN
                RAISE EXCEPTION 'Evidence belongs to another row';
            END IF;
            RETURN NEW;
        END $$
    """)


def upgrade():
    op.create_table(
        "workspaces",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("name", sa.String, nullable=False),
    )
    op.execute("INSERT INTO workspaces(name) VALUES ('Default')")
    op.create_table(
        "users",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("email", sa.String, unique=True, nullable=False),
    )
    op.create_table(
        "memberships",
        sa.Column(
            "workspace_id", sa.Integer, sa.ForeignKey("workspaces.id"), primary_key=True
        ),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("role", sa.String, nullable=False),
        sa.CheckConstraint("role IN ('owner', 'member')"),
    )
    op.create_table(
        "access_keys",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("workspace_id", sa.Integer, nullable=False),
        sa.Column("user_id", sa.Integer, nullable=False),
        sa.Column("kind", sa.String, nullable=False),
        sa.Column("name", sa.String, nullable=False),
        sa.Column("digest", sa.String(64), nullable=False, unique=True),
        sa.Column("suffix", sa.String(4), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("kind IN ('session','access')"),
        sa.CheckConstraint("kind != 'session' OR expires_at IS NOT NULL"),
    )
    for table in tables:
        op.add_column(
            table,
            sa.Column(
                "workspace_id",
                sa.Integer,
                sa.ForeignKey("workspaces.id"),
                nullable=False,
                server_default="1",
            ),
        )
        if table == "cells":
            op.create_index(
                "ix_cells_latest_workspace", table, ["latest_run_id", "workspace_id"]
            )
        elif table == "cell_runs":
            op.create_index(
                "ix_cell_runs_workspace_table",
                table,
                ["workspace_id", "table_id", "id"],
            )
        elif table not in parents and table not in (
            "recipe_versions",
            "response_cache",
            "provider_keys",
        ):
            op.create_index(f"ix_{table}_workspace", table, ["workspace_id"])
    for parent in parents:
        op.create_unique_constraint(
            f"uq_{parent}_workspace", parent, ["workspace_id", "id"]
        )
    for table, refs in links.items():
        for field, parent in refs.items():
            if (table, field) not in composite:
                op.drop_constraint(f"{table}_{field}_fkey", table)
            op.create_foreign_key(
                f"fk_{table}_{field}_workspace",
                table,
                parent,
                ["workspace_id", field],
                ["workspace_id", "id"],
            )
    op.drop_constraint("provider_keys_provider_key", "provider_keys")
    op.create_unique_constraint(
        "uq_workspace_provider", "provider_keys", ["workspace_id", "provider"]
    )
    recipe_keys(True)
    triggers(True)


def downgrade():
    # Flattening hosted data into a single local workspace would disclose it.
    if op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT FROM workspaces WHERE id <> 1)")
    ):
        raise RuntimeError("Cannot downgrade a multi-workspace database")
    triggers(False)
    recipe_keys(False)
    op.drop_constraint("uq_workspace_provider", "provider_keys")
    op.create_unique_constraint(
        "provider_keys_provider_key", "provider_keys", ["provider"]
    )
    for table, refs in links.items():
        for field, parent in refs.items():
            op.drop_constraint(f"fk_{table}_{field}_workspace", table)
            if (table, field) not in composite:
                op.create_foreign_key(
                    f"{table}_{field}_fkey", table, parent, [field], ["id"]
                )
    for table in tables:
        op.drop_column(table, "workspace_id")
    for table in ("access_keys", "memberships", "users", "workspaces"):
        op.drop_table(table)
