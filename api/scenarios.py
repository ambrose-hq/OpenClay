"""Snapshot a criterion, evaluate it off-grid, then apply or undo atomically."""

import re
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, insert, select
from sqlalchemy.dialects.postgresql import insert as upsert
from sqlalchemy.orm import Session

from api.columns import Database, Reasoning, editable, reasoning_spec, version
from api.contracts import ScenarioReport
from api.limits import one_of_few
from api.runs import Money
from shared.changes import explain
from shared.credentials import CredentialError
from shared.formulas import formula_value, partial_answer
from shared.hashing import content_hash
from shared.memory import copy_fact, matching, needs_update, provenance
from shared.models import (
    Cell,
    CellRun,
    Column,
    Row,
    Run,
    Scenario,
)
from shared.provider_runtime import Disallowed, LostResponse, ProviderError
from shared.runs import SegmentConflict, inputs, latest, segment_rule
from shared.samples import sample_date
from shared.sandbox import ProviderMode, enabled
from shared.similar import examples
from shared.targets import ResearchPrices, alternatives, tipping_points
from shared.usage import MonthlyLimit, provider_for, reserve, settle
from shared.workspaces import recipe_spec, workspace_id
from worker.reasoning import judge
from worker.research import Unsupported, research

router = APIRouter()


class Draft(BaseModel):
    max_age_days: int = Field(30, ge=0, le=36500)
    target_count: int | None = Field(None, ge=1, le=1000000)
    name: str = Field(min_length=1, max_length=150)
    criterion: Reasoning
    budget: Money = Decimal(0)


class Refresh(BaseModel):
    budget: Money
    row_ids: list[int] = Field(default_factory=list)


class Apply(BaseModel):
    segment: str | None = None


class PreviewFailed(HTTPException, ProviderError):
    """Skipped where a source is optional. Anywhere else it ends the request."""

    def __init__(self, message, cost):
        HTTPException.__init__(self, 422, message)
        self.cost = cost


class PreviewDisallowed(PreviewFailed, Disallowed):
    """Keep a robots.txt refusal recognisable, so no other reader is tried."""


class PreviewMeter(ProviderMode):
    def __init__(self, db, budget, *, sample=False):
        self.sample = sample
        self.test_mode = not sample and enabled(db)
        self.db = db
        self.remaining = budget
        self.cost = Decimal(0)

    @property
    def start_cost(self):
        return self.cost  # One meter covers many cells.

    def affords(self, step, ceiling):
        return ceiling <= self.remaining

    def call(self, step, ceiling, action, *, receipt=None):
        if self.sample:
            raise HTTPException(409, "Use a formula with the sample's saved facts")
        if ceiling > self.remaining:
            raise HTTPException(
                409, "Preview budget insufficient for next provider call"
            )
        # Keep spend even if a later step causes the preview to roll back.
        with Session(
            self.db.get_bind(),
            info={"workspace_id": workspace_id(self.db)},
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        ) as ledger:
            try:
                charge = reserve(
                    ledger, self.column_name, provider_for(step, self.provider), ceiling
                )
                if receipt is not None:
                    receipt.cost = ceiling
                    receipt.status = "pending"
                    ledger.add(receipt)
                ledger.commit()
            except MonthlyLimit:
                raise HTTPException(409, "Client monthly cap reached") from None
            try:
                result = action(ledger)
            except (ProviderError, CredentialError) as exc:
                # Previews have no job to resolve. Count ambiguous calls at ceiling.
                lost = isinstance(exc, LostResponse)
                cost = ceiling if lost else getattr(exc, "cost", Decimal(0))
                if isinstance(exc, CredentialError) and charge is not None:
                    ledger.delete(charge)
                elif isinstance(exc, ProviderError):
                    settle(charge, cost)
                if receipt is not None:
                    receipt.status = "unknown" if lost else "failed"
                    receipt.cost = cost
                ledger.commit()
                self.remaining -= cost
                self.cost += cost
                if isinstance(exc, Disallowed):
                    raise PreviewDisallowed(str(exc), exc.cost) from None
                if isinstance(exc, ProviderError):
                    raise PreviewFailed(str(exc), exc.cost) from None
                raise HTTPException(422, str(exc)) from None
            settle(charge, result.cost)
            if receipt is not None:
                receipt.cost = result.cost
            ledger.commit()
        self.remaining -= result.cost
        self.cost += result.cost
        return result


