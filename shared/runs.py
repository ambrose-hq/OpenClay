"""Queue independent columns together. Each column waits for all its dependencies."""

from datetime import datetime
from functools import lru_cache
from graphlib import CycleError, TopologicalSorter
from itertools import zip_longest

from sqlalchemy import delete, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from shared import lookups, reasons
from shared.calculation import calculate, parse
from shared.events import end_run
from shared.formulas import partial_answer
from shared.hashing import content_hash, input_hash
from shared.memory import matching, needs_update
from shared.models import Cell, CellRun, Column, Job, Row, Run, Table
from shared.samples import sample_date
from shared.sandbox import enabled
from shared.workspaces import recipe_spec, workspace_id

BATCH = 250
# In a recipe that only got new column names: the version its answers were made
# with, and the name that each column had then.
RENAMED = "renamed"


class PlanError(Exception):
    pass


class SegmentConflict(Exception):
    pass


def segment_rule(rules, tags):
    match = None
    for rule in rules:
        if rule["segment"] not in tags:
            continue
        if match and (
            rule["recipe_version_hash"] != match["recipe_version_hash"]
            or rule["params"] != match["params"]
        ):
            raise SegmentConflict("conflicting segment rules")
        match = rule
    return match


def row_stage(stage, row):
    rule = segment_rule(stage.get("segment_rules", []), row.segment_tags)
    if not rule:
        return stage
    version = rule["recipe_version_hash"]
    return {
        "version": version,
        "params": rule["params"],
        "deps": stage["segment_deps"][version],
        "segment": rule["segment"],
        "test_mode": stage.get("test_mode", False),
    }


def allowed(stage, row, history, blocked=()):
    """Only a boolean true authorizes this cell. A failed refresh hides its old answer."""
    if not stage.get("run_if"):
        return True
    facts = {
        **row.inputs,
        **{
            name: history[cid].value
            for name, cid in stage["condition_deps"].items()
            if cid in history and (row.id, cid) not in blocked
        },
    }
    try:
        return calculate(stage["run_if"], facts) is True
    except (TypeError, ValueError, IndexError):
        return False


def plan(db: Session, table_id: int, requested: list[int], *, recipes=None):
    if recipes is None:
        recipes = {}
    columns = db.scalars(
        select(Column).filter_by(table_id=table_id).order_by(Column.id)
    ).all()
    names = {col.name: col.id for col in columns}

    def dependencies(version):
        if version not in recipes:
            recipes[version] = recipe_spec(db, version)
        deps = recipes[version].get("depends_on", [])
        if not isinstance(deps, list) or any(
            not isinstance(d, str) or d not in names for d in deps
        ):
            raise PlanError("Unknown column dependency")
        return {name: names[name] for name in deps}

    stages = {}
    graph = {}
    for col in columns:
        deps = dependencies(col.recipe_version_hash)
        overrides = {
            version: dependencies(version)
            for version in {r["recipe_version_hash"] for r in col.segment_rules}
        }
        # Schedule all prerequisites, but hash and evaluate only this row's facts.
        graph[col.id] = set(deps.values())
        for extra in overrides.values():
            graph[col.id].update(extra.values())
        condition = {}
        if col.run_if:
            reads = {
                name: names[name] for name in parse(col.run_if)[1] if name in names
            }
            graph[col.id].update(reads.values())
            condition = {"run_if": col.run_if, "condition_deps": reads}
        stages[col.id] = {
            **condition,
            **(
                {"lookup": True}
                if recipes[col.recipe_version_hash].get("source") == "lookup"
                else {}
            ),
            "id": col.id,
            "name": col.name,
            "version": col.recipe_version_hash,
            "params": col.params,
            "deps": deps,
            "segment_rules": col.segment_rules,
            "segment_deps": overrides,
            "all_deps": sorted(graph[col.id]),
        }
    if not stages or not set(requested) <= stages.keys():
        raise PlanError("Choose existing columns")
    try:
        order = list(TopologicalSorter(graph).static_order())
    except CycleError:
        raise PlanError("Circular column dependencies") from None
    selected = set(requested or stages.keys())
    for key in reversed(order):
        if key in selected:
            selected.update(graph[key])
    return [stages[key] for key in order if key in selected]


