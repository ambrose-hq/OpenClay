from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from api.contracts import RunInfo
from shared.db import get_session
from shared.models import Job, Receipt, Run, Table, UsageCharge
from shared.runs import PlanError, enqueue, reserved, start
from shared.sandbox import enabled
from shared.usage import settle

router = APIRouter()
Database = Annotated[Session, Depends(get_session)]
Money = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=8)]


class Limits(BaseModel):
    budget: Money
    cell_budget: Money


class Selection(BaseModel):
    max_age_days: int = Field(30, ge=0, le=36500)
    refresh_before: AwareDatetime | None = None
    column_ids: list[int] = Field(default_factory=list)
    row_ids: list[int] = Field(default_factory=list)


class Start(Limits, Selection):
    sample_size: int = Field(default=10, ge=1)
    failure_threshold: float = Field(default=0.5, ge=0, le=1)


def summary(run):
    if run is None:
        raise HTTPException(404, "Unknown run")
    return {
        "id": run.id,
        "status": run.status,
        "budget": str(run.budget),
        "cell_budget": run.scope.get("cell_budget"),
        **run.checkpoint,
    }


@router.post(
    "/tables/{table_id}/runs",
    status_code=201,
    response_model=RunInfo,
    response_model_exclude_unset=True,
)
def create(table_id: int, body: Start, db: Database):
    try:
        run = start(db, table_id, body.model_dump(mode="json"))
    except PlanError as exc:
        raise HTTPException(422, str(exc)) from None
    result = summary(run)
    db.commit()
    return result


@router.get("/runs/{run_id}", response_model=RunInfo, response_model_exclude_unset=True)
def status(run_id: int, db: Database):
    data = summary(db.get(Run, run_id, populate_existing=True))
    data["reserved"] = str(reserved(db, run_id))
    if data.get("failed"):
        data["conflicts"] = [
            {"row_id": row, "column_id": col, "reason": reason}
            for row, col, reason in db.execute(
                select(Job.row_id, Job.column_id, Job.reason)
                .where(Job.run_id == run_id, Job.reason.is_not(None))
                .order_by(Job.id)
            )
        ]
    if data["status"] == "paused":
        data["unconfirmed"] = [
            {"job_id": r.job_id, "step": r.step, "reserved": str(r.cost)}
            for r in db.scalars(
                select(Receipt)
                .join(Job)
                .filter(
                    Job.run_id == run_id,
                    Job.status == "pending",
                    Receipt.result.is_(None),
                )
            )
        ]
    return data


class Resolution(BaseModel):
    job_id: int
    step: str
    outcome: Literal["charged", "not charged"]


@router.post(
    "/runs/{run_id}/resolve", response_model=RunInfo, response_model_exclude_unset=True
)
def resolve(run_id: int, body: Resolution, db: Database):
    job = db.scalar(
        select(Job)
        .filter_by(id=body.job_id, run_id=run_id, status="pending")
        .with_for_update(skip_locked=True)
    )
    run = db.get(Run, run_id, with_for_update={"key_share": True})
    receipt = (
        db.get(Receipt, (body.job_id, body.step), populate_existing=True)
        if job
        else None
    )
    if not run or run.status != "paused" or not receipt or receipt.result is not None:
        raise HTTPException(409, "Choose an unresolved paused receipt")
    receipt.result = {"_failed": True, "outcome": body.outcome}
    if body.outcome == "not charged":
        receipt.cost = 0
    settle(
        db.scalar(select(UsageCharge).filter_by(job_id=body.job_id, step=body.step)),
        receipt.cost,
    )
    db.commit()
    return status(run_id, db)