def snapshot(db, table_id):
    rows = db.execute(
        select(Row.id, Row.table_id, Row.row_key, Row.inputs, Row.segment_tags)
        .where(Row.table_id == table_id)
        .order_by(Row.id)
    ).all()
    cols = {
        c.name: c
        for c in db.scalars(
            select(Column).filter_by(table_id=table_id).order_by(Column.id)
        )
    }
    live = latest(db, None, [c.id for c in cols.values()])
    stamp = content_hash(
        [
            [c.id, c.recipe_version_hash, c.params, *c.segment_rules]
            for c in cols.values()
        ]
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
    return rows, cols, live, content_hash(["test", stamp]) if enabled(db) else stamp


def corrections_stamp(memory):
    return content_hash(
        sorted(
            (name, rid, fact.id)
            for name, entries in memory.items()
            for rid, fact in entries.items()
            if fact.kind == "corrected"
        )
    )


def verify_corrections(meta, memory):
    stamp = corrections_stamp(memory)
    if meta.get("corrections_stamp", stamp) != stamp:
        raise HTTPException(409, "Company corrections changed. Create a fresh preview")
    return stamp


def expected_hash(row, column, spec, test_mode):
    return inputs(
        row,
        {
            "version": column.recipe_version_hash,
            "test_mode": test_mode,
            "params": column.params,
            "deps": {},
        },
        spec,
        {},
    )[0]


def is_current(db, row, column, cols, facts, test_mode, recipes, checked):
    """Share validation between the baseline and proposed rule on this row."""
    if column.id not in checked:
        checked[column.id] = False
        checked[column.id] = matches_row(
            db, row, column, cols, facts, test_mode, recipes, checked
        )
    return checked[column.id]


def matches_row(db, row, column, cols, facts, test_mode, recipes, checked):
    """Whether a worked-out answer still matches its recipe and everything it was made from."""
    fact = facts.get(column.id)
    if fact is None:
        return False
    if fact.corrected:
        return True
    try:
        rule = segment_rule(column.segment_rules, row.segment_tags)
    except SegmentConflict:
        return False
    version = rule["recipe_version_hash"] if rule else column.recipe_version_hash
    params = rule["params"] if rule else column.params
    if version not in recipes:
        recipes[version] = recipe_spec(db, version)
    spec = recipes[version]
    names = spec.get("depends_on", [])
    if any(name not in cols for name in names):
        return False
    stage = {
        "version": version,
        "test_mode": test_mode,
        "params": params,
        "deps": {name: cols[name].id for name in names},
    }
    return fact.input_hash == inputs(row, stage, spec, facts)[0] and all(
        is_current(db, row, cols[name], cols, facts, test_mode, recipes, checked)
        for name in names
        if cols[name].id in facts
    )


def evaluate(db, scenario, budget, snapshot_data, refresh=None):
    meta = scenario.versions
    rows, cols, live, stamp = snapshot_data
    if meta["stamp"] != stamp or meta["column"] not in cols:
        raise HTTPException(409, "Table changed. Create a fresh preview")
    target = cols[meta["column"]]
    spec = meta["spec"]
    deps = {name: cols[name].id for name in spec["depends_on"]}
    stage = {"version": meta["version"], "params": meta["params"], "deps": deps}
    sample = bool(sample_date(db, scenario.table_id))
    meter = PreviewMeter(db, budget, sample=sample)
    stage["test_mode"] = meter.test_mode
    existing = {
        (r.row_id, r.column_id): r
        for r in db.scalars(
            select(CellRun).filter_by(scenario_id=scenario.id).order_by(CellRun.id)
        )
    }
    prices = ResearchPrices(db, meter)
    specs = {k: recipe_spec(db, cols[k].recipe_version_hash) for k in deps}
    baseline = {
        version: recipe_spec(db, version)
        for version in {target.recipe_version_hash}
        | {rule["recipe_version_hash"] for rule in target.segment_rules}
    }
    recipes = {}
    details = []
    pending = []
    refresh_cost = Decimal(meta.get("refresh_cost", "0"))
    replay_cost = Decimal(meta.get("replay_cost", "0"))
    estimate = Decimal(0)
    unknown = 0
    reused = 0
    memory = {
        k: {} if sample else matching(
            db,
            source,
            cols[k].params,
            rows,
            meter.test_mode,
            meta.get("max_age_days", 30),
        )
        for k, source in specs.items()
    }
    correction_state = verify_corrections(meta, memory)
    memory_hits = 0
    run = None
    if refresh is not None:
        if sample:
            raise HTTPException(409, "The sample uses saved facts only")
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
        checked = {}
        current = original.get(target.id)
        before = bool(current and current.value)
        # A tag edit may change the effective rule before the next normal run.
        # Re-evaluate local formulas only. Never charge to reconstruct a baseline.
        try:
            rule = segment_rule(target.segment_rules, row.segment_tags)
        except SegmentConflict:
            before_rule = "conflict"
        else:
            before_rule = f"segment {rule['segment']}" if rule else "default"
            prior = baseline[
                rule["recipe_version_hash"] if rule else target.recipe_version_hash
            ]
            if "formula" in prior and not (current and current.corrected):
                try:
                    facts = {}
                    for name in prior["depends_on"]:
                        column = cols[name]
                        fact = original.get(column.id)
                        if fact is None:
                            continue
                        if column.kind == "research" and not fact.corrected:
                            if name not in specs:
                                specs[name] = recipe_spec(
                                    db, column.recipe_version_hash
                                )
                            if not (
                                is_current(
                                    db,
                                    row,
                                    column,
                                    cols,
                                    original,
                                    meter.test_mode,
                                    recipes,
                                    checked,
                                )
                                if specs[name].get("depends_on")
                                else fact.input_hash
                                == expected_hash(
                                    row, column, specs[name], meter.test_mode
                                )
                            ):
                                continue
                        facts[name] = fact.value
                    params = rule["params"] if rule else target.params
                    before = formula_value(prior["formula"], {**facts, **params})
                except (KeyError, TypeError, ValueError):
                    pass
        parents = original.copy()
        missing = []
        pinned = bool(current and current.corrected)
        for name, cid in deps.items():
            if pinned:
                continue
            item = cols[name]
            if (row.id, cid) in existing:
                parents[cid] = existing[row.id, cid]
            expected = expected_hash(row, item, specs[name], meter.test_mode)
            if cid in parents and not (
                is_current(
                    db, row, item, cols, original, meter.test_mode, recipes, checked
                )
                if specs[name].get("depends_on")
                else parents[cid].corrected or parents[cid].input_hash == expected
            ):
                del parents[cid]
            saved = memory[name].get(row.id)
            if needs_update(parents.get(cid), saved):
                del parents[cid]
            if cid in parents:
                if (parents[cid].change or {}).get("memory"):
                    memory_hits += 1
                reused += int(parents[cid] is original.get(cid))
                continue
            source = specs[name]
            if saved:
                if run is None:
                    run = Run(
                        table_id=scenario.table_id,
                        scenario_id=scenario.id,
                        scope={"test_mode": meter.test_mode},
                        budget=0,
                        status="refresh",
                    )
                    db.add(run)
                    db.flush()
                value, ids = copy_fact(db, saved, row, run, source)
                fact = CellRun(
                    change={
                        **explain(db, original.get(cid), ids),
                        "memory": provenance(saved),
                    },
                    row_id=row.id,
                    column_id=cid,
                    table_id=row.table_id,
                    scenario_id=scenario.id,
                    input_hash=expected,
                    recipe_version_hash=item.recipe_version_hash,
                    evidence_ids=ids,
                    cost=0,
                    value=value,
                    mode="refresh",
                    model=saved.model,
                )
                db.add(fact)
                db.flush()
                parents[cid] = fact
                memory_hits += 1
                reused += 1
            elif refresh is not None and row.id in refresh and item.kind == "research":
                if source.get("depends_on") or source["source"] in ("ai", "http"):
                    raise HTTPException(409, f"Run {name} in the table first")
                if source.get("mobile_numbers") and not meter.test_mode:
                    raise HTTPException(
                        409,
                        f"Run {name} in the table first. Mobile numbers take minutes to find",
                    )
                start = meter.cost
                try:
                    meter.column_name = item.name
                    meter.provider = source.get("provider")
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
                    fact = CellRun(
                        change=explain(db, original.get(cid), ids),
                        row_id=row.id,
                        column_id=cid,
                        table_id=row.table_id,
                        scenario_id=scenario.id,
                        input_hash=expected,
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
        digest, _, facts = inputs(row, stage, spec, parents)
        values = {name: fact.value for name, fact in facts.items()}
        # Missing inputs only require a refresh when they can change the answer.
        if missing and partial_answer(spec, meta["params"], values) is not None:
            missing = []
        if not meter.test_mode:
            for name in missing:
                amount = prices.estimate([specs[name]])
                if amount is None:
                    unknown += 1
                else:
                    estimate += amount
        previous = existing.get((row.id, target.id), current)
        after = None
        mode = "refresh"
        if pinned:
            after, mode = current.value, "correction"
        elif not missing:
            if previous and previous.input_hash == digest:
                after, mode = previous.value, previous.mode
            else:
                start = meter.cost
                try:
                    meter.column_name = target.name
                    meter.provider = spec.get("provider")
                    after, mode = judge(
                        spec,
                        meta["params"],
                        values,
                        meter,
                        examples(db, row, target.name, values, spec, meta["version"]),
                    )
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
                        "change": explain(db, current, [], criteria=True),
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
                "before_rule": before_rule,
                "after": after,
                "change": change,
                "facts": values,
                "missing": missing,
                "mode": mode,
                "criterion": spec.get("formula") or spec.get("prompt"),
            }
        )
    if pending:
        db.execute(insert(CellRun).values(workspace_id=workspace_id(db)), pending)
    if run is not None:
        run.status = "completed"
        run.checkpoint = {"spent": str(meter.cost)}
    summary = {
        k: sum(r["change"] == k for r in details)
        for k in ("kept", "new", "dropped", "refresh", "out")
    }
    summary.update(
        memory_hits=memory_hits,
        replaced_segments=[
            {
                "segment": rule["segment"],
                "rows": sum(rule["segment"] in row.segment_tags for row in rows),
            }
            for rule in target.segment_rules
        ],
        total=len(rows),
        before=sum(r["before"] is True for r in details),
        after=sum(r["after"] is True for r in details),
        reused_pct=round(100 * reused / max(1, len(rows) * len(deps)), 2),
        formula_cost="0",
        replay_cost=str(replay_cost),
        refresh_cost=str(refresh_cost),
        refresh_estimate=None if unknown else str(estimate),
    )
    summary["tipping_points"] = tipping_points(spec, meta["params"], details)
    if target := meta.get("target_count"):
        summary["target_count"] = target
        summary["options"] = alternatives(
            target, summary["after"], details, spec, meta["params"], specs, prices
        )
    scenario.versions = {
        **meta,
        "corrections_stamp": correction_state,
        "details": details,
        "summary": summary,
        "replay_cost": str(replay_cost),
        "refresh_cost": str(refresh_cost),
    }
    output = report(scenario)
    db.commit()
    return output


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
    s = db.get(Scenario, sid, populate_existing=True, with_for_update=lock)
    if not s:
        raise HTTPException(404, "Unknown scenario")
    if lock:
        editable(db, s.table_id)
    return s


