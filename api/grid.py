import csv
import io
from itertools import islice

from fastapi import APIRouter, HTTPException
from sqlalchemy import any_, select

from api.columns import Database
from api.contracts import Grid, LastTry, Named, Observation
from api.notes import add_notes
from api.paging import Paging
from api.runs import summary
from api.views import GridQuery, apply_query
from shared.models import (
    Cell,
    CellRun,
    Column,
    Evidence,
    Job,
    RecipeVersion,
    Row,
    Run,
    Scenario,
    Table,
)
from shared.runs import (
    PlanError,
    SegmentConflict,
    inputs,
    latest,
    outdated,
    plan,
    row_stage,
)
from shared.samples import sample_date
from shared.signals import watchable
from shared.workspaces import recipe_spec

router = APIRouter()


def separator(text):
    """A comma, unless only a semicolon or a tab splits the header and the rows.

    A one-column file can have a semicolon in its header, so most of the
    first rows must have as many values as the header. The rest are bad lines.
    """
    try:
        header = next(csv.reader(io.StringIO(text, newline="")), [])
        if len(header) != 1:
            return ","
        for mark in ";\t":
            reader = csv.reader(io.StringIO(text, newline=""), delimiter=mark)
            columns = len(next(reader))
            if columns == 1:
                continue
            fits = [len(row) == columns for row in islice(reader, 1000) if row]
            if sum(fits) > len(fits) / 2:
                return mark
    except csv.Error:
        pass  # Whoever reads the file reports what is wrong with it.
    return ","


def read_csv(text, strict=False):
    """Read a file that someone uploads. The header and the rows must agree."""
    text = text.lstrip("\ufeff")
    return csv.reader(
        io.StringIO(text, newline=""), delimiter=separator(text), strict=strict
    )


@router.post("/csv/headers")
def headers(body: dict[str, str]):
    try:
        return next(read_csv(body.get("csv_text", "")))
    except (StopIteration, csv.Error):
        raise HTTPException(422, "Invalid CSV header") from None


@router.get("/tables", response_model=list[Named])
def tables(db: Database, page: Paging):
    return page.trim(
        [
            {"id": t.id, "name": t.name}
            for t in db.scalars(page.query(select(Table).order_by(Table.id.desc())))
        ]
    )


@router.get("/tables/{table_id}", response_model=Grid)
def read_grid(
    table_id: int,
    db: Database,
    page: Paging,
    definition: GridQuery,
):
    return grid(table_id, db, page, definition)


def rejected(db, table_id, rows=None):
    """Return the ids of proof the checker rejected. Joining it to the cells here
    makes a very slow plan just after a large import."""
    query = select(Evidence.id).where(
        Evidence.table_id == table_id, Evidence.verification["flagged"].as_boolean()
    )
    if rows is not None:
        query = query.where(Evidence.row_id == any_(rows))
    return set(db.scalars(query))


def grid_columns(db, table_id):
    return [
        {
            "id": i,
            "name": name,
            "kind": kind,
            "value_type": value_type or "bool",
            "hidden": hidden,
            "signals": watchable(
                {
                    "source": source,
                    "value_type": value_type,
                    "providers": providers or [],
                    "answers": answers,
                    "depends_on": depends_on,
                }
            ),
        }
        for (
            i,
            name,
            kind,
            hidden,
            value_type,
            source,
            providers,
            answers,
            depends_on,
        ) in db.execute(
            select(
                Column.id,
                Column.name,
                Column.kind,
                Column.hidden,
                RecipeVersion.spec["value_type"].astext,
                RecipeVersion.spec["source"].astext,
                RecipeVersion.spec["providers"],
                RecipeVersion.spec["answers"],
                RecipeVersion.spec["depends_on"],
            )
            .outerjoin(
                RecipeVersion,
                (RecipeVersion.content_hash == Column.recipe_version_hash)
                & (RecipeVersion.workspace_id == Column.workspace_id),
            )
            .where(Column.table_id == table_id)
            .order_by(Column.position.asc().nulls_last(), Column.id)
        )
    ]


