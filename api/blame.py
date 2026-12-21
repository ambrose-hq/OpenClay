"""Compare two historical runs without dispatching provider calls."""

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import select

from api.auth import Database
from api.paging import Paging
from shared.blame import compare
from shared.models import Run, Table

router = APIRouter(prefix="/v1")


class Comparison(BaseModel):
    before_run_id: int
    after_run_id: int
    column_id: int
    metric: Literal["passed", "filled"] = "passed"


class Explanation(BaseModel):
    metric: str
    before: int
    after: int
    delta: int
    rows_compared: int
    excluded_rows: int
    changed_rows: int
    sample_row_ids: list[int]
    changes: list[dict]
    confirmed: bool
    replays: int
    reasons: list[dict]
    reasons_total: int


@router.post("/tables/{table_id}/blame", response_model=Explanation)
def explain_recipe_changes(table_id: int, body: Comparison, db: Database):
    """Find a minimal set of rule changes or observed outputs explaining a change in pass or fill counts across two completed runs."""
    if body.before_run_id == body.after_run_id:
        raise HTTPException(422, "Choose distinct runs")
    runs = {
        r.id: r
        for r in db.scalars(
            select(Run).filter(
                Run.table_id == table_id,
                Run.id.in_([body.before_run_id, body.after_run_id]),
            )
        )
    }
    if len(runs) != 2:
        raise HTTPException(404, "Unknown run for this table")
    try:
        return compare(
            db,
            runs[body.before_run_id],
            runs[body.after_run_id],
            body.column_id,
            body.metric,
        )
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None


class TableRun(BaseModel):
    id: int
    status: str
    column_ids: list[int]
    has_snapshot: bool
    test_mode: bool


@router.get("/tables/{table_id}/runs", response_model=list[TableRun])
def list_table_runs(table_id: int, db: Database, page: Paging):
    """List table runs newest first, including available columns and snapshot coverage."""
    if not db.get(Table, table_id, populate_existing=True):
        raise HTTPException(404, "Unknown table")
    query = (
        select(
            Run.id,
            Run.status,
            Run.scope["stages"],
            Run.scope.has_key("snapshot"),
            Run.scope["test_mode"],
        )
        .where(Run.table_id == table_id, Run.scenario_id.is_(None))
        .order_by(Run.id.desc())
    )
    return [
        {
            "id": rid,
            "status": status,
            "column_ids": [s["id"] for s in stages or []],
            "has_snapshot": saved,
            "test_mode": bool(mode),
        }
        for rid, status, stages, saved, mode in page.trim(
            db.execute(page.query(query)).all()
        )
    ]
