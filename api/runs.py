from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from shared.db import get_session
from shared.models import Run, Table
from shared.runs import PlanError, start

router = APIRouter()
Database = Annotated[Session, Depends(get_session)]
Money = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=8)]


class Limits(BaseModel):
    budget: Money
    cell_budget: Money


class Start(Limits):
    column_ids: list[int] = Field(default_factory=list)
    row_ids: list[int] = Field(default_factory=list)
    sample_size: int = Field(default=10, ge=1)
    failure_threshold: float = Field(default=0.5, ge=0, le=1)


def summary(run):
    if run is None:
        raise HTTPException(404, "Unknown run")
    return {
        "id": run.id,
        "status": run.status,
        "budget": str(run.budget),
        "cell_budget": run.scope["cell_budget"],
        **run.checkpoint,
    }


@router.post("/tables/{table_id}/runs", status_code=201)
def create(table_id: int, body: Start, db: Database):
    try:
        run = start(db, table_id, body.model_dump(mode="json"))
    except PlanError as exc:
        raise HTTPException(422, str(exc)) from None
    result = summary(run)
    db.commit()
    return result


@router.get("/runs/{run_id}")
def status(run_id: int, db: Database):
    return summary(db.get(Run, run_id))


@router.post("/runs/{run_id}/{action}")
def control(
    run_id: int,
    action: Literal["stop", "resume"],
    db: Database,
    limits: Limits | None = None,
):
    run = db.get(Run, run_id, with_for_update=True)
    if not run:
        raise HTTPException(404, "Unknown run")
    if action == "stop" and run.status == "running":
        run.status = "stopped"
    elif action == "resume" and run.status in ("stopped", "paused"):
        db.get(Table, run.table_id, with_for_update=True)
        if db.scalar(select(Run.id).filter_by(table_id=run.table_id, status="running")):
            raise HTTPException(409, "Table already running")
        if limits:
            if limits.budget < Decimal(run.checkpoint["spent"]):
                raise HTTPException(422, "Budget below spend")
            run.budget = limits.budget
            run.scope = {**run.scope, **limits.model_dump(mode="json")}
        run.status = "running"
        run.checkpoint = {**run.checkpoint, "reason": None}
    else:
        raise HTTPException(409, "Run cannot make this transition")
    result = summary(run)
    db.commit()
    return result
