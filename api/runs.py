from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import any_, select
from sqlalchemy.orm import Session

from api.contracts import RunInfo
from api.views import Predicate, ViewQuery, apply_query
from shared.db import get_session
from shared.models import Column, Job, Receipt, Row, Run, Table, UsageCharge
from shared.runs import (
    PlanError,
    SegmentConflict,
    enqueue,
    plan,
    reserved,
    row_stage,
    start,
)
from shared.sandbox import enabled
from shared.usage import settle
from shared.workspaces import recipe_spec

router = APIRouter()
Database = Annotated[Session, Depends(get_session)]
Money = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=8)]


class Limits(BaseModel):
    budget: Money
    cell_budget: Money


class Selection(BaseModel):
    first: int | None = Field(None, ge=1, le=1000000)
    only: Literal["all", "blank", "failed"] = "all"
    run_if: list[Predicate] = Field(default_factory=list, max_length=12)
    max_age_days: int = Field(30, ge=0, le=36500)
    refresh_before: AwareDatetime | None = None
    column_ids: list[int] = Field(default_factory=list)
    row_ids: list[int] = Field(default_factory=list)


class Start(Limits, Selection):
    sample_size: int = Field(default=10, ge=1)
    failure_threshold: float = Field(default=0.5, ge=0, le=1)