@router.post("/tables/{table_id}/simulate", response_model=ScenarioReport, dependencies=[Depends(one_of_few)])
def simulate(table_id: int, body: Draft, db: Database):
    """Preview a criterion with numeric tipping points and optional target alternatives."""
    editable(db, table_id)
    snapshot_data = snapshot(db, table_id)
    _, cols, _, stamp = snapshot_data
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
            "target_count": body.target_count,
            "max_age_days": body.max_age_days,
            "stamp": stamp,
            "spec": spec,
            "version": version(db, spec),
            "params": body.criterion.params,
            "base_version": target.recipe_version_hash,
            "base_params": target.params,
            "base_segment_rules": target.segment_rules,
        },
    )
    db.add(draft)
    db.flush()
    return evaluate(db, draft, body.budget, snapshot_data)


@router.get("/scenarios/compare", response_model=list[ScenarioReport])
def compare(db: Database, ids: Annotated[list[int], Query(min_length=2)]):
    if len(set(ids)) != len(ids):
        raise HTTPException(422, "Choose distinct scenarios")
    scenarios = [get(db, i) for i in ids]
    if len({(s.table_id, s.versions["column"]) for s in scenarios}) != 1:
        raise HTTPException(422, "Compare the same table and criterion")
    if len({s.versions["stamp"] for s in scenarios}) != 1:
        raise HTTPException(409, "Create previews from the same table snapshot")
    return [report(s) for s in scenarios]