@lru_cache(maxsize=256)
def _test_version(version):
    return content_hash(["test", version])


def inputs(row, stage, spec, upstream, blocked=()):
    fields = spec.get("inputs", row.inputs.keys())
    values = {name: row.inputs.get(name) for name in fields}
    parents = {
        name: upstream[col_id]
        for name, col_id in stage["deps"].items()
        if col_id in upstream and (row.id, col_id) not in blocked
    }
    # New column names alone must not make an answer look out of date.
    first = spec.get(RENAMED, {"version": stage["version"], "names": {}})
    hashes = {
        first["names"].get(name, name): content_hash([run.value, run.evidence_ids])
        for name, run in parents.items()
    }
    if "lookup_hash" in stage:
        hashes["$lookup"] = stage["lookup_hash"]
    return (
        input_hash(
            _test_version(first["version"])
            if stage.get("test_mode")
            else first["version"],
            values,
            hashes,
            spec.get("model"),
            stage["params"],
        ),
        values,
        parents,
    )


def latest(db, rows, columns):
    """Read immutable live values without materializing entire ORM histories."""
    result = {}
    query = (
        select(
            CellRun.id,
            CellRun.row_id,
            CellRun.column_id,
            CellRun.value,
            CellRun.input_hash,
            CellRun.change,
            CellRun.evidence_ids,
            CellRun.mode,
            CellRun.created_at,
            (CellRun.change["kind"].astext == "user_correction").label("corrected"),
        )
        .join(Cell, Cell.latest_run_id == CellRun.id)
        .where(Cell.column_id.in_(columns))
    )
    if rows is not None:
        query = query.where(Cell.row_id.in_(rows))
    for item in db.execute(query):
        result.setdefault(item.row_id, {})[item.column_id] = item
    return result


def outdated(db, table_id, rows, live, *, sample=False):
    """Answers a run would redo because their question or a fact behind them changed.

    `live` maps row and column ids to the current result's id, change kind and
    recipe version. Results of the current recipe that were written after all their
    facts are current, so only the rest are hashed.
    """
    specs = {}
    try:
        stages = plan(db, table_id, [], recipes=specs)
    except PlanError:
        return {}

    # Imported fields have no result ID to compare with the answer's ID.
    reads_inputs = {
        s["id"]
        for s in stages
        if specs[s["version"]].get("inputs")
        and specs[s["version"]].get("source") in ("ai", "calculated", "input")
    }

    def reworded(stage, cells):
        _, kind, version = cells.get(stage["id"], (None, "user_correction", None))
        # An answer does not show which params it was made with.
        return kind != "user_correction" and (
            version != stage["version"] or stage["params"]
        )

    def suspect(stage, cells):
        own, kind, _ = cells.get(stage["id"], (None, "user_correction", None))
        return kind != "user_correction" and (
            stage.get("lookup")
            or stage["id"] in reads_inputs
            or kind == "correction_removed"
            or any(d not in cells or cells[d][0] > own for d in stage["all_deps"])
        )

    suspects = {}
    for row in rows:
        cells = live.get(row.id, {})
        if found := {
            s["id"] for s in stages if suspect(s, cells) or reworded(s, cells)
        }:
            suspects[row.id] = found
    rows = [r for r in rows if r.id in suspects]
    # Leave out the columns that are fine everywhere and read nothing in doubt.
    doubted = set().union(*suspects.values())
    for stage in stages:
        if not doubted.isdisjoint(stage["all_deps"]):
            doubted.add(stage["id"])
    stages = [s for s in stages if s["id"] in doubted]
    columns = {c for s in stages for c in (s["id"], *s["all_deps"])}
    # Published sample answers use the original live inputs in either workspace mode.
    mode = not sample and enabled(db)
    result = {}
    for at in range(0, len(rows), 5000):
        batch = rows[at : at + 5000]
        history = latest(db, [r.id for r in batch], columns)
        linked = {
            s["id"]: lookups.matches(
                db, specs[s["version"]], batch, history, s["deps"]
            )
            for s in stages
            if s.get("lookup")
        }
        for row in batch:
            cells = history.get(row.id, {})
            found = []
            # Stages are in dependency order, so an outdated fact carries forward.
            for stage in stages:
                current = cells.get(stage["id"])
                if not current or current.corrected:
                    continue
                try:
                    rule = row_stage({**stage, "test_mode": mode}, row)
                except SegmentConflict:
                    continue
                carried = not set(found).isdisjoint(rule["deps"].values())
                if not carried and stage["id"] not in suspects[row.id]:
                    continue
                # A run would skip it, so the mark could never go away.
                if not allowed(stage, row, cells):
                    continue
                version = rule["version"]
                if stage["id"] in linked:
                    rule = lookups.bind(rule, linked[stage["id"]].get(row.id))
                digest = inputs(row, rule, specs[version], cells)[0]
                if digest != current.input_hash and not suspect(stage, live[row.id]):
                    # Only turning test mode on or off is not a new question.
                    rule = {**rule, "test_mode": not mode}
                    digest = inputs(row, rule, specs[version], cells)[0]
                if carried or digest != current.input_hash:
                    found.append(stage["id"])
            if found:
                result[row.id] = found
    return result


