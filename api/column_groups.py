"""Save a portable selection with its prerequisites and install it on another table."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from api.auth import Database
from api.columns import editable
from api.paging import Paging
from api.recipe_files import Recipe, install, portable
from shared.models import ColumnGroup, Table
from shared.runs import PlanError, plan
from shared.workspaces import recipe_spec, workspace_id

router = APIRouter(prefix="/v1")


class SaveGroup(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120, pattern=r"^[^\x00]+$")
    column_ids: list[int] = Field(min_length=1, max_length=100)


class ApplyGroup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mapping: dict[str, str] = Field(default_factory=dict, max_length=100)


def get_group(db, group_id):
    group = db.get(ColumnGroup, group_id, populate_existing=True)
    if group is None:
        raise HTTPException(404, "Unknown column group")
    return group


def fields(recipe):
    """The input fields a saved recipe reads."""
    definitions = [entry["definition"] for entry in recipe["columns"]]
    return sorted({d["input_field"] for d in definitions if "input_field" in d})


def mapped(table, saved, mapping):
    """The recipe, reading the fields chosen in this table. Others match by name."""
    required = set(fields(saved))
    chosen = {field: mapping.get(field, field) for field in required}
    if not mapping.keys() <= required or not set(chosen.values()) <= set(
        table.input_fields
    ):
        raise HTTPException(
            422, "Map each input to a field in the destination table"
        )
    recipe = Recipe.model_validate(saved)
    for entry in recipe.columns:
        if hasattr(entry.definition, "input_field"):
            entry.definition.input_field = chosen[entry.definition.input_field]
    return recipe


def summary(group):
    return {
        "id": group.id,
        "name": group.name,
        "columns": [entry["definition"]["name"] for entry in group.recipe["columns"]],
        "fields": fields(group.recipe),
    }


@router.get("/column-groups")
def list_column_groups(db: Database, page: Paging) -> list[dict]:
    """List group names, included columns and source fields to map."""
    groups = db.scalars(page.query(select(ColumnGroup).order_by(ColumnGroup.id))).all()
    return [summary(g) for g in page.trim(groups)]


@router.post("/tables/{table_id}/column-groups", status_code=201)
def save_column_group(table_id: int, body: SaveGroup, db: Database):
    """Save selected columns and their dependencies without rows, evidence or connections."""
    if not db.get(Table, table_id, populate_existing=True):
        raise HTTPException(404, "Unknown table")
    try:
        stages = plan(db, table_id, body.column_ids)
    except PlanError as exc:
        raise HTTPException(422, str(exc)) from None
    entries = []
    for stage in stages:
        spec = recipe_spec(db, stage["version"])
        if (
            spec.get("type") not in ("research", "reasoning")
            or spec.get("source") == "http"
        ):
            raise HTTPException(
                422, "Choose portable research, contacts or reasoning columns"
            )
        name = stage["name"]
        entries.append(
            {
                "definition": portable(db, name, stage["version"], stage["params"]),
                "segments": {
                    rule["segment"]: portable(
                        db, name, rule["recipe_version_hash"], rule["params"]
                    )
                    for rule in stage["segment_rules"]
                },
            }
        )
    try:
        recipe = Recipe(version=1, columns=entries)
    except ValidationError:
        raise HTTPException(
            422, "Choose at most 100 portable columns including prerequisites"
        ) from None
    if len(recipe.model_dump_json(exclude_unset=True)) > 250000:
        raise HTTPException(422, "Group exceeds portable recipe size limit")
    group = db.scalar(
        insert(ColumnGroup)
        .values(
            workspace_id=workspace_id(db),
            name=body.name,
            recipe=recipe.model_dump(mode="json", exclude_unset=True),
        )
        .on_conflict_do_nothing()
        .returning(ColumnGroup)
    )
    if not group:
        raise HTTPException(409, "Choose a different group name")
    result = summary(group)
    db.commit()
    return result


@router.post("/tables/{table_id}/column-groups/{group_id}", status_code=201)
def apply_column_group(table_id: int, group_id: int, body: ApplyGroup, db: Database):
    """Install a snapshot atomically. Omitted mappings match input fields by name."""
    group = get_group(db, group_id)
    table = editable(db, table_id)
    recipe = mapped(table, group.recipe, body.mapping)
    created = install(db, table, recipe)
    db.commit()
    return {"columns": created}


@router.delete("/column-groups/{group_id}", status_code=204)
def delete_column_group(group_id: int, db: Database):
    """Remove the saved group. Installed columns remain independent."""
    db.delete(get_group(db, group_id))
    db.commit()
