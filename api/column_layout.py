"""Table column layout, recipe-aware renaming and guarded removal."""

import ast
import keyword

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from api.auth import Auth, Database
from api.columns import Name, editable, version
from api.contracts import ColumnSettings
from api.http_columns import sees_request
from api.paging import Paging
from api.recipe_files import portable
from api.table_history import clear_history
from api.versions import snapshot
from shared.calculation import parse
from shared.http_column import renamed
from shared.models import Column, RecipeVersion, Schedule, Table, TableView
from shared.runs import RENAMED, PlanError, plan
from shared.workspaces import recipe_spec

router = APIRouter(prefix="/v1/tables/{table_id}/columns")


class ColumnEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    run_if: str | None = Field(None, min_length=1, max_length=2000)
    hidden: bool | None = None
    position: int | None = Field(None, ge=0)


def columns(db, table_id, column_id):
    items = db.scalars(
        select(Column)
        .filter_by(table_id=table_id)
        .order_by(Column.position.asc().nulls_last(), Column.id)
    ).all()
    target = next((c for c in items if c.id == column_id), None)
    if target is None:
        raise HTTPException(404, "Unknown column")
    return items, target


@router.get("", response_model=list[ColumnSettings])
def list_columns(table_id: int, db: Database, page: Paging, auth: Auth):
    """List a table's columns in order, with what each one does. Keys are never included. Only a signed-in owner sees the definition of an HTTP column."""
    if not db.get(Table, table_id, populate_existing=True):
        raise HTTPException(404, "Unknown table")
    items = db.scalars(
        page.query(
            select(Column)
            .filter_by(table_id=table_id)
            .order_by(Column.position.asc().nulls_last(), Column.id)
        )
    ).all()
    sources = {c.id: recipe_spec(db, c.recipe_version_hash).get("source") for c in items}
    return [
        {
            "id": c.id,
            "name": c.name,
            "kind": c.kind,
            "hidden": c.hidden,
            "run_if": c.run_if,
            "segments": [r["segment"] for r in c.segment_rules],
            "source": sources[c.id],
            "reads": reads(db, c),
            "definition": definition(db, c)
            if sources[c.id] != "http" or sees_request(auth)
            else None,
        }
        for c in page.trim(items)
    ]


def definition(db, column):
    try:
        return portable(db, column.name, column.recipe_version_hash, column.params)
    except HTTPException:  # An early kind of column that recipes cannot hold.
        return None


def reads(db, column):
    versions = {r["recipe_version_hash"] for r in column.segment_rules}
    specs = [recipe_spec(db, v) for v in {column.recipe_version_hash, *versions}]
    return sorted(
        {
            name
            for spec in specs
            for key in ("inputs", "depends_on")
            for name in spec.get(key) or []
        }
    )


def references(db, items, target):
    for col in items:
        for rule in [None, *col.segment_rules]:
            key = rule["recipe_version_hash"] if rule else col.recipe_version_hash
            spec = recipe_spec(db, key)
            if target.name in spec.get("depends_on", []):
                yield col, rule, spec


def rename(db, table, items, target, name):
    if name in table.input_fields or any(c.name == name for c in items):
        raise HTTPException(409, "Name is already in use")
    if keyword.iskeyword(name):
        raise HTTPException(422, "Choose a name usable in formulas")
    for col, rule, spec in list(references(db, items, target)):
        params = rule["params"] if rule else col.params
        if name in params or (
            spec.get("use_examples") and target.name in {"industry", "employees"}
        ):
            raise HTTPException(409, f"Update the rule in {col.name} before renaming")
        first = spec.get(
            RENAMED,
            {
                "version": rule["recipe_version_hash"]
                if rule
                else col.recipe_version_hash,
                "names": {},
            },
        )
        names = first["names"].copy()
        names[name] = names.pop(target.name, target.name)
        updated = {
            **spec,
            RENAMED: {**first, "names": names},
            "depends_on": sorted(
                name if dep == target.name else dep for dep in spec["depends_on"]
            ),
        }
        if "formula" in spec:
            tree = ast.parse(spec["formula"].strip(), mode="eval")
            for node in ast.walk(tree):
                if isinstance(node, ast.Name) and node.id == target.name:
                    node.id = name
            updated["formula"] = ast.unparse(tree)
        if spec.get("source") == "http":
            updated["request"] = renamed(spec["request"], target.name, name)
        if "calculation" in spec:
            updated["calculation"] = renamed(spec["calculation"], target.name, name)
        if spec.get("source") in ("ai", "web"):
            updated["prompt"] = renamed(spec["prompt"], target.name, name)
        if "answers" in spec:
            updated["answers"] = renamed(spec["answers"], target.name, name)
        key = version(db, updated)
        if rule:
            col.segment_rules = [
                {**r, "recipe_version_hash": key} if r is rule else r
                for r in col.segment_rules
            ]
        else:
            col.recipe_version_hash = key
    # Keep the research recipe and its historical fact key stable.
    for col in items:
        if col.run_if:
            col.run_if = renamed(col.run_if, target.name, name)
            if len(col.run_if) > 2000:
                raise HTTPException(422, "Run condition would be too long")
    target.name = name