@router.post(
    "/runs/{run_id}/{action}", response_model=RunInfo, response_model_exclude_unset=True
)
def control(
    run_id: int,
    action: Literal["stop", "resume"],
    db: Database,
    limits: Limits | None = None,
):
    run = db.get(Run, run_id, with_for_update={"key_share": True})
    if not run:
        raise HTTPException(404, "Unknown run")
    if action == "stop" and run.status == "running":
        run.status = "stopped"
    elif action == "resume" and run.status in ("stopped", "paused"):
        db.get(Table, run.table_id, with_for_update={"key_share": True})
        if db.scalar(select(Run.id).filter_by(table_id=run.table_id, status="running")):
            raise HTTPException(409, "Table already running")
        if enabled(db, lock=True) != run.scope.get("test_mode", False):
            raise HTTPException(
                409, "Restore the original provider mode or start a new run"
            )
        if limits:
            if limits.budget < Decimal(run.checkpoint["spent"]) + reserved(db, run_id):
                raise HTTPException(422, "Budget below spend")
            run.budget = limits.budget
            run.scope = {**run.scope, **limits.model_dump(mode="json")}
        run.status = "running"
        if not db.scalar(
            select(Job.id).filter_by(run_id=run_id, status="pending").limit(1)
        ):
            enqueue(db, run)
        run.checkpoint = {**run.checkpoint, "reason": None}
    else:
        raise HTTPException(409, "Run cannot make this transition")
    result = summary(run)
    db.commit()
    return result


@router.post("/tables/{table_id}/runs/estimate")
def estimate_run(table_id: int, body: Selection, db: Database) -> dict:
    """Estimate research costs using configured rates and average model charges. Local answers and memory hits are free. Unknown totals return null."""
    from shared.memory import matching, needs_update
    from shared.models import Row
    from shared.runs import inputs, latest, plan, reusable_results
    from shared.sandbox import ProviderMode
    from shared.targets import ResearchPrices
    from shared.workspaces import recipe_spec

    if not db.get(Table, table_id, populate_existing=True):
        raise HTTPException(404, "Unknown table")
    try:
        stages = plan(db, table_id, body.column_ids)
    except PlanError as exc:
        raise HTTPException(422, str(exc)) from None
    mode = ProviderMode()
    mode.test_mode = enabled(db)
    prices = ResearchPrices(db, mode)
    query = select(Row).where(Row.table_id == table_id)
    if body.row_ids:
        query = query.where(Row.id.in_(body.row_ids))
    rows = db.scalars(query.order_by(Row.id)).all()
    if body.row_ids and len(rows) != len(set(body.row_ids)):
        raise HTTPException(422, "Unknown row")
    hits = unknown = 0
    total = Decimal(0)
    specs = {s["version"]: recipe_spec(db, s["version"]) for s in stages}
    for offset in range(0, len(rows), 1000):
        batch = rows[offset : offset + 1000]
        history = latest(db, [r.id for r in batch], [s["id"] for s in stages])
        for stage in stages:
            spec = specs[stage["version"]]
            stage["test_mode"] = mode.test_mode
            if spec.get("type") != "research":
                if not mode.test_mode and ("prompt" in spec or stage["segment_rules"]):
                    unknown += len(batch)
                continue
            memory = (
                matching(
                    db, spec, stage["params"], batch, mode.test_mode, body.max_age_days
                )
                if not body.refresh_before
                else {}
            )
            pending = {}
            for row in batch:
                current = history.get(row.id, {}).get(stage["id"])
                if current and current.corrected:
                    continue
                digest = inputs(row, stage, spec, {})[0]
                if (
                    current
                    and current.input_hash == digest
                    and not needs_update(current, memory.get(row.id))
                ):
                    stamp = (current.change or {}).get("memory", {}).get("fetched_at")
                    if (
                        not body.refresh_before
                        or (
                            datetime.fromisoformat(stamp)
                            if stamp
                            else current.created_at
                        )
                        > body.refresh_before
                    ):
                        continue
                pending[row.id] = digest
            local = (
                reusable_results(db, stage["id"], pending, memory)
                if not body.refresh_before
                else {}
            )
            for rid in pending.keys() - local.keys():
                if rid in memory:
                    hits += 1
                    continue
                amount = prices.estimate([spec])
                if amount is None:
                    unknown += 1
                else:
                    total += amount
    return {
        "memory_hits": hits,
        "estimated_cost": None if unknown else str(total),
        "unpriced_cells": unknown,
        "rows": len(rows),
    }
