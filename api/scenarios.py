"""Snapshot a criterion, evaluate it off-grid, then apply or undo atomically."""

import re
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, insert, select
from sqlalchemy.dialects.postgresql import insert as upsert

from api.columns import Database, Reasoning, editable, reasoning_spec, version
from api.runs import Money
from shared.credentials import CredentialError
from shared.hashing import content_hash
from shared.models import (
    Cell,
    CellRun,
    Column,
    RecipeVersion,
    ResponseCache,
    Row,
    Run,
    Scenario,
)
from shared.provider_runtime import ProviderError
from shared.runs import inputs
from worker.reasoning import judge
from worker.research import Unsupported, research

router = APIRouter()


class Draft(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    criterion: Reasoning
    budget: Money = Decimal(0)


class Refresh(BaseModel):
    budget: Money
    row_ids: list[int] = Field(default_factory=list)


class Apply(BaseModel):
    segment: str | None = None


class PreviewMeter:
    def __init__(self, db, budget):
        self.db = db
        self.remaining = budget
        self.cost = Decimal(0)

    def call(self, step, ceiling, action):
        if ceiling > self.remaining:
            raise HTTPException(
                409, "Preview budget insufficient for next provider call"
            )
        try:
            result = action(self.db)
        except (ProviderError, CredentialError) as exc:
            raise HTTPException(422, str(exc)) from None
        self.remaining -= result.cost
        self.cost += result.cost
        return result


def snapshot(db, table_id):
    rows = db.scalars(select(Row).filter_by(table_id=table_id).order_by(Row.id)).all()
    cols = {
        c.name: c
        for c in db.scalars(
            select(Column).filter_by(table_id=table_id).order_by(Column.id)
        )
    }
    live = {}
    for result in db.scalars(
        select(CellRun)
        .join(Cell, Cell.latest_run_id == CellRun.id)
        .where(CellRun.table_id == table_id)
    ):
        live.setdefault(result.row_id, {})[result.column_id] = result
    stamp = content_hash(
        [[c.id, c.recipe_version_hash, c.params] for c in cols.values()]
        + [
            [
                r.id,
                r.inputs,
                r.segment_tags,
                sorted((k, v.id) for k, v in live.get(r.id, {}).items()),
            ]
            for r in rows
        ]
    )
    return rows, cols, live, stamp


def evaluate(db, scenario, budget, refresh=None):
    meta = scenario.versions
    rows, cols, live, stamp = snapshot(db, scenario.table_id)
    if meta["stamp"] != stamp:
        raise HTTPException(409, "Table changed. Create a fresh preview")
    target = cols[meta["column"]]
    spec = meta["spec"]
    deps = {name: cols[name].id for name in spec["depends_on"]}
    stage = {"version": meta["version"], "params": meta["params"], "deps": deps}
    meter = PreviewMeter(db, budget)
    existing = {
        (r.row_id, r.column_id): r
        for r in db.scalars(
            select(CellRun).filter_by(scenario_id=scenario.id).order_by(CellRun.id)
        )
    }
    rates = dict(
        db.execute(
            select(ResponseCache.provider, func.avg(ResponseCache.cost)).group_by(
                ResponseCache.provider
            )
        ).all()
    )
    specs = {k: db.get(RecipeVersion, cols[k].recipe_version_hash).spec for k in deps}
    details = []
    pending = []
    refresh_cost = Decimal(meta.get("refresh_cost", "0"))
    replay_cost = Decimal(meta.get("replay_cost", "0"))
    estimate = Decimal(0)
    unknown = 0
    reused = 0
    if refresh is not None:
        run = Run(
            table_id=scenario.table_id,
            scenario_id=scenario.id,
            scope={"rows": sorted(refresh)},
            budget=budget,
            status="refresh",
        )
        db.add(run)
        db.flush()

    for row in rows:
        original = live.get(row.id, {})
        current = original.get(target.id)
        before = bool(current and current.value)
        parents = original.copy()
        missing = []
        for name, cid in deps.items():
            item = cols[name]
            if (row.id, cid) in existing:
                parents[cid] = existing[row.id, cid]
            expected = inputs(
                row,
                {
                    "version": item.recipe_version_hash,
                    "params": item.params,
                    "deps": {},
                },
                specs[name],
                {},
            )[0]
            if cid in parents and parents[cid].input_hash != expected:
                del parents[cid]
            if cid in parents:
                reused += int(parents[cid] is original.get(cid))
                continue
            source = specs[name]
            if refresh is not None and row.id in refresh and item.kind == "research":
                start = meter.cost
                try:
                    value, ids = research(
                        db,
                        run,
                        row,
                        source,
                        {k: row.inputs.get(k) for k in source["inputs"]},
                        meter,
                        item.params,
                    )
                except Unsupported:
                    missing.append(name)
                else:
                    digest = inputs(
                        row,
                        {
                            "version": item.recipe_version_hash,
                            "params": item.params,
                            "deps": {},
                        },
                        source,
                        {},
                    )[0]
                    fact = CellRun(
                        row_id=row.id,
                        column_id=cid,
                        table_id=row.table_id,
                        scenario_id=scenario.id,
                        input_hash=digest,
                        recipe_version_hash=item.recipe_version_hash,
                        evidence_ids=ids,
                        cost=meter.cost - start,
                        value=value,
                        mode="refresh",
                        model=source.get("model"),
                    )
                    db.add(fact)
                    db.flush()
                    parents[cid] = fact
                refresh_cost += meter.cost - start
            else:
                missing.append(name)
            if cid not in parents:
                providers = {
                    "web": ["serper", source.get("provider")],
                    "pdl": ["pdl"],
                    "input": [],
                }.get(source.get("source"), ["unknown"])
                for provider in providers:
                    if provider not in rates:
                        unknown += 1
                    else:
                        estimate += rates[provider]
        digest, _, facts = inputs(row, stage, spec, parents)
        values = {name: fact.value for name, fact in facts.items()}
        previous = existing.get((row.id, target.id))
        after = None
        mode = "refresh"
        if not missing:
            if previous and previous.input_hash == digest:
                after, mode = previous.value, previous.mode
            else:
                start = meter.cost
                try:
                    after, mode = judge(spec, meta["params"], values, meter)
                except (ValueError, TypeError, Unsupported):
                    raise HTTPException(
                        422, "Criterion incompatible with stored facts"
                    ) from None
                replay_cost += meter.cost - start
                pending.append(
                    {
                        "row_id": row.id,
                        "column_id": target.id,
                        "table_id": row.table_id,
                        "scenario_id": scenario.id,
                        "recipe_version_hash": meta["version"],
                        "input_hash": digest,
                        "value": after,
                        "mode": mode,
                        "model": spec.get("model"),
                        "cost": meter.cost - start,
                        "evidence_ids": sorted(
                            {i for f in facts.values() for i in f.evidence_ids}
                        ),
                    }
                )
        change = (
            "refresh"
            if missing
            else "kept"
            if before and after
            else "dropped"
            if before
            else "new"
            if after
            else "out"
        )
        details.append(
            {
                "row_id": row.id,
                "key": row.row_key,
                "before": before,
                "after": after,
                "change": change,
                "facts": values,
                "missing": missing,
                "mode": mode,
                "criterion": spec.get("formula") or spec.get("prompt"),
            }
        )
    if pending:
        db.execute(insert(CellRun), pending)
    if refresh is not None:
        run.status = "completed"
        run.checkpoint = {"spent": str(meter.cost)}
    summary = {
        k: sum(r["change"] == k for r in details)
        for k in ("kept", "new", "dropped", "refresh", "out")
    }
    summary.update(
        total=len(rows),
        before=sum(r["before"] for r in details),
        after=sum(r["after"] is True for r in details),
        reused_pct=round(100 * reused / max(1, len(rows) * len(deps)), 2),
        formula_cost="0",
        replay_cost=str(replay_cost),
        refresh_cost=str(refresh_cost),
        refresh_estimate=None if unknown else str(estimate),
    )
    scenario.versions = {
        **meta,
        "details": details,
        "summary": summary,
        "replay_cost": str(replay_cost),
        "refresh_cost": str(refresh_cost),
    }
    db.commit()
    return report(scenario)


def report(s):
    m = s.versions
    return {
        "id": s.id,
        "table_id": s.table_id,
        "name": s.name,
        "status": s.status,
        "column": m["column"],
        "spec": m["spec"],
        "params": m["params"],
        "summary": m["summary"],
        "rows": m["details"],
    }


def get(db, sid, lock=False):
    s = db.get(Scenario, sid, with_for_update=lock)
    if not s:
        raise HTTPException(404, "Unknown scenario")
    if lock:
        editable(db, s.table_id)
    return s


@router.post("/tables/{table_id}/simulate")
def simulate(table_id: int, body: Draft, db: Database):
    editable(db, table_id)
    _, cols, _, stamp = snapshot(db, table_id)
    target = cols.get(body.criterion.name)
    if not target or target.kind != "reasoning":
        raise HTTPException(422, "Choose a reasoning column")
    spec = reasoning_spec(body.criterion, cols)
    for dep in spec["depends_on"]:
        if cols[dep].kind != "research":
            raise HTTPException(422, "Choose direct research facts for simulation")
    draft = Scenario(
        table_id=table_id,
        name=body.name,
        versions={
            "column": target.name,
            "stamp": stamp,
            "spec": spec,
            "version": version(db, spec),
            "params": body.criterion.params,
            "base_version": target.recipe_version_hash,
            "base_params": target.params,
        },
    )
    db.add(draft)
    db.flush()
    return evaluate(db, draft, body.budget)


@router.get("/scenarios/compare")
def compare(db: Database, ids: Annotated[list[int], Query(min_length=2)]):
    results = [report(get(db, i)) for i in ids]
    if len({(r["table_id"], r["column"]) for r in results}) != 1:
        raise HTTPException(422, "Compare the same table and criterion")
    return results


@router.get("/scenarios/{sid}")
def read(sid: int, db: Database):
    return report(get(db, sid))


@router.post("/scenarios/{sid}/refresh")
def refresh(sid: int, body: Refresh, db: Database):
    s = get(db, sid, True)
    if s.status != "draft":
        raise HTTPException(409, "Already applied")
    missing = {r["row_id"] for r in s.versions["details"] if r["missing"]}
    return evaluate(
        db,
        s,
        body.budget,
        missing.intersection(body.row_ids) if body.row_ids else missing,
    )


@router.post("/scenarios/{sid}/apply")
def apply(sid: int, body: Apply, db: Database):
    s = get(db, sid, True)
    m = s.versions
    rows, cols, live, stamp = snapshot(db, s.table_id)
    if s.status != "draft" or m["stamp"] != stamp:
        raise HTTPException(409, "Preview stale or already applied")
    chosen = {r.id for r in rows if not body.segment or body.segment in r.segment_tags}
    if not chosen or any(r["missing"] and r["row_id"] in chosen for r in m["details"]):
        raise HTTPException(409, "Empty selection or missing facts. Refresh first")
    changes = []
    pointers = []
    for result in db.scalars(select(CellRun).filter_by(scenario_id=sid)):
        if result.row_id not in chosen:
            continue
        old = live.get(result.row_id, {}).get(result.column_id)
        changes.append([result.row_id, result.column_id, old.id if old else None])
        pointers.append(
            {
                "row_id": result.row_id,
                "column_id": result.column_id,
                "latest_run_id": result.id,
            }
        )
    point(db, pointers)
    target = cols[m["column"]]
    if not body.segment:
        target.recipe_version_hash = m["version"]
        target.params = m["params"]
    db.flush()
    s.status = "applied"
    s.versions = {**m, "undo": changes, "applied_stamp": snapshot(db, s.table_id)[-1]}
    db.commit()
    return {"status": "applied", "rows": len(chosen)}


def point(db, pointers):
    for index in range(0, len(pointers), 1000):
        stmt = upsert(Cell).values(pointers[index : index + 1000])
        db.execute(
            stmt.on_conflict_do_update(
                index_elements=[Cell.row_id, Cell.column_id],
                set_={"latest_run_id": stmt.excluded.latest_run_id},
            )
        )


@router.post("/scenarios/{sid}/undo")
def undo(sid: int, db: Database):
    s = get(db, sid, True)
    m = s.versions
    _, cols, _, stamp = snapshot(db, s.table_id)
    if s.status != "applied" or stamp != m["applied_stamp"]:
        raise HTTPException(409, "Cannot undo after intervening edits")
    pointers = []
    for row, col, old in m["undo"]:
        if old is None:
            db.execute(delete(Cell).filter_by(row_id=row, column_id=col))
        else:
            pointers.append({"row_id": row, "column_id": col, "latest_run_id": old})
    point(db, pointers)
    target = cols[m["column"]]
    target.recipe_version_hash = m["base_version"]
    target.params = m["base_params"]
    s.status = "draft"
    db.commit()
    return {"status": "draft"}


class Proposal(BaseModel):
    column: str
    text: str = Field(max_length=200)


@router.post("/tables/{table_id}/propose")
def propose(table_id: int, body: Proposal, db: Database):
    """Translate a numeric threshold into a read-only suggestion for confirmation."""
    cols = {c.name: c for c in db.scalars(select(Column).filter_by(table_id=table_id))}
    match = re.fullmatch(
        r"(at least|at most|over|under) ([0-9]{1,12}) ([A-Za-z][A-Za-z_0-9]*)",
        body.text.strip(),
    )
    if not match or body.column not in cols or cols[body.column].kind != "reasoning":
        raise HTTPException(422, "Choose a criterion and try 'at least 500 employees'")
    phrase, n, fact = match.groups()
    op = {"at least": ">=", "at most": "<=", "over": ">", "under": "<"}[phrase]
    criterion = Reasoning(name=body.column, formula=f"{fact} {op} {int(n)}")
    reasoning_spec(criterion, cols)
    return criterion.model_dump(exclude_unset=True)
