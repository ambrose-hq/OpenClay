"""Plan a batch at a time. A dependent column waits for its entire upstream stage."""

from graphlib import CycleError, TopologicalSorter

from sqlalchemy import select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from shared.hashing import content_hash, input_hash
from shared.models import Cell, CellRun, Column, Job, RecipeVersion, Row, Run, Table

BATCH = 250


class PlanError(Exception):
    pass


def plan(db: Session, table_id: int, requested: list[int]):
    columns = db.scalars(
        select(Column).filter_by(table_id=table_id).order_by(Column.id)
    ).all()
    names = {col.name: col.id for col in columns}
    stages = {}
    for col in columns:
        spec = db.get(RecipeVersion, col.recipe_version_hash).spec
        deps = spec.get("depends_on", [])
        if not isinstance(deps, list) or any(
            not isinstance(d, str) or d not in names for d in deps
        ):
            raise PlanError("Unknown column dependency")
        stages[col.id] = {
            "id": col.id,
            "version": col.recipe_version_hash,
            "params": col.params,
            "deps": {name: names[name] for name in deps},
        }
    if not stages or not set(requested) <= stages.keys():
        raise PlanError("Choose existing columns")
    try:
        order = list(
            TopologicalSorter(
                {k: v["deps"].values() for k, v in stages.items()}
            ).static_order()
        )
    except CycleError:
        raise PlanError("Circular column dependencies") from None
    selected = set(requested or stages.keys())
    for key in reversed(order):
        if key in selected:
            selected.update(stages[key]["deps"].values())
    return [stages[key] for key in order if key in selected]


def inputs(row, stage, spec, upstream):
    fields = spec.get("inputs", row.inputs.keys())
    values = {name: row.inputs.get(name) for name in fields}
    parents = {
        name: upstream[col_id]
        for name, col_id in stage["deps"].items()
        if col_id in upstream
    }
    hashes = {
        name: content_hash([run.value, run.evidence_ids])
        for name, run in parents.items()
    }
    return (
        input_hash(
            stage["version"], values, hashes, spec.get("model"), stage["params"]
        ),
        values,
        parents,
    )


def latest(db, rows, columns):
    result = {}
    query = (
        select(CellRun)
        .join(Cell, Cell.latest_run_id == CellRun.id)
        .where(Cell.row_id.in_(rows), Cell.column_id.in_(columns))
    )
    for item in db.scalars(query):
        result.setdefault(item.row_id, {})[item.column_id] = item
    return result


def start(db, table_id, options):
    table = db.scalar(select(Table).filter_by(id=table_id).with_for_update())
    if table is None:
        raise PlanError("Table not found")
    if db.scalar(select(Run.id).filter_by(table_id=table_id, status="running")):
        raise PlanError("Table already running")
    stages = plan(db, table_id, options["column_ids"])
    ids = db.scalars(select(Row.id).filter_by(table_id=table_id).order_by(Row.id)).all()
    if options["row_ids"]:
        chosen = set(options["row_ids"])
        if not chosen.issubset(ids):
            raise PlanError("Unknown row")
        ids = [i for i in ids if i in chosen]
    state = {
        "stage": 0,
        "offset": 0,
        "done": 0,
        "skipped": 0,
        "failed": 0,
        "unsupported": 0,
        "sampled": 0,
        "bad": 0,
        "spent": "0",
        "total": len(ids) * len(stages),
    }
    run = Run(
        table_id=table_id,
        scope={**options, "stages": stages, "row_ids": ids},
        status="running",
        budget=options["budget"],
        checkpoint=state,
    )
    db.add(run)
    db.flush()
    enqueue(db, run)
    return run


def enqueue(db, run):
    state = run.checkpoint.copy()
    stages = run.scope["stages"]
    ids = run.scope["row_ids"]
    while state["stage"] < len(stages):
        stage = stages[state["stage"]]
        start_at = state["offset"]
        batch = ids[start_at : start_at + BATCH]
        if not batch:
            state.update(stage=state["stage"] + 1, offset=0, sampled=0, bad=0)
            continue
        spec = db.get(RecipeVersion, stage["version"]).spec
        history = latest(db, batch, [stage["id"], *stage["deps"].values()])
        blocked = set(
            db.scalars(
                select(Job.row_id).where(
                    Job.run_id == run.id,
                    Job.row_id.in_(batch),
                    Job.column_id.in_(stage["deps"].values()),
                    Job.status.in_(["failed", "unsupported"]),
                )
            )
        )
        jobs = []
        for row in db.scalars(select(Row).where(Row.id.in_(batch)).order_by(Row.id)):
            upstream = history.get(row.id, {})
            digest, _, parents = inputs(row, stage, spec, upstream)
            current = upstream.get(stage["id"])
            if row.id in blocked or len(parents) != len(stage["deps"]):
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
            elif current and current.input_hash == digest:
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
        # Reverting a recipe or row edit may make an older result current again.
        if jobs:
            prior = db.execute(
                select(CellRun.row_id, CellRun.id)
                .where(
                    CellRun.column_id == stage["id"],
                    CellRun.scenario_id.is_(None),
                    tuple_(CellRun.row_id, CellRun.input_hash).in_(
                        [(j.row_id, j.input_hash) for j in jobs]
                    ),
                )
                .order_by(CellRun.id)
            )
            reusable = {row_id: run_id for row_id, run_id in prior}
            if reusable:
                stmt = insert(Cell).values(
                    [
                        {"row_id": r, "column_id": stage["id"], "latest_run_id": v}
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
        state["offset"] += len(batch)
        if jobs:
            db.add_all(jobs)
            break
    else:
        run.status = "completed"
    run.checkpoint = state
    db.flush()


def reserved(db, run_id):
    from sqlalchemy import func

    from shared.models import Receipt

    return db.scalar(
        select(func.coalesce(func.sum(Receipt.cost), 0))
        .join(Job)
        .where(Job.run_id == run_id, Job.status == "pending")
    )