def start(db, table_id, options, *, choose_rows=None):
    table = db.scalar(select(Table).filter_by(id=table_id).with_for_update())
    if table is None:
        raise PlanError("Table not found")
    if sample_date(db, table_id):
        raise PlanError("Start your own list to run research. The sample uses saved answers.")
    if db.scalar(select(Run.id).filter_by(table_id=table_id, status="running")):
        raise PlanError("Table already running")
    if choose_rows is None:
        stages = plan(db, table_id, options["column_ids"])
        ids = db.scalars(
            select(Row.id).filter_by(table_id=table_id).order_by(Row.id)
        ).all()
        if options["row_ids"]:
            chosen = set(options["row_ids"])
            if not chosen.issubset(ids):
                raise PlanError("Unknown row")
            ids = [i for i in ids if i in chosen]
    else:
        stages, ids = choose_rows(table)
    mode = enabled(db, lock=True)
    for stage in stages:
        stage["test_mode"] = mode
    state = {
        "columns": {},
        "done": 0,
        "skipped": 0,
        "failed": 0,
        "unsupported": 0,
        "spent": "0",
        "memory_hits": 0,
        "total": sum(len(s.get("selected_rows", ids)) for s in stages),
    }
    run = Run(
        table_id=table_id,
        scope={**options, "test_mode": mode, "stages": stages, "row_ids": ids},
        status="running",
        budget=options["budget"],
        checkpoint=state,
    )
    db.add(run)
    db.flush()
    enqueue(db, run)
    return run


def stale(run, current):
    cutoff = run.scope.get("refresh_before")
    memory = (current.change or {}).get("memory") if current else None
    if memory and cutoff:
        return datetime.fromisoformat(memory["fetched_at"]) <= datetime.fromisoformat(
            cutoff
        )
    return bool(cutoff) and (
        current is None or current.created_at <= datetime.fromisoformat(cutoff)
    )


def reusable_results(db, column_id, candidates, preferred):
    """Restore the latest local match unless a correction changed or was withdrawn."""
    if not candidates:
        return {}
    prior = db.scalars(
        select(CellRun)
        .where(
            CellRun.column_id == column_id,
            CellRun.scenario_id.is_(None),
            CellRun.change["kind"].astext.is_distinct_from("user_correction"),
            tuple_(CellRun.row_id, CellRun.input_hash).in_(list(candidates.items())),
        )
        .distinct(CellRun.row_id)
        .order_by(CellRun.row_id, CellRun.id.desc())
    )
    return {
        item.row_id: item.id
        for item in prior
        if not needs_update(item, preferred.get(item.row_id))
    }


