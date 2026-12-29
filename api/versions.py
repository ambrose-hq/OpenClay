"""Snapshot only table data. Never serialize credentials, jobs or delivery settings."""

from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import any_, delete, event, insert, inspect, select
from sqlalchemy.orm import Session

from shared import lookups
from shared.models import (
    Cell,
    CellRun,
    Column,
    Evidence,
    ReasoningColumn,
    ResearchColumn,
    Row,
    Run,
    Table,
    TableVersion,
    VersionPart,
)
from shared.runs import SegmentConflict, inputs, plan, row_stage
from shared.workspaces import recipe_spec, workspace_id

KEEP = 10
INTAKE = "Incoming webhook"
LARGE_IMPORT = 100


@contextmanager
def attribution(db, actor):
    db.info["version_actor"] = actor
    db.info["snapshots"] = set()
    try:
        yield
    finally:
        db.info.pop("version_actor", None)
        db.info.pop("snapshots", None)


def records(db, query):
    return [dict(item) for item in db.execute(query).mappings()]


def definition(db, table):
    columns = records(
        db,
        select(
            Column.id,
            Column.name,
            Column.kind,
            Column.recipe_version_hash,
            Column.params,
            Column.segment_rules,
            Column.hidden,
            Column.position,
            Column.run_if,
        )
        .where(Column.table_id == table.id)
        .order_by(Column.id),
    )
    return {
        "row_key_field": table.row_key_field,
        "key_type": table.key_type,
        "input_fields": table.input_fields,
        "columns": columns,
    }


def parts(db, table_id, answers=True):
    after = 0
    while True:
        rows = records(
            db,
            select(Row.id, Row.row_key, Row.inputs, Row.segment_tags)
            .where(Row.table_id == table_id, Row.id > after)
            .order_by(Row.id)
            .limit(250),
        )
        if not rows:
            return
        after = rows[-1]["id"]
        cells = []
        proof = []
        if answers:
            cells = records(
                db,
                select(
                    CellRun.row_id,
                    CellRun.column_id,
                    CellRun.input_hash,
                    CellRun.recipe_version_hash,
                    CellRun.value,
                    CellRun.evidence_ids,
                    CellRun.model,
                    CellRun.segment,
                    CellRun.change,
                    CellRun.created_at,
                )
                .join(Cell, Cell.latest_run_id == CellRun.id)
                .where(
                    CellRun.table_id == table_id,
                    CellRun.row_id.in_([r["id"] for r in rows]),
                )
                .order_by(CellRun.id),
            )
            ids = {i for c in cells for i in c["evidence_ids"]}
            if ids:
                proof = records(
                    db,
                    select(
                        Evidence.id,
                        Evidence.row_id,
                        Evidence.value,
                        Evidence.value_type,
                        Evidence.fact_key,
                        Evidence.source_url,
                        Evidence.quote,
                        Evidence.provider,
                        Evidence.verification,
                        Evidence.fetched_at,
                    )
                    .where(
                        Evidence.table_id == table_id, Evidence.id == any_(list(ids))
                    )
                    .order_by(Evidence.id),
                )
            for item in proof:
                item["fetched_at"] = item["fetched_at"].isoformat()
            for cell in cells:
                cell["created_at"] = cell["created_at"].isoformat()
        yield {"rows": rows, "cells": cells, "proof": proof}


def snapshot(db, table_id, reason):
    """Called under the table lock, inside the same transaction as the change."""
    seen = db.info.get("snapshots")
    if seen is None or table_id in seen:
        return
    seen.add(table_id)
    with db.no_autoflush:
        table = db.scalar(select(Table).where(Table.id == table_id).with_for_update())
        if not table:
            raise HTTPException(404, "Unknown table")
        wid = workspace_id(db)
        version = db.scalar(
            insert(TableVersion)
            .values(
                workspace_id=wid,
                table_id=table_id,
                actor=db.info["version_actor"],
                reason=reason,
                definition=definition(db, table),
            )
            .returning(TableVersion.id)
        )
        for index, data in enumerate(parts(db, table_id)):
            db.execute(
                insert(VersionPart).values(
                    workspace_id=wid, version_id=version, part=index, payload=data
                )
            )
        # Rows that arrive by themselves must not push out what people can undo.
        arrived = TableVersion.actor == INTAKE
        old = (
            select(TableVersion.id)
            .filter_by(table_id=table_id)
            .where(arrived if db.info["version_actor"] == INTAKE else ~arrived)
            .order_by(TableVersion.id.desc())
            .offset(KEEP)
        )
        db.execute(
            delete(TableVersion)
            .where(TableVersion.id.in_(old))
            .execution_options(synchronize_session=False)
        )


def purge_version_rows(db, table_id, ids):
    """The caller holds the table lock. Lock versions against concurrent restores."""
    versions = list(
        db.scalars(
            select(TableVersion.id)
            .filter_by(table_id=table_id)
            .order_by(TableVersion.id)
            .with_for_update()
        )
    )
    removed = set()
    if not versions:
        return removed
    batches = db.scalars(
        select(VersionPart)
        .where(VersionPart.version_id.in_(versions))
        .execution_options(yield_per=1)
    )
    for part in batches:
        data = part.payload
        matching = ids.intersection(r["id"] for r in data["rows"])
        if not matching:
            continue
        removed.update(matching)
        rows = [r for r in data["rows"] if r["id"] not in matching]
        if rows:
            part.payload = {
                "rows": rows,
                "cells": [c for c in data["cells"] if c["row_id"] not in matching],
                "proof": [e for e in data["proof"] if e["row_id"] not in matching],
            }
        else:
            db.delete(part)
        # Bound memory even when many large versions contain the same row.
        db.flush()
    return removed


