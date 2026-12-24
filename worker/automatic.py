"""Dispatch batches of newly inserted rows. Reserve each charge in the normal ledger."""

from sqlalchemy import select, update

from shared.models import Row, Run, Table, Workspace
from shared.runs import PlanError, start
from shared.workspaces import workspace_scope


def tick_automatic(db):
    table = db.scalar(
        select(Table)
        .join(Workspace, Workspace.id == Table.workspace_id)
        .where(
            Table.auto_settings.is_not(None),
            Workspace.test_mode == Table.auto_settings["test_mode"].as_boolean(),
            select(Row.id).where(Row.table_id == Table.id, Row.auto_pending).exists(),
            ~select(Run.id)
            .where(Run.table_id == Table.id, Run.status == "running")
            .exists(),
        )
        .order_by(Table.id)
        .limit(1)
        .with_for_update(of=Table, skip_locked=True)
    )
    if table is None:
        return False
    with workspace_scope(db, table.workspace_id):
        rows = list(
            db.scalars(
                select(Row.id)
                .where(Row.table_id == table.id, Row.auto_pending)
                .order_by(Row.id)
                .limit(500)
            )
        )
        settings = table.auto_settings
        try:
            with db.begin_nested():
                run = start(
                    db,
                    table.id,
                    {
                        **settings,
                        "automatic": True,
                        "row_ids": rows,
                        "budget": settings["daily_budget"],
                        "sample_size": 10,
                        "failure_threshold": 0.5,
                    },
                )
                if run.scope["test_mode"] != settings["test_mode"]:
                    raise PlanError("Provider mode changed")
        except PlanError:
            # A deleted column must not stall other tables or expand to all columns.
            table.auto_settings = None
            db.execute(
                update(Row)
                .where(Row.table_id == table.id, Row.auto_pending)
                .values(auto_pending=False)
            )
        else:
            db.execute(update(Row).where(Row.id.in_(rows)).values(auto_pending=False))
        db.flush()
    return True