def grid(table_id: int, db: Database, page=None, definition=None):
    table = db.get(Table, table_id, populate_existing=True)
    if not table:
        raise HTTPException(404, "Unknown table")
    columns = grid_columns(db, table_id)
    query = select(Row.id, Row.inputs, Row.segment_tags).where(Row.table_id == table_id)
    if definition:
        query = apply_query(query, definition, table, columns)
    query = query.order_by(Row.id)
    items = db.execute(page.query(query) if page else query).all()
    if page:
        items = page.trim(items)
    rows = {
        r.id: {"id": r.id, "inputs": r.inputs, "tags": r.segment_tags, "values": {}}
        for r in items
    }
    add_notes(db, table, rows)
    live = {}
    # The selected column ids already belong to this table. Filtering the live
    # pointers first also avoids a poor join plan just after a large import.
    row_filter = True
    # A filtered legacy grid may exceed the PostgreSQL bind parameter limit.
    # Bind one array for exactly the rows read above, even on a concurrent edit.
    selected_ids = list(rows) if definition or (page and page.limit) else None
    if selected_ids is not None:
        row_filter = Cell.row_id == any_(selected_ids)
    elif page and page.offset:
        row_filter = Cell.row_id >= items[0].id if items else False
    weak = rejected(db, table_id, selected_ids)
    for row, col, value, result, kind, version, proof in db.execute(
        select(
            Cell.row_id,
            Cell.column_id,
            CellRun.value,
            CellRun.id,
            CellRun.change["kind"].astext,
            CellRun.recipe_version_hash,
            CellRun.evidence_ids,
        )
        .join(CellRun, Cell.latest_run_id == CellRun.id)
        .where(
            Cell.column_id.in_([c["id"] for c in columns]),
            row_filter,
        )
    ):
        rows[row]["values"][col] = value
        live.setdefault(row, {})[col] = (result, kind, version)
        if not weak.isdisjoint(proof):
            rows[row].setdefault("weak", []).append(col)
    sample_on = sample_date(db, table_id)
    for row, cols in outdated(db, table_id, items, live, sample=bool(sample_on)).items():
        rows[row]["outdated"] = cols
    run = db.scalar(
        select(Run)
        .filter_by(table_id=table_id, scenario_id=None)
        .where(Run.scope["archive"].as_boolean().is_not(True))
        .order_by((Run.status == "running").desc(), Run.id.desc())
        .limit(1)
    )
    scenarios = [
        {"id": i, "name": n, "status": s}
        for i, n, s in db.execute(
            select(Scenario.id, Scenario.name, Scenario.status)
            .filter_by(table_id=table_id)
            .order_by(Scenario.id.desc())
        )
    ]
    return {
        "sample_researched_on": sample_on,
        "name": table.name,
        "fields": table.input_fields,
        "key_field": table.row_key_field,
        "columns": columns,
        "rows": list(rows.values()),
        "run": summary(run) if run else None,
        "scenarios": scenarios,
    }


@router.get(
    "/tables/{table_id}/cells/{row_id}/{column_id}", response_model=list[Observation]
)
def history(table_id: int, row_id: int, column_id: int, db: Database, page: Paging):
    live = db.scalar(
        select(Cell.latest_run_id).filter_by(row_id=row_id, column_id=column_id)
    )
    records = page.trim(
        db.scalars(
            page.query(
                select(CellRun)
                .filter_by(table_id=table_id, row_id=row_id, column_id=column_id)
                .order_by(CellRun.id.desc())
            )
        ).all()
    )
    ids = {i for r in records for i in r.evidence_ids}
    # Scenario results are immutable. Apply records the selected rows separately.
    scenario_ids = {r.scenario_id for r in records if r.scenario_id is not None}
    applied = {}
    if scenario_ids:
        applied = dict(
            db.execute(
                select(Scenario.id, Scenario.versions["applied_segment"].astext).where(
                    Scenario.id.in_(scenario_ids),
                    Scenario.versions["applied_rows"].contains([row_id]),
                )
            ).all()
        )

    def rule(record):
        segment = record.segment
        if record.scenario_id and record.mode != "refresh":
            segment = applied.get(record.scenario_id)
        return f"segment {segment}" if segment else "default"

    sources = {
        e.id: {
            "url": e.source_url,
            "quote": e.quote,
            "provider": e.provider,
            "date": e.fetched_at,
            **({"check": e.verification} if e.verification else {}),
        }
        for e in db.scalars(
            select(Evidence).where(Evidence.id.in_(ids), Evidence.table_id == table_id)
        )
    }
    return [
        {
            "current": r.id == live,
            "change": r.change,
            "rule": rule(r),
            "id": r.id,
            "value": r.value,
            "date": r.created_at,
            "scenario": r.scenario_id,
            "mode": r.mode,
            "model": r.model,
            "cost": str(r.cost),
            "evidence": [sources[i] for i in r.evidence_ids],
        }
        for r in records
    ]


def answered(db, table_id, row_id, column_id, current, job):
    """Whether the cell's answer fits its inputs now, and the failed try's did not.

    An edit that is undone, or a preview that is applied, brings an answer without a
    new try.
    """
    if current is None or current.input_hash == job.input_hash:
        return False
    try:
        stages = plan(db, table_id, [column_id])
        history = latest(db, [row_id], [s["id"] for s in stages]).get(row_id, {})
        stage = next(s for s in stages if s["id"] == column_id)
        row = db.get(Row, row_id)
        stage = row_stage(stage, row)
        spec = recipe_spec(db, stage["version"])
        return inputs(row, stage, spec, history)[0] == current.input_hash
    except (PlanError, SegmentConflict):
        return False


@router.get(
    "/tables/{table_id}/cells/{row_id}/{column_id}/last-try",
    response_model=LastTry | None,
)
def last_try(table_id: int, row_id: int, column_id: int, db: Database):
    """Nothing when the cell got its answer in another way since that try."""
    # From the newest run, because each cell has at most one job in a run.
    job = db.scalar(
        select(Job)
        .join(Run, Run.id == Job.run_id)
        .where(
            Run.table_id == table_id,
            Job.row_id == row_id,
            Job.column_id == column_id,
            Job.status != "pending",
        )
        .order_by(Run.id.desc())
        .limit(1)
    )
    if job is None:
        return None
    current = latest(db, [row_id], [column_id]).get(row_id, {}).get(column_id)
    if current and current.corrected:
        return None
    if job.reason and answered(db, table_id, row_id, column_id, current, job):
        return None
    return {"run_id": job.run_id, "status": job.status, "reason": job.reason}
