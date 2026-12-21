from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from api.auth import Database
from shared.models import Cell, CellRun, Column, Row
from shared.similar import cohort

router = APIRouter(prefix="/v1")


@router.get("/tables/{table_id}/cells/{row_id}/{column_id}/similar")
def similar_judgments(
    table_id: int, row_id: int, column_id: int, db: Database
) -> list[dict]:
    """Read up to twenty earlier peer judgments in this workspace using stored facts."""
    row = db.scalar(select(Row).filter_by(table_id=table_id, id=row_id))
    col = db.scalar(
        select(Column).filter_by(table_id=table_id, id=column_id, kind="reasoning")
    )
    if not row or not col:
        raise HTTPException(404, "Unknown reasoning cell")
    facts = dict(
        db.execute(
            select(Column.name, CellRun.value)
            .join(Cell, Cell.column_id == Column.id)
            .join(CellRun, Cell.latest_run_id == CellRun.id)
            .where(Cell.row_id == row_id, Column.name.in_(["industry", "employees"]))
        ).all()
    )
    return list(cohort(db, row, col.name, facts))
