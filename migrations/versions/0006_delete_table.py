"""Permit history deletion only for the selected table within a transaction."""

from alembic import op

revision = "0006"
down_revision = "0005"
history = ("cell_runs", "evidence", "cell_run_evidence")


def upgrade():
    op.execute("""CREATE FUNCTION check_table_delete() RETURNS trigger LANGUAGE plpgsql AS $$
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
    for table in history:
        op.execute(f"DROP TRIGGER immutable ON {table}")
        op.execute(
            f"CREATE TRIGGER immutable BEFORE UPDATE OR TRUNCATE ON {table} FOR EACH STATEMENT EXECUTE FUNCTION reject_history_change()"
        )
        op.execute(
            f"CREATE TRIGGER delete_scope BEFORE DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION check_table_delete()"
        )


def downgrade():
    for table in history:
        op.execute(f"DROP TRIGGER immutable ON {table}")
        op.execute(f"DROP TRIGGER delete_scope ON {table}")
        op.execute(
            f"CREATE TRIGGER immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON {table} FOR EACH STATEMENT EXECUTE FUNCTION reject_history_change()"
        )
    op.execute("DROP FUNCTION check_table_delete()")
