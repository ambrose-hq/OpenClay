"""Human overrides use the same immutable results and live pointers as runs."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select

from api.auth import Auth, Database
from api.columns import editable
from shared.memory import correction
from shared.models import Cell, CellRun, Column, Row, Table
from shared.samples import sample_date
from shared.workspaces import recipe_spec
from worker.research import Unsupported, typed

router = APIRouter(prefix="/v1/tables/{table_id}")
path = "/cells/{row_id}/{column_id}/correction"


class Correction(BaseModel):
    value: object
    reason: str | None = Field(None, max_length=1000, pattern=r"^[^\x00]*$")


def record(db, auth, table_id, row_id, column_id, body):
    editable(db, table_id)
    current = db.scalar(
        select(CellRun)
        .join(Cell, Cell.latest_run_id == CellRun.id)
        .where(
            CellRun.table_id == table_id,
            Cell.row_id == row_id,
            Cell.column_id == column_id,
        )
    )
    column = db.scalar(select(Column).filter_by(id=column_id, table_id=table_id))
    row = db.scalar(select(Row).filter_by(id=row_id, table_id=table_id))
    if not column or not row:
        raise HTTPException(404, "Unknown cell")
    original = current
    if current and current.corrected:
        oid = current.change["original_id"]
        original = db.get(CellRun, oid) if oid else None
    version = original.recipe_version_hash if original else column.recipe_version_hash
    if body:
        spec = recipe_spec(db, version)
        if spec.get("answers"):
            raise HTTPException(422, "Correct the answer in its own column")
        try:
            value = typed(spec.get("value_type", "bool"), body.value)
        except (Unsupported, OverflowError):
            raise HTTPException(422, "Use the column's answer type") from None
    else:
        if not current or not current.corrected:
            raise HTTPException(409, "No current correction")
        value = original.value if original else None
    item = CellRun(
        table_id=table_id,
        row_id=row_id,
        column_id=column_id,
        recipe_version_hash=version,
        segment=original.segment if original else None,
        input_hash=original.input_hash if original else "manual",
        value=value,
        cost=0,
        mode="replay",
        evidence_ids=[] if body or not original else original.evidence_ids,
        change={
            "kind": "user_correction" if body else "correction_removed",
            "user_id": auth[0]["user"]["id"] if auth else "local",
            "original_id": original.id if original else None,
            "original": original.value if original else None,
            "previous_id": current.id if current else None,
            "reason": body.reason if body else None,
        },
    )
    db.add(item)
    db.flush()
    if not sample_date(db, table_id):
        correction(db, original, current, item, column, row)
    if not original and not body:
        db.execute(delete(Cell).filter_by(row_id=row_id, column_id=column_id))
    result = {
        "id": item.id,
        "value": value,
        "date": item.created_at,
        "change": item.change,
    }
    db.commit()
    return result


@router.put(path)
def correct_answer(
    table_id: int,
    row_id: int,
    column_id: int,
    body: Correction,
    db: Database,
    auth: Auth,
) -> dict:
    """Pin a typed correction until a user explicitly removes it."""
    return record(db, auth, table_id, row_id, column_id, body)


@router.delete(path)
def remove_correction(
    table_id: int, row_id: int, column_id: int, db: Database, auth: Auth
) -> dict:
    """Restore the original answer and allow future research."""
    return record(db, auth, table_id, row_id, column_id, None)


@router.get("/accuracy")
def column_accuracy(table_id: int, db: Database) -> list[dict]:
    """Count current answers and active corrections per column."""
    if not db.get(Table, table_id, populate_existing=True):
        raise HTTPException(404, "Unknown table")
    query = (
        select(
            Column.id,
            Column.name,
            func.count(CellRun.id),
            func.count(CellRun.id).filter(
                CellRun.change["kind"].astext == "user_correction"
            ),
        )
        .outerjoin(Cell, Cell.column_id == Column.id)
        .outerjoin(CellRun, CellRun.id == Cell.latest_run_id)
        .where(Column.table_id == table_id)
        .group_by(Column.id)
        .order_by(Column.id)
    )
    return [
        {
            "column_id": cid,
            "column": name,
            "answered": n,
            "corrected": c,
            "uncorrected_fraction": (n - c) / n if n else None,
        }
        for cid, name, n, c in db.execute(query)
    ]
