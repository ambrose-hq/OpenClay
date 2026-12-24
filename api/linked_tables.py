"""Send list items as independent rows or read another table's live answers."""

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from api.columns import Database, Name, editable, save
from api.contracts import ColumnInfo
from api.versions import LARGE_IMPORT, snapshot
from shared.domains import normalize_domain
from shared.models import (
    Cell,
    CellRun,
    Column,
    RecipeVersion,
    ResearchColumn,
    Row,
    Table,
    Workspace,
)
from shared.workspaces import recipe_spec, workspace_id

router = APIRouter(prefix="/v1/tables/{table_id}")


class SendItems(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    column_id: int = Field(gt=0)
    item_fields: dict[str, str] = Field(min_length=1, max_length=128)
    parent_fields: dict[str, str] = Field(default_factory=dict, max_length=128)
    target_table_id: int | None = Field(None, gt=0)
    new_table_name: str | None = Field(None, min_length=1, max_length=200)
    row_key_field: str | None = None
    key_type: Literal["text", "domain"] = "text"


@router.post("/send")
def send_items(table_id: int, body: SendItems, db: Database) -> dict:
    """Send list items to a new or existing table, skipping duplicate row keys."""
    source = db.get(Table, table_id, populate_existing=True)
    column = db.scalar(select(Column).filter_by(table_id=table_id, id=body.column_id))
    if not source or not column:
        raise HTTPException(404, "Unknown table or column")
    if recipe_spec(db, column.recipe_version_hash).get("value_type") != "list":
        raise HTTPException(422, "Choose a list column")
    fields = [*body.item_fields.values(), *body.parent_fields.values()]
    if (
        not body.parent_fields.keys() <= set(source.input_fields)
        or len(set(fields)) != len(fields)
        or any(not field or "\x00" in field for field in fields)
    ):
        raise HTTPException(
            422, "Choose existing parent inputs and unique output fields"
        )
    if (
        bool(body.new_table_name) == bool(body.target_table_id)
        or body.target_table_id == table_id
    ):
        raise HTTPException(422, "Choose a different table or a new name")
    if body.target_table_id:
        target = editable(db, body.target_table_id)
        if not set(fields) <= set(target.input_fields) or body.row_key_field not in (
            None,
            target.row_key_field,
        ):
            raise HTTPException(422, "Map to existing inputs and keep the row key")
    else:
        if not body.row_key_field or "\x00" in body.new_table_name:
            raise HTTPException(422, "Supply a table name and row key")
        target = Table(
            name=body.new_table_name,
            row_key_field=body.row_key_field,
            key_type=body.key_type,
            input_fields=fields,
        )
        db.add(target)
        db.flush()
    if target.row_key_field not in fields:
        raise HTTPException(422, "Map the destination key")
    from sqlalchemy.dialects.postgresql import insert

    values = (
        select(Row.inputs, CellRun.value)
        .join(Cell, Cell.row_id == Row.id)
        .join(CellRun, CellRun.id == Cell.latest_run_id)
        .where(Row.table_id == table_id, Cell.column_id == column.id)
        .order_by(Row.id)
    )
    inserted = invalid = total = 0
    pending = []

    def flush():
        if body.target_table_id and len(pending) >= LARGE_IMPORT:
            snapshot(db, target.id, "Received a list from another table")
        stmt = (
            insert(Row)
            .on_conflict_do_nothing(index_elements=[Row.table_id, Row.row_key])
            .returning(Row.id)
        )
        count = len(db.scalars(stmt, pending).all())
        pending.clear()
        return count

    for parent, items in db.execute(values.execution_options(yield_per=500)):
        if not isinstance(items, list):
            continue
        for item in items:
            total += 1
            if not isinstance(item, dict):
                item = {"$": item}
            data = {dst: item.get(src) for src, dst in body.item_fields.items()}
            data.update(
                {dst: parent.get(src) for src, dst in body.parent_fields.items()}
            )
            inputs = {k: str(v) if v is not None else "" for k, v in data.items()}
            key = inputs[target.row_key_field].strip()
            try:
                if (
                    not key
                    or len(key.encode()) > 1024
                    or any(isinstance(v, (dict, list)) for v in data.values())
                ):
                    raise ValueError
                if target.key_type == "domain":
                    key = normalize_domain(key)
            except ValueError:
                invalid += 1
                continue
            pending.append(
                {
                    "workspace_id": workspace_id(db),
                    "table_id": target.id,
                    "row_key": key,
                    "inputs": inputs,
                }
            )
            if len(pending) == 500:
                inserted += flush()
    if pending:
        inserted += flush()
    report = {
        "table_id": target.id,
        "inserted": inserted,
        "duplicates": total - invalid - inserted,
        "invalid": invalid,
    }
    db.commit()
    return report


class Lookup(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: Name
    local_field: str = Field(min_length=1)
    source_table_id: int = Field(gt=0)
    match_field: str = Field(min_length=1)
    mode: Literal["first", "count"] = "first"
    value_field: str | None = None

    @property
    def params(self):
        return {}


def check_links(db, target, source):
    edges = {}
    for table_id, other in db.execute(
        select(Column.table_id, RecipeVersion.spec["source_table_id"].as_integer())
        .join(
            RecipeVersion,
            (RecipeVersion.content_hash == Column.recipe_version_hash)
            & (RecipeVersion.workspace_id == Column.workspace_id),
        )
        .where(RecipeVersion.spec["source"].astext == "lookup")
    ):
        edges.setdefault(table_id, set()).add(other)
    seen = set()
    todo = [source]
    while todo:
        current = todo.pop()
        if current == target:
            raise HTTPException(422, "Circular table lookup")
        if current not in seen:
            seen.add(current)
            todo.extend(edges.get(current, ()))


@router.post("/lookups", status_code=201, response_model=ColumnInfo)
def add_lookup(table_id: int, body: Lookup, db: Database):
    """Match another table's input or answer, returning the first value or the number of matches."""
    # Serialize changes to the workspace graph, including simultaneous opposite links.
    db.get(Workspace, workspace_id(db), with_for_update=True)
    table = editable(db, table_id)
    # A source column cannot disappear between validation and saving the link.
    source = db.get(
        Table,
        body.source_table_id,
        populate_existing=True,
        with_for_update={"read": True},
    )
    if not source:
        raise HTTPException(404, "Unknown source table")
    check_links(db, table.id, source.id)
    if (body.mode == "first") != bool(body.value_field):
        raise HTTPException(422, "Choose a value only for first match")
    spec = {
        "type": "research",
        "source": "lookup",
        "source_table_id": source.id,
        "mode": body.mode,
        "inputs": [],
        "depends_on": [],
        "fact_key": body.name,
        "value_type": "number",
    }
    for role, owner, name in [
        ("local", table, body.local_field),
        ("match", source, body.match_field),
        ("value", source, body.value_field),
    ]:
        if name is None:
            continue
        col = None
        kind = "string"
        if name not in owner.input_fields:
            col = db.scalar(select(Column).filter_by(table_id=owner.id, name=name))
            if not col:
                raise HTTPException(422, "Unknown field")
            kind = recipe_spec(db, col.recipe_version_hash).get("value_type", "bool")
        if role == "value":
            spec["value_type"] = kind
        elif kind == "list":
            raise HTTPException(422, "Match on a single value")
        if role == "local":
            spec["depends_on" if col else "inputs"] = [name]
        else:
            spec[role + "_field"] = name
            if col:
                spec[role + "_column_id"] = col.id
    return save(db, table, body, spec, ResearchColumn)
