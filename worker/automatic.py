"""Dispatch batches of newly inserted rows. Reserve each charge in the normal ledger."""

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import Numeric, func, select, update

from shared.models import Row, Run, Table, Workspace
from shared.runs import PlanError, reserved, start
from shared.usage import day_total
from shared.workspaces import workspace_scope


def tick_automatic(db):
    """Drain deferred input edits even when automatic enrichment is off."""
    paused = (
        select(Run.id)
        .where(
            Run.table_id == Table.id,
            Run.status == "paused",
            Run.scope["automatic"].as_boolean(),
            Run.checkpoint["reason"].astext == "daily budget",
        )
        .correlate(Table)
    )
    # Check headroom before claiming a table so a capped table can't starve
    # other clients. Dispatch still reserves every charge under the ledger lock.
    cap = Table.auto_settings["daily_budget"].astext.cast(Numeric)
    used = (
        day_total(Table.workspace_id, Table.id, datetime.now(UTC))
        .correlate(Table)
        .scalar_subquery()
    )
    required = func.coalesce(Run.checkpoint["daily_required"].astext.cast(Numeric), cap)
    retry = (
        paused.where(
            Run.scope["test_mode"].as_boolean()
            == Table.auto_settings["test_mode"].as_boolean(),
            used + required <= cap,
        )
        .order_by(Run.id)
        .limit(1)
        .scalar_subquery()
    )
    edits = (
        select(Row.id)
        .where(Row.table_id == Table.id, Row.pending_inputs.is_not(None))
        .exists()
    )
    new_rows = select(Row.id).where(Row.table_id == Table.id, Row.auto_pending).exists()
    active = Table.auto_settings.is_not(None) & (
        Workspace.test_mode == Table.auto_settings["test_mode"].as_boolean()
    )
    item = db.execute(
        select(Table, retry, active, paused.exists())
        .join(Workspace, Workspace.id == Table.workspace_id)
        .where(
            ~select(Run.id)
            .where(Run.table_id == Table.id, Run.status == "running")
            .exists(),
            edits | (active & (retry.is_not(None) | (new_rows & ~paused.exists()))),
        )
        .order_by(Table.id)
        .limit(1)
        .with_for_update(of=Table, skip_locked=True)
        .execution_options(populate_existing=True)
    ).first()
    if not item:
        return False
    table, retry_id, enabled, waiting = item
    with workspace_scope(db, table.workspace_id):
        # Recheck after locking against starts, stops and concurrent ticks.
        if db.scalar(select(Run.id).filter_by(table_id=table.id, status="running")):
            return False
        db.execute(
            update(Row)
            .where(Row.table_id == table.id, Row.pending_inputs.is_not(None))
            .values(inputs=Row.inputs.op("||")(Row.pending_inputs), pending_inputs=None)
            .execution_options(synchronize_session="fetch")
        )
        if not enabled:
            return True
        settings = table.auto_settings
        if retry_id:
            run = db.scalar(
                select(Run)
                .where(
                    Run.id == retry_id,
                    Run.status == "paused",
                    Run.checkpoint["reason"].astext == "daily budget",
                )
                .with_for_update(skip_locked=True)
                .execution_options(populate_existing=True)
            )
            if run:
                # Retain all jobs, receipts and cumulative spend. Only the daily
                # allowance rolls over. Never resume a user-stopped run.
                run.budget = (
                    Decimal(run.checkpoint["spent"])
                    + reserved(db, run.id)
                    + Decimal(settings["daily_budget"])
                )
                run.checkpoint = {**run.checkpoint, "reason": None}
                run.status = "running"
                db.flush()
            return True
        if waiting:
            return True
        rows = list(
            db.scalars(
                select(Row.id)
                .where(Row.table_id == table.id, Row.auto_pending)
                .order_by(Row.id)
                .limit(500)
            )
        )
        if not rows:
            return True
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
        except PlanError as exc:
            table.auto_error = str(exc)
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