def choose(db, table, body):
    """Resolve the same row and cell set for estimation and execution."""
    stages = plan(db, table.id, body.column_ids)
    ids = select(Row.id).where(Row.table_id == table.id)
    if body.row_ids:
        chosen = set(body.row_ids)
        ids = ids.where(Row.id == any_(list(chosen)))
        if len(db.scalars(ids).all()) != len(chosen):
            raise PlanError("Unknown row")
    columns = []
    if body.run_if or body.only != "all":
        columns = [
            {"id": cid, "value_type": None}
            for cid in db.scalars(select(Column.id).filter_by(table_id=table.id))
        ]
    if body.run_if:
        ids = apply_query(ids, ViewQuery(filters=body.run_if), table, columns)
    if body.only == "all":
        return stages, db.scalars(ids.order_by(Row.id).limit(body.first)).all()
    eligible = db.scalars(ids.order_by(Row.id)).all()

    # Match cells independently. A failure in one column never selects its
    # healthy neighbours. Prerequisites only run for an eligible target.
    targets = set(body.column_ids or [s["id"] for s in stages])
    matched = {}
    for stage in stages:
        cid = stage["id"]
        rule = Predicate(column_id=cid, op=body.only)
        query = apply_query(
            select(Row.id).filter_by(table_id=table.id),
            ViewQuery(filters=[rule]),
            table,
            columns,
        )
        matched[cid] = set(db.scalars(query))
        if body.only == "failed" and stage["all_deps"]:
            retried = set().union(*(matched[d] for d in stage["all_deps"]))
            if retried and recipe_spec(db, stage["version"]).get("type") == "reasoning":
                blank = Predicate(column_id=cid, op="blank")
                missing = apply_query(
                    select(Row.id).filter_by(table_id=table.id),
                    ViewQuery(filters=[blank]),
                    table,
                    columns,
                )
                if stage["segment_rules"]:
                    rows = db.scalars(
                        select(Row)
                        .where(Row.id == any_(list(retried)))
                        .where(Row.id.in_(missing))
                    )
                    for row in rows:
                        try:
                            deps = row_stage(stage, row)["deps"].values()
                        except SegmentConflict:
                            continue
                        if any(row.id in matched[d] for d in deps):
                            matched[cid].add(row.id)
                else:
                    matched[cid].update(retried.intersection(db.scalars(missing)))
    candidates = set().union(*(matched[c] for c in targets))
    selected = [rid for rid in eligible if rid in candidates][: body.first]
    needed = {s["id"]: set(selected) if s["id"] in targets else set() for s in stages}
    for stage in reversed(stages):
        cid = stage["id"]
        picked = needed[cid] & matched[cid]
        stage["selected_rows"] = sorted(picked)
        for dep in stage["all_deps"]:
            needed[dep].update(picked)
    return stages, selected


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
        run = start(
            db,
            table_id,
            body.model_dump(mode="json"),
            choose_rows=lambda table: choose(db, table, body),
        )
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
                # The codes in `failures` hold no space. These are the older sentences.
                .where(
                    Job.run_id == run_id,
                    Job.status == "failed",
                    Job.reason.contains(" "),
                )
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
    if action == "stop" and (
        run.status == "running"
        or (
            run.status == "paused"
            and run.scope.get("automatic")
            and run.checkpoint.get("reason") == "daily budget"
        )
    ):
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
        if "columns" in run.checkpoint or not db.scalar(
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
    """Estimate costs from model history or configured rates (rough=true for assumed token counts). estimated_cost expects the first usable service of each column to answer, and highest_cost counts all of them. Local answers and memory hits are free. Unknown totals return null."""
    from shared.memory import matching, needs_update
    from shared.runs import allowed, blank_input, inputs, latest, reusable_results
    from shared.sandbox import ProviderMode
    from shared.targets import RunPrices

    table = db.get(Table, table_id, populate_existing=True)
    if not table:
        raise HTTPException(404, "Unknown table")
    try:
        stages, ids = choose(db, table, body)
    except PlanError as exc:
        raise HTTPException(422, str(exc)) from None
    mode = ProviderMode()
    mode.test_mode = enabled(db)
    prices = RunPrices(db, mode)
    picks = {s["id"]: set(s["selected_rows"]) for s in stages if "selected_rows" in s}
    count = sum(len(s.get("selected_rows", ids)) for s in stages)
    hits = unknown = 0
    total = highest = Decimal(0)
    specs = {
        version: recipe_spec(db, version)
        for s in stages
        for version in [s["version"], *s["segment_deps"]]
    }
    for offset in range(0, len(ids), 1000):
        group = ids[offset : offset + 1000]
        rows = db.scalars(select(Row).where(Row.id.in_(group))).all()
        history = latest(db, group, [s["id"] for s in stages])
        for stage in stages:
            selected = picks.get(stage["id"])
            batch = rows if selected is None else [r for r in rows if r.id in selected]
            if not batch:
                continue
            spec = specs[stage["version"]]
            stage["test_mode"] = mode.test_mode
            memory = (
                matching(
                    db, spec, stage["params"], batch, mode.test_mode, body.max_age_days
                )
                if spec.get("type") == "research" and not body.refresh_before
                else {}
            )
            pending = {}
            recipes = {}
            for row in batch:
                current = history.get(row.id, {}).get(stage["id"])
                if not allowed(stage, row, history.get(row.id, {})) or (
                    current and current.corrected
                ):
                    continue
                try:
                    effective = row_stage(stage, row)
                except SegmentConflict:
                    continue
                recipes[row.id] = specs[effective["version"]]
                digest, fields, _ = inputs(
                    row, effective, recipes[row.id], history.get(row.id, {})
                )
                if recipes[row.id].get("source") == "ai" and blank_input(fields):
                    continue
                if (
                    selected is None
                    and current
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
                if not body.refresh_before and selected is None
                else {}
            )
            for rid in pending.keys() - local.keys():
                if rid in memory:
                    hits += 1
                    continue
                amounts = prices.cell(recipes[rid])
                if amounts is None:
                    unknown += 1
                else:
                    total += amounts[0]
                    highest += amounts[1]
    return {
        **({"rough": True} if prices.rough and not unknown else {}),
        "memory_hits": hits,
        "estimated_cost": None if unknown else str(total),
        "highest_cost": None if unknown else str(highest),
        "unpriced_cells": unknown,
        "rows": len(ids),
        "cells": count,
    }