@router.get("/scenarios/{sid}", response_model=ScenarioReport)
def read(sid: int, db: Database):
    return report(get(db, sid))


@router.post("/scenarios/{sid}/refresh", response_model=ScenarioReport, dependencies=[Depends(one_of_few)])
def refresh(sid: int, body: Refresh, db: Database):
    s = get(db, sid, True)
    if s.status != "draft":
        raise HTTPException(409, "Already applied")
    missing = {r["row_id"] for r in s.versions["details"] if r["missing"]}
    return evaluate(
        db,
        s,
        body.budget,
        snapshot(db, s.table_id),
        missing.intersection(body.row_ids) if body.row_ids else missing,
    )


@router.post("/scenarios/{sid}/apply")
def apply(sid: int, body: Apply, db: Database):
    s = get(db, sid, True)
    m = s.versions
    rows, cols, live, stamp = snapshot(db, s.table_id)
    if s.status != "draft" or m["stamp"] != stamp or m["column"] not in cols:
        raise HTTPException(409, "Preview stale or already applied")
    chosen = {r.id for r in rows if not body.segment or body.segment in r.segment_tags}
    if not chosen or any(r["missing"] and r["row_id"] in chosen for r in m["details"]):
        raise HTTPException(409, "Empty selection or missing facts. Refresh first")
    target = cols[m["column"]]
    if "corrections_stamp" in m and not sample_date(db, s.table_id):
        mode = enabled(db)
        verify_corrections(
            m,
            {
                name: matching(
                    db,
                    recipe_spec(db, cols[name].recipe_version_hash),
                    cols[name].params,
                    rows,
                    mode,
                    m.get("max_age_days", 30),
                )
                for name in m["spec"]["depends_on"]
            },
        )
    if body.segment:
        rules = [
            rule for rule in target.segment_rules if rule["segment"] != body.segment
        ]
        rules.append(
            {
                "segment": body.segment,
                "recipe_version_hash": m["version"],
                "params": m["params"],
            }
        )
        conflicts = []
        for row in rows:
            if row.id in chosen:
                try:
                    segment_rule(rules, row.segment_tags)
                except SegmentConflict:
                    conflicts.append(row.row_key)
        if conflicts:
            raise HTTPException(
                409, "Conflicting segment rules for " + ", ".join(conflicts)
            )
        target.segment_rules = rules
    else:
        target.segment_rules = []
        target.recipe_version_hash = m["version"]
        target.params = m["params"]
    changes = []
    pointers = []
    selected = (
        select(CellRun)
        .filter_by(scenario_id=sid)
        .distinct(CellRun.row_id, CellRun.column_id)
        .order_by(CellRun.row_id, CellRun.column_id, CellRun.id.desc())
    )
    for result in db.scalars(selected):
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
    db.flush()
    s.status = "applied"
    s.versions = {
        **m,
        "undo": changes,
        "applied_segment": body.segment,
        "applied_rows": sorted(chosen) if body.segment else [],
        "applied_stamp": snapshot(db, s.table_id)[-1],
    }
    db.commit()
    return {"status": "applied", "rows": len(chosen)}


def point(db, pointers):
    for index in range(0, len(pointers), 1000):
        stmt = upsert(Cell).values(
            [
                dict(p, workspace_id=workspace_id(db))
                for p in pointers[index : index + 1000]
            ]
        )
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
    if s.status != "applied" or stamp != m["applied_stamp"] or m["column"] not in cols:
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
    target.segment_rules = m.get("base_segment_rules", [])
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