def enqueue(db, run):
    """Refill drained columns while holding the run lock. Stages are topologically sorted."""
    state = run.checkpoint.copy()
    stages = run.scope["stages"]
    # Old workers queued one column at a time. Adopt the old position only
    # after its outstanding batch drains, retaining its partial sample.
    if "columns" not in state:
        index = state.pop("stage")
        state["columns"] = {str(s["id"]): None for s in stages[:index]}
        if index < len(stages):
            state["columns"][str(stages[index]["id"])] = {
                "pending": 0,
                **{k: state.pop(k) for k in ("offset", "sampled", "bad")},
            }
    positions = state["columns"] = dict(state["columns"])
    completed = {int(key) for key, position in positions.items() if position is None}
    batches = []
    specs = {}
    for stage in stages:
        cid = stage["id"]
        deps = stage.get("all_deps", list(stage["deps"].values()))
        if cid in completed or not completed.issuperset(deps):
            continue
        cursor = positions.get(str(cid))
        if cursor and cursor["pending"]:
            continue
        cursor = dict(cursor) if cursor else {"offset": 0, "sampled": 0, "bad": 0}
        jobs = column_batch(db, run, state, stage, cursor, deps, specs)
        if jobs:
            cursor["pending"] = len(jobs)
            positions[str(cid)] = cursor
            batches.append(jobs)
        else:
            positions[str(cid)] = None
            completed.add(cid)
    # Job IDs determine worker order. Give each ready column a turn even
    # when there are fewer workers than rows in the first column.
    if batches:
        db.add_all(
            job for group in zip_longest(*batches) for job in group if job is not None
        )
    if len(completed) == len(stages):
        record_snapshot(db, run)
        end_run(db, run, state)
    run.checkpoint = state
    db.flush()


def blank_input(fields):
    return any(
        v is None or (isinstance(v, str) and not v.strip()) for v in fields.values()
    )


