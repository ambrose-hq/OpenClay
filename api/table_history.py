"""Remove only selected histories. Caller holds the table lock."""

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.exc import OperationalError

from shared.models import Cell, CellRun, CellRunEvidence, Evidence, Job, Receipt, Run


def scope(db, name, value):
    db.execute(select(func.set_config("openclay." + name, str(value), True)))


def clear_history(db, table_id, *, column_id=None, rows=None):
    if bool(column_id) == bool(rows):
        raise ValueError("Choose exactly one deletion scope")

    def selected(model):
        return model.column_id == column_id if column_id else model.row_id.in_(rows)

    jobs = select(Job.id).where(
        selected(Job), Job.run_id.in_(select(Run.id).filter_by(table_id=table_id))
    )
    if db.scalar(
        select(Receipt.job_id).where(Receipt.job_id.in_(jobs), Receipt.result.is_(None))
    ):
        raise HTTPException(409, "Resolve outstanding charges before deleting")
    # A stopped run can otherwise be resumed with missing jobs and stale inputs.
    try:
        inactive = db.scalars(
            select(Run)
            .where(Run.table_id == table_id, Run.status.in_(["paused", "stopped"]))
            .with_for_update(nowait=True)
        ).all()
    except OperationalError as exc:
        if getattr(exc.orig, "sqlstate", None) == "55P03":
            raise HTTPException(409, "Run changing, retry deletion") from None
        raise
    for run in inactive:
        affected = (
            any(s["id"] == column_id for s in run.scope.get("stages", []))
            if column_id
            else not set(rows).isdisjoint(run.scope.get("row_ids", []))
        )
        if affected:
            if db.scalar(
                select(Receipt.job_id)
                .join(Job)
                .where(Job.run_id == run.id, Receipt.result.is_(None))
            ):
                raise HTTPException(409, "Resolve outstanding charges before deleting")
            run.status = "invalidated"
    scope(db, "edit_table", table_id)
    if column_id:
        scope(db, "delete_column", column_id)
    else:
        scope(db, "delete_rows", ",".join(map(str, rows)))
    db.execute(delete(Receipt).where(Receipt.job_id.in_(jobs)))
    db.execute(delete(Job).where(Job.id.in_(jobs)))
    db.execute(delete(Cell).where(selected(Cell)))
    ids = select(CellRun.id).where(CellRun.table_id == table_id, selected(CellRun))
    links = delete(CellRunEvidence).where(CellRunEvidence.cell_run_id.in_(ids))
    if column_id:
        evidence = list(set(db.scalars(links.returning(CellRunEvidence.evidence_id))))
    else:
        db.execute(links)
    db.execute(delete(CellRun).where(CellRun.table_id == table_id, selected(CellRun)))
    if column_id:
        for offset in range(0, len(evidence), 500):
            batch = evidence[offset : offset + 500]
            scope(db, "delete_evidence", ",".join(map(str, batch)))
            db.execute(
                delete(Evidence).where(
                    Evidence.table_id == table_id,
                    Evidence.id.in_(batch),
                    ~select(CellRunEvidence.cell_run_id)
                    .where(CellRunEvidence.evidence_id == Evidence.id)
                    .exists(),
                )
            )
    else:
        db.execute(
            delete(Evidence).where(
                Evidence.table_id == table_id, Evidence.row_id.in_(rows)
            )
        )
    scope(db, "edit_table", "")
