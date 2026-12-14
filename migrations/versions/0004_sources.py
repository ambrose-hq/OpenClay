"""Enforce evidence references, including row ownership, for every writer."""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"


def upgrade():
    op.create_table(
        "cell_run_evidence",
        sa.Column(
            "cell_run_id", sa.Integer, sa.ForeignKey("cell_runs.id"), primary_key=True
        ),
        sa.Column(
            "evidence_id", sa.Integer, sa.ForeignKey("evidence.id"), primary_key=True
        ),
    )
    op.execute("""INSERT INTO cell_run_evidence
        SELECT DISTINCT c.id, v::int FROM cell_runs c, jsonb_array_elements_text(c.evidence_ids) v""")
    op.execute("""CREATE FUNCTION link_evidence() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        INSERT INTO cell_run_evidence SELECT DISTINCT NEW.id, v::int
        FROM jsonb_array_elements_text(NEW.evidence_ids) v;
        IF EXISTS (SELECT 1 FROM cell_run_evidence l JOIN evidence e ON e.id=l.evidence_id
                   WHERE l.cell_run_id=NEW.id AND e.row_id<>NEW.row_id) THEN
            RAISE EXCEPTION 'Evidence belongs to another row';
        END IF;
        RETURN NEW;
    END $$""")
    op.execute("""CREATE TRIGGER link_sources AFTER INSERT ON cell_runs
        FOR EACH ROW EXECUTE FUNCTION link_evidence()""")
    op.execute("""CREATE TRIGGER immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON cell_run_evidence
        FOR EACH STATEMENT EXECUTE FUNCTION reject_history_change()""")


def downgrade():
    op.execute("DROP TRIGGER link_sources ON cell_runs")
    op.execute("DROP FUNCTION link_evidence()")
    op.drop_table("cell_run_evidence")