def column_batch(db, run, state, stage, cursor, deps, specs):
    ids = stage.get("selected_rows", run.scope["row_ids"])
    # Never make the rest of a column claimable until its sample passes.
    remaining = run.scope["sample_size"] - cursor["sampled"]
    limit = min(BATCH, remaining) if remaining > 0 else BATCH
    window = limit
    while cursor["offset"] < len(ids):
        start_at = cursor["offset"]
        batch = ids[start_at : start_at + window]
        history = latest(db, batch, [stage["id"], *deps])
        blocked = (
            set(
                db.execute(
                    select(Job.row_id, Job.column_id).where(
                        Job.run_id == run.id,
                        Job.row_id.in_(batch),
                        Job.column_id.in_(deps),
                        Job.status.in_(["failed", "unsupported"]),
                    )
                )
            )
            if deps and (state["failed"] or state["unsupported"])
            else set()
        )
        jobs = []
        rows = db.execute(
            select(Row.id, Row.inputs, Row.segment_tags)
            .where(Row.id.in_(batch))
            .order_by(Row.id)
        ).all()
        if stage["version"] not in specs:
            specs[stage["version"]] = recipe_spec(db, stage["version"])
        base = specs[stage["version"]]
        linked = lookups.matches(db, base, rows, history, stage["deps"])
        preferred = (
            matching(
                db,
                base,
                stage["params"],
                rows,
                stage["test_mode"],
                run.scope.get("max_age_days", 30),
            )
            if history and not run.scope.get("refresh_before")
            else {}
        )
        # Widen reads after a cache-only batch. Keep pending work bounded and
        # advance only past rows actually processed, in the original id order.
        clear = []
        consumed = len(batch)
        for row in rows:
            if len(jobs) == limit:
                consumed = batch.index(row.id)
                break
            upstream = history.get(row.id, {})
            if not allowed(stage, row, upstream, blocked) or (
                stage["id"] in upstream and upstream[stage["id"]].corrected
            ):
                state["skipped"] += 1
                continue
            try:
                effective = row_stage(stage, row)
            except SegmentConflict as exc:
                state["failed"] += 1
                reasons.count(state, str(exc))
                db.add(
                    Job(
                        run_id=run.id,
                        row_id=row.id,
                        column_id=stage["id"],
                        input_hash=content_hash(
                            [stage["segment_rules"], row.segment_tags]
                        ),
                        status="failed",
                        reason=str(exc),
                    )
                )
                continue
            version = effective["version"]
            if version not in specs:
                specs[version] = recipe_spec(db, version)
            spec = specs[version]
            if stage.get("lookup"):
                effective = lookups.bind(effective, linked.get(row.id))
            digest, fields, parents = inputs(row, effective, spec, upstream, blocked)
            current = upstream.get(stage["id"])
            local = spec.get("source") in ("ai", "calculated")
            if (
                len(parents) != len(effective["deps"])
                or (local and blank_input(fields))
            ) and partial_answer(
                spec,
                effective["params"],
                {**fields, **{name: p.value for name, p in parents.items()}},
            ) is None:
                # Clear only the live pointer and keep the immutable history.
                if current and (local or "formula" in spec or "calculation" in spec):
                    clear.append(row.id)
                state["unsupported"] += 1
                db.add(
                    Job(
                        run_id=run.id,
                        row_id=row.id,
                        column_id=stage["id"],
                        input_hash=digest,
                        status="unsupported",
                    )
                )
            elif (
                "selected_rows" not in stage
                and current
                and current.input_hash == digest
                and not stale(run, current)
                and not needs_update(current, preferred.get(row.id))
            ):
                state["skipped"] += 1
            else:
                jobs.append(
                    Job(
                        run_id=run.id,
                        row_id=row.id,
                        column_id=stage["id"],
                        input_hash=digest,
                    )
                )
        if clear:
            db.execute(
                delete(Cell).where(
                    Cell.row_id.in_(clear), Cell.column_id == stage["id"]
                )
            )
        # Reverting a recipe or row edit may make an older result current again.
        if (
            jobs
            and "selected_rows" not in stage
            and not run.scope.get("refresh_before")
        ):
            reusable = reusable_results(
                db, stage["id"], {j.row_id: j.input_hash for j in jobs}, preferred
            )
            if reusable:
                stmt = insert(Cell).values(
                    [
                        {
                            "workspace_id": workspace_id(db),
                            "row_id": r,
                            "column_id": stage["id"],
                            "latest_run_id": v,
                        }
                        for r, v in reusable.items()
                    ]
                )
                db.execute(
                    stmt.on_conflict_do_update(
                        index_elements=[Cell.row_id, Cell.column_id],
                        set_={"latest_run_id": stmt.excluded.latest_run_id},
                    )
                )
                state["skipped"] += len(reusable)
                jobs = [j for j in jobs if j.row_id not in reusable]
        cursor["offset"] += consumed
        if jobs:
            return jobs
        window = 2000
    return []


def reserved(db, run_id):
    from sqlalchemy import func

    from shared.models import Receipt

    return db.scalar(
        select(func.coalesce(func.sum(Receipt.cost), 0))
        .join(Job)
        .where(Job.run_id == run_id, Job.status == "pending")
    )


def record_snapshot(db, run):
    """Pin even cache hits and scenario results. Failed jobs must not inherit stale cells."""
    ids = set(run.scope["row_ids"])
    columns = {stage["id"] for stage in run.scope["stages"]}
    rows = {
        str(row): [content_hash(values), tags]
        for row, values, tags in db.execute(
            select(Row.id, Row.inputs, Row.segment_tags).where(
                Row.table_id == run.table_id
            )
        )
        if row in ids
    }
    missing = set(
        db.execute(
            select(Job.row_id, Job.column_id).where(
                Job.run_id == run.id, Job.status.in_(["failed", "unsupported"])
            )
        )
    )
    cells = {str(cid): {} for cid in columns}
    for row, col, result in db.execute(
        select(Cell.row_id, Cell.column_id, Cell.latest_run_id)
        .join(Row, Row.id == Cell.row_id)
        .where(Row.table_id == run.table_id, Cell.column_id.in_(columns))
    ):
        if row in ids and (row, col) not in missing:
            cells[str(col)][str(row)] = result
    run.scope = {**run.scope, "snapshot": {"rows": rows, "cells": cells}}