@event.listens_for(Session, "before_flush")
def recipe_changes(db, flush_context, instances):
    # All recipe editors share this boundary, including multi-answer columns.
    # Select individual database fields before any edited ORM objects are written.
    if "version_actor" not in db.info:
        return
    for col in db.dirty:
        if isinstance(col, Column) and any(
            inspect(col).attrs[key].history.has_changes()
            for key in ("recipe_version_hash", "params", "segment_rules", "run_if")
        ):
            snapshot(db, col.table_id, f"Edited column {col.name}")


def copied_hash(db, cell, row, stage, old, new):
    """Rebind proof IDs only for answers current at the time of the snapshot."""
    digest = cell["input_hash"]
    try:
        effective = row_stage(stage, row)
    except SegmentConflict:
        return digest
    # The column's own recipe, because the answer's one can have older names.
    spec = recipe_spec(db, effective["version"])
    if not spec.get("depends_on"):
        return digest
    if spec.get("source") == "lookup":
        source = (cell["change"] or {}).get("lookup")
        if not source:
            return digest
        match = None
        if source["row_ids"]:
            match = {
                "value": cell["value"],
                "rows": source["row_ids"],
                "proof": source["source_evidence_ids"],
            }
        effective = lookups.bind(effective, match)
    for test in (False, True):
        selected = {**effective, "test_mode": test}
        if inputs(row, selected, spec, old)[0] == digest:
            return inputs(row, selected, spec, new)[0]
    return digest


def materialize(db, name, metadata, batches, *, sample_on=None):
    fields = {
        key: metadata[key] for key in ("row_key_field", "key_type", "input_fields")
    }
    table = Table(name=name, **fields)
    db.add(table)
    db.flush()
    columns = {}
    for saved in metadata["columns"]:
        item = saved.copy()
        old = item.pop("id")
        cls = ResearchColumn if item.pop("kind") == "research" else ReasoningColumn
        columns[old] = cls(table_id=table.id, **item)
        db.add(columns[old])
    db.flush()
    stages = {s["id"]: s for s in plan(db, table.id, [])} if columns else {}
    archive = None
    for batch in batches:
        rows = {}
        for saved in batch["rows"]:
            record = saved.copy()
            key = record.pop("id")
            rows[key] = Row(table_id=table.id, **record)
            db.add(rows[key])
        db.flush()
        if not batch["cells"]:
            continue
        if batch["proof"] and archive is None:
            # Evidence has a mandatory same-table run FK. This inert provenance
            # record has no jobs, events, schedule, start or resume path.
            archive = Run(
                table_id=table.id,
                budget=0,
                status="completed",
                scope={
                    "archive": True,
                    "row_ids": [],
                    "stages": [],
                    **({"sample_researched_on": sample_on} if sample_on else {}),
                },
                checkpoint={
                    "spent": "0",
                    "total": 0,
                    "done": 0,
                    "failed": 0,
                    "skipped": 0,
                    "unsupported": 0,
                },
            )
            db.add(archive)
            db.flush()
        proof = {}
        for saved in batch["proof"]:
            entry = saved.copy()
            key = entry.pop("id")
            entry["row_id"] = rows[entry["row_id"]].id
            entry["fetched_at"] = datetime.fromisoformat(entry["fetched_at"])
            proof[key] = Evidence(
                table_id=table.id, research_run_id=archive.id, cost=0, **entry
            )
            db.add(proof[key])
        db.flush()
        before, after = defaultdict(dict), defaultdict(dict)
        for cell in batch["cells"]:
            rid = cell["row_id"]
            cid = columns[cell["column_id"]].id
            value = cell["value"]
            ids = cell["evidence_ids"]
            before[rid][cid] = SimpleNamespace(value=value, evidence_ids=ids)
            after[rid][cid] = SimpleNamespace(
                value=value, evidence_ids=[proof[i].id for i in ids]
            )
        for cell in batch["cells"]:
            rid = cell["row_id"]
            cid = columns[cell["column_id"]].id
            version = cell["recipe_version_hash"]
            digest = copied_hash(
                db, cell, rows[rid], stages[cid], before[rid], after[rid]
            )
            old = cell["change"] or {}
            change = {"kind": "copied"}
            if old.get("kind") == "user_correction":
                change = {**old, "previous_id": None, "original_id": None}
            if "lookup" in old:
                change["lookup"] = old["lookup"]
            db.add(
                CellRun(
                    table_id=table.id,
                    row_id=rows[rid].id,
                    column_id=cid,
                    input_hash=digest,
                    recipe_version_hash=version,
                    segment=cell["segment"],
                    value=cell["value"],
                    model=cell["model"],
                    change=change,
                    evidence_ids=after[rid][cid].evidence_ids,
                    mode="replay",
                    cost=0,
                    created_at=datetime.fromisoformat(cell["created_at"]),
                )
            )
        db.flush()
    result = {"table_id": table.id}
    db.commit()
    return result
