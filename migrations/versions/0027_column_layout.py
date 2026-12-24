"""Column presentation and scoped deletion of a column or selected rows."""

import sqlalchemy as sa
from alembic import op

revision = "0027"
down_revision = "0026"


def upgrade():
    op.create_index(
        "ix_cell_run_evidence_evidence",
        "cell_run_evidence",
        ["evidence_id", "workspace_id"],
    )
    op.add_column(
        "columns",
        sa.Column("hidden", sa.Boolean, nullable=False, server_default="false"),
    )
    op.add_column("columns", sa.Column("position", sa.Integer))
    op.execute("""
    CREATE OR REPLACE FUNCTION check_table_delete() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE t integer; r integer; c integer;
    BEGIN
        IF TG_TABLE_NAME='cell_run_evidence' THEN
            SELECT table_id,row_id,column_id INTO t,r,c FROM cell_runs WHERE id=OLD.cell_run_id;
        ELSIF TG_TABLE_NAME='cell_runs' THEN
            t:=OLD.table_id; r:=OLD.row_id; c:=OLD.column_id;
        ELSE
            t:=OLD.table_id; r:=OLD.row_id;
        END IF;
        IF t::text=current_setting('openclay.delete_table',true) THEN
            RETURN OLD;
        END IF;
        IF t::text=current_setting('openclay.edit_table',true) THEN
            IF r::text=ANY(string_to_array(current_setting('openclay.delete_rows',true),',')) OR
               c::text=current_setting('openclay.delete_column',true) THEN
                RETURN OLD;
            END IF;
            IF TG_TABLE_NAME='evidence' THEN
                IF OLD.id::text=ANY(string_to_array(current_setting('openclay.delete_evidence',true),',')) AND
                   NOT EXISTS(SELECT 1 FROM cell_run_evidence WHERE evidence_id=OLD.id) THEN
                    RETURN OLD;
                END IF;
            END IF;
        END IF;
        RAISE EXCEPTION 'immutable history in %', TG_TABLE_NAME;
    END $$""")


def downgrade():
    op.drop_index(
        "ix_cell_run_evidence_evidence", table_name="cell_run_evidence", if_exists=True
    )
    op.execute("""
    CREATE OR REPLACE FUNCTION check_table_delete() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE owner_id integer;
    BEGIN
      IF TG_TABLE_NAME='cell_run_evidence' THEN
        SELECT table_id INTO owner_id FROM cell_runs WHERE id=OLD.cell_run_id;
      ELSE
        owner_id:=OLD.table_id;
      END IF;
      IF owner_id IS NULL OR owner_id::text IS DISTINCT FROM current_setting('openclay.delete_table',true) THEN
        RAISE EXCEPTION 'immutable history in %', TG_TABLE_NAME;
      END IF;
      RETURN OLD;
    END $$""")
    op.drop_column("columns", "position")
    op.drop_column("columns", "hidden")