@router.patch("/{column_id}")
def update_layout(
    table_id: int, column_id: int, body: ColumnEdit, db: Database
) -> dict:
    """Rename, hide, move or set a run_if formula. Send null to clear it."""
    table = editable(db, table_id)
    items, col = columns(db, table_id, column_id)
    if body.position is not None:
        if body.position >= len(items):
            raise HTTPException(422, "Position outside table")
        items.remove(col)
        items.insert(body.position, col)
        for i, item in enumerate(items):
            item.position = i
    if body.hidden is not None:
        col.hidden = body.hidden
    if body.name and body.name != col.name:
        rename(db, table, items, col, body.name)
    if "run_if" in body.model_fields_set:
        col.run_if = body.run_if
        if col.run_if is not None:
            if "\x00" in col.run_if:
                raise HTTPException(422, "Invalid condition")
            try:
                names = set(parse(col.run_if)[1])
                if names - set(table.input_fields) - {c.name for c in items}:
                    raise ValueError("Unknown field in run condition")
                plan(db, table.id, [])
            except (ValueError, PlanError) as exc:
                db.rollback()
                raise HTTPException(422, str(exc)) from None
    result = {
        "id": col.id,
        "run_if": col.run_if,
        "name": col.name,
        "hidden": col.hidden,
        "position": items.index(col),
    }
    db.commit()
    return result


def dependencies(db, table_id, column_id):
    items, col = columns(db, table_id, column_id)
    names = sorted(
        {c.name for c, _, _ in references(db, items, col)}
        | {c.name for c in items if c.run_if and col.name in parse(c.run_if)[1]}
    )
    views = [
        v.name
        for v in db.scalars(select(TableView).filter_by(table_id=table_id))
        if any(
            rule.get("column_id") == column_id
            for k in ("filters", "sort")
            for rule in v.query.get(k, [])
        )
    ]
    schedule = db.get(Schedule, table_id, populate_existing=True)
    scheduled = bool(
        schedule
        and (
            column_id in schedule.settings["column_ids"]
            or any(
                w["column_id"] == column_id
                for w in schedule.settings.get("signals", [])
            )
        )
    )
    spec = RecipeVersion.spec
    lookups = [
        {"table_id": tid, "table_name": table, "column_id": cid, "column_name": name}
        for tid, table, cid, name in db.execute(
            select(Table.id, Table.name, Column.id, Column.name)
            .select_from(Column)
            .join(Table, Table.id == Column.table_id)
            .join(
                RecipeVersion,
                (RecipeVersion.workspace_id == Column.workspace_id)
                & (RecipeVersion.content_hash == Column.recipe_version_hash),
            )
            .where(
                spec["source"].astext == "lookup",
                spec["source_table_id"].as_integer() == table_id,
                (spec["match_column_id"].as_integer() == column_id)
                | (spec["value_column_id"].as_integer() == column_id),
            )
            .order_by(Table.id, Column.id)
        )
    ]
    automatic = db.get(Table, table_id).auto_settings
    return col, {
        "auto_run": bool(automatic and column_id in automatic["column_ids"]),
        "columns": names,
        "views": views,
        "scheduled": scheduled,
        "lookups": lookups,
    }


@router.get("/{column_id}/dependencies")
def column_dependencies(table_id: int, column_id: int, db: Database) -> dict:
    """List rules, views and explicit schedule selections blocking removal."""
    return dependencies(db, table_id, column_id)[1]


@router.delete("/{column_id}", status_code=204)
def delete_column(table_id: int, column_id: int, confirm: str, db: Database):
    """Delete a column and its private history after confirming the column name."""
    editable(db, table_id)
    col, refs = dependencies(db, table_id, column_id)
    if any(refs.values()):
        blockers = [*refs["columns"], *("view " + v for v in refs["views"])]
        blockers.extend(
            f"lookup {item['table_name']}.{item['column_name']}"
            for item in refs["lookups"]
        )
        if refs["auto_run"]:
            blockers.append("auto-run")
        if refs["scheduled"]:
            blockers.append("schedule")
        raise HTTPException(409, "Still used by " + ", ".join(blockers))
    if confirm != col.name:
        raise HTTPException(409, "Confirm the current column name")
    snapshot(db, table_id, f"Deleted column {col.name}")
    clear_history(db, table_id, column_id=col.id)
    db.delete(col)
    db.commit()
