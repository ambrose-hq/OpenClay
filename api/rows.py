"""Review duplicate inputs before merging, and remove only explicit row IDs."""

from collections import defaultdict
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import String, cast, delete, select, update

from api.auth import Auth, Database, for_good
from api.columns import editable
from api.paging import Paging
from api.shares import withdraw_rows
from api.table_history import clear_history
from api.versions import purge_version_rows, snapshot
from shared.domains import normalize_domain
from shared.hashing import content_hash
from shared.mail import cancel
from shared.models import Cell, Email, Row, Table

router = APIRouter(prefix="/v1/tables/{table_id}/rows")
Match = Literal["text", "domain"]


class SelectionRows(BaseModel):
    model_config = ConfigDict(extra="forbid")
    row_ids: list[int] = Field(min_length=1, max_length=500)


class DeleteRows(SelectionRows):
    permanent: StrictBool = False


class MergeRows(SelectionRows):
    field: str
    match: Match = "text"
    keep_id: int


class ApprovedMerge(MergeRows):
    approval: str = Field(min_length=64, max_length=64)


def identity(raw, match):
    text = str(raw).strip() if raw is not None else ""
    if not text:
        return None
    if match == "text":
        return text.casefold()
    try:
        parsed = urlsplit(text if "://" in text else "//" + text)
        if parsed.path not in ("", "/") or "?" in text or "#" in text:
            return None
        return normalize_domain(text)
    except ValueError:
        return None


def check_field(table, field):
    if not table:
        raise HTTPException(404, "Unknown table")
    if field not in table.input_fields:
        raise HTTPException(422, "Choose a mapped input field")


@router.get("/duplicates")
def find_duplicates(
    table_id: int, field: str, db: Database, page: Paging, match: Match = "text"
) -> list[dict]:
    """Group nonblank inputs by case-insensitive text or homepage domain."""
    check_field(db.get(Table, table_id, populate_existing=True), field)
    groups = defaultdict(list)
    query = (
        select(Row.id, Row.inputs[field].astext)
        .where(Row.table_id == table_id)
        .order_by(Row.id)
    )
    for rid, value in db.execute(query.execution_options(yield_per=2000)):
        key = identity(value, match)
        if key:
            groups[key].append(rid)
    matches = [{"key": k, "row_ids": ids} for k, ids in groups.items() if len(ids) > 1]
    return page.trim(matches[page.offset : page.offset + page.limit + 1])


def selected(db, table_id, ids, *, allow_archived=False):
    if len(ids) != len(set(ids)):
        raise HTTPException(422, "Choose distinct rows")
    items = {
        r.id: r
        for r in db.scalars(
            select(Row)
            .where(Row.table_id == table_id, Row.id.in_(ids))
            .order_by(Row.id)
            .with_for_update()
        )
    }
    if not allow_archived and len(items) != len(ids):
        raise HTTPException(404, "Unknown row")
    return items


def remove(db, table_id, ids):
    clear_history(db, table_id, rows=ids)
    # Keep send times for the daily limit, as on whole-table deletion.
    conditions = (Email.table_id == table_id, Email.row_id.in_(ids))
    cancel(db, "Row deleted", *conditions)
    db.execute(
        update(Email)
        .where(*conditions)
        .values(address=cast(Email.id, String), subject="", body="", unsubscribe_url="")
    )
    db.execute(delete(Row).where(Row.table_id == table_id, Row.id.in_(ids)))


@router.post("/delete")
def delete_rows(table_id: int, body: DeleteRows, db: Database, auth: Auth) -> dict:
    """Delete rows with undo by default. Permanent deletion needs an owner. It also removes their answers and proof from this table's versions and from accounts shared with other workspaces."""
    if body.permanent:
        for_good(auth)
    editable(db, table_id)
    live = selected(db, table_id, body.row_ids, allow_archived=body.permanent)
    if body.permanent:
        # A previous undoable deletion may have left only the archived rows.
        with db.begin_nested():
            archived = purge_version_rows(db, table_id, set(body.row_ids))
            shared = withdraw_rows(db, table_id, set(body.row_ids))
            if set(body.row_ids) - live.keys() - archived - shared:
                raise HTTPException(404, "Unknown row")
            if live:
                remove(db, table_id, list(live))
    else:
        snapshot(db, table_id, f"Deleted {len(body.row_ids)} rows")
        remove(db, table_id, body.row_ids)
    db.commit()
    return {"deleted": len(body.row_ids)}


def merge_plan(db, table_id, body):
    table = editable(db, table_id)
    check_field(table, body.field)
    items = selected(db, table_id, body.row_ids)
    if len(items) < 2 or body.keep_id not in items:
        raise HTTPException(422, "Choose at least two rows including the survivor")
    keys = {identity(r.inputs.get(body.field), body.match) for r in items.values()}
    if None in keys or len(keys) != 1:
        raise HTTPException(409, "Selected rows must still match on a nonblank value")
    kept = items[body.keep_id]
    inputs = kept.inputs.copy()
    tags = list(kept.segment_tags)
    conflicts = {}
    donors = [r for r in items.values() if r.id != kept.id]
    for row in donors:
        tags.extend(t for t in row.segment_tags if t not in tags)
        for field, value in row.inputs.items():
            if field == table.row_key_field or not str(value or "").strip():
                continue
            if not str(inputs.get(field) or "").strip():
                inputs[field] = value
            elif inputs[field] != value:
                conflicts.setdefault(field, []).append(
                    {"row_id": row.id, "value": value}
                )
    pointers = [
        list(p)
        for p in db.execute(
            select(Cell.row_id, Cell.column_id, Cell.latest_run_id)
            .where(Cell.row_id.in_(items))
            .order_by(Cell.row_id, Cell.column_id)
        )
    ]
    removed = [r.id for r in donors]
    plan = {
        "keep_id": kept.id,
        "remove_ids": removed,
        "inputs": inputs,
        "tags": tags,
        "conflicts": conflicts,
        "discarded_cells": [
            {"row_id": rid, "column_id": cid}
            for rid, cid, _ in pointers
            if rid != kept.id
        ],
    }
    plan["approval"] = content_hash(
        [
            table_id,
            body.field,
            body.match,
            plan,
            [(r.id, r.inputs, r.segment_tags) for r in items.values()],
            pointers,
        ]
    )
    return kept, plan


@router.post("/merge/preview")
def preview_row_merge(table_id: int, body: MergeRows, db: Database) -> dict:
    """Preview the kept inputs, conflicts and removed cells without changing rows."""
    return merge_plan(db, table_id, body)[1]


@router.post("/merge")
def merge_rows(table_id: int, body: ApprovedMerge, db: Database) -> dict:
    """Apply a matching preview, preserving the survivor's key and answer history."""
    kept, plan = merge_plan(db, table_id, body)
    if body.approval != plan["approval"]:
        raise HTTPException(409, "Rows changed. Preview the merge again")
    snapshot(db, table_id, f"Merged {len(body.row_ids)} rows")
    kept.inputs = plan["inputs"]
    kept.segment_tags = plan["tags"]
    remove(db, table_id, plan["remove_ids"])
    db.commit()
    return {"keep_id": body.keep_id, "deleted": len(plan["remove_ids"])}
