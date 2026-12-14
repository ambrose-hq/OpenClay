"""Keep draft results out of the live grid."""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"


def upgrade():
    op.add_column(
        "cell_runs", sa.Column("scenario_id", sa.Integer, sa.ForeignKey("scenarios.id"))
    )
    op.create_index("ix_cell_runs_scenario_id", "cell_runs", ["scenario_id"])
    op.execute("DROP TRIGGER new_cell_run ON cell_runs")
    op.execute("""CREATE TRIGGER new_cell_run AFTER INSERT ON cell_runs
        FOR EACH ROW WHEN (NEW.scenario_id IS NULL) EXECUTE FUNCTION advance_cell()""")


def downgrade():
    op.execute("DROP TRIGGER new_cell_run ON cell_runs")
    op.execute("""CREATE TRIGGER new_cell_run AFTER INSERT ON cell_runs
        FOR EACH ROW EXECUTE FUNCTION advance_cell()""")
    op.drop_index("ix_cell_runs_scenario_id", table_name="cell_runs")
    op.drop_column("cell_runs", "scenario_id")
