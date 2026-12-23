"""Claim one due schedule and start its budgeted run in the same transaction."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import DateTime, select

from shared.models import Cell, CellRun, Row, Run, Schedule, Table
from shared.runs import PlanError, plan, start
from shared.sandbox import enabled
from shared.workspaces import workspace_scope


def stale_rows(db, table_id, columns, cutoff):
    fresh = {}
    for row, col in db.execute(
        select(Cell.row_id, Cell.column_id)
        .join(CellRun, CellRun.id == Cell.latest_run_id)
        .where(
            CellRun.table_id == table_id,
            Cell.column_id.in_(columns),
            (
                (CellRun.created_at > cutoff)
                & (
                    CellRun.change["memory"].is_(None)
                    | (
                        CellRun.change["memory"]["fetched_at"].astext.cast(
                            DateTime(timezone=True)
                        )
                        > cutoff
                    )
                )
            )
            | (CellRun.change["kind"].astext == "user_correction"),
        )
    ):
        fresh.setdefault(row, set()).add(col)
    return [
        rid
        for rid in db.scalars(
            select(Row.id).filter_by(table_id=table_id).order_by(Row.id)
        )
        if fresh.get(rid) != columns
    ]


def tick(db, now=None):
    now = now or datetime.now(UTC)
    item = db.scalar(
        select(Schedule)
        .join(Table, Table.id == Schedule.table_id)
        .where(Schedule.next_run <= now)
        .order_by(Schedule.next_run, Schedule.table_id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if item is None:
        return False
    with workspace_scope(db, item.workspace_id):
        dispatch(db, item, now)
        db.flush()
    return True


def defer(item, now):
    item.next_run = now + timedelta(minutes=min(360, 5 * 2**item.retry_count))
    item.retry_count = min(7, item.retry_count + 1)


def dispatch(db, item, now):
    settings = item.settings
    table_id = item.table_id
    period = timedelta(days=1 if settings["frequency"] == "daily" else 7)
    if settings["test_mode"] != enabled(db, lock=True) or db.scalar(
        select(Run.id).where(
            Run.table_id == table_id, Run.status.in_(["running", "paused"])
        )
    ):
        defer(item, now)
        return
    try:
        stages = plan(db, table_id, settings["column_ids"])
    except PlanError:
        defer(item, now)
        return
    cutoff = now - period
    rows = stale_rows(db, table_id, {s["id"] for s in stages}, cutoff)
    item.next_run = now + period
    if rows:
        options = {
            **settings,
            "row_ids": rows,
            "sample_size": 10,
            "failure_threshold": 0.5,
            "refresh_before": cutoff.isoformat(),
        }
        try:
            with db.begin_nested():
                start(db, table_id, options)
        except PlanError:
            defer(item, now)
            return
    item.retry_count = 0
