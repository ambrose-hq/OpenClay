"""Portable definitions for research, contacts, formulas and segment rules."""

from pathlib import Path
from typing import Literal

import yaml
from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select

from api.ai_columns import AIColumn, ai_spec
from api.auth import Auth, Database
from api.calculated_columns import CalculatedColumn, calculated_spec
from api.columns import (
    AnswerColumn,
    Contacts,
    Reasoning,
    Research,
    answer_spec,
    contact_spec,
    editable,
    reasoning_spec,
    research_spec,
    version,
)
from api.http_columns import (
    PARTS,
    HttpColumn,
    http_spec,
    key_access,
    people_only,
    sees_request,
)
from api.paging import Paging
from shared.contact_checks import OPTIONS
from shared.models import Column, ReasoningColumn, ResearchColumn, Table
from shared.runs import PlanError, plan
from shared.workspaces import recipe_spec

router = APIRouter(prefix="/v1")
LIBRARY = Path(__file__).resolve().parents[1] / "recipes"


class Entry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # A bare name and formula is a yes or no rule, so that type comes first.
    definition: (
        Contacts
        | HttpColumn
        | AIColumn
        | AnswerColumn
        | Research
        | Reasoning
        | CalculatedColumn
    )
    segments: dict[str, Reasoning] = Field(default_factory=dict, max_length=100)
    hidden: bool = False


class Recipe(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal[1]
    # What the template library shows about a file. A table does not keep these.
    title: str | None = Field(None, max_length=120)
    about: str | None = Field(None, max_length=300)
    group: str | None = Field(None, max_length=60)
    columns: list[Entry] = Field(min_length=1, max_length=100)


class Upload(BaseModel):
    yaml_text: str = Field(min_length=1, max_length=250000)


class RecipeLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        values = super().construct_mapping(node, deep)
        if len(values) != len(node.value) or not all(
            isinstance(k, str) for k in values
        ):
            raise ValueError
        return values


def parse_recipe(text):
    try:
        depth = 0
        for event in yaml.parse(text, Loader=RecipeLoader):
            if getattr(event, "anchor", None) or getattr(event, "tag", None):
                raise ValueError
            if isinstance(event, yaml.events.CollectionStartEvent):
                depth += 1
                if depth > 16:
                    raise ValueError
            if isinstance(event, yaml.events.CollectionEndEvent):
                depth -= 1
        raw = yaml.load(text, Loader=RecipeLoader)
        recipe = Recipe.model_validate(raw)
        import json

        if "\\u0000" in json.dumps(recipe.model_dump(mode="json"), allow_nan=False):
            raise ValueError
        return recipe
    except (
        ValueError,
        TypeError,
        RecursionError,
        yaml.YAMLError,
        ValidationError,
        OverflowError,
    ):
        raise HTTPException(
            422, "Invalid recipe. Check version, column definitions and YAML syntax"
        ) from None


def portable(db, name, digest, params):
    spec = recipe_spec(db, digest)
    if spec.get("source") == "lookup":
        raise HTTPException(409, "Lookups are local to this workspace")
    if spec.get("source") == "contacts":
        return {
            "name": name,
            "input_field": spec["inputs"][0],
            "role": spec["role"],
            "limit": spec["limit"],
            "providers": spec["providers"],
            **{option: True for option in OPTIONS if spec.get(option)},
        }
    if spec.get("source") == "http":
        return {
            "name": name,
            **spec["request"],
            "path": spec["path"],
            "value_type": spec["value_type"],
            "cost": spec["cost"],
        }
    if spec.get("source") == "answer":
        return {
            "name": name,
            "column": spec["depends_on"][0],
            "answer": spec["answer"],
        }
    if "calculation" in spec:
        return {
            "name": name,
            "formula": spec["calculation"],
            "value_type": spec["value_type"],
        }
    if spec.get("source") == "ai":
        return {
            "name": name,
            "instruction": spec["prompt"],
            **{
                key: spec[key]
                for key in (
                    "value_type",
                    "choices",
                    "lowest",
                    "highest",
                    "provider",
                    "model",
                )
                if key in spec
            },
        }
    if spec.get("type") not in ("research", "reasoning"):
        raise HTTPException(409, "Cannot export this legacy column type")
    body = {"name": name, "params": params}
    for key in (
        "formula",
        "prompt",
        "depends_on",
        "use_examples",
        "provider",
        "model",
        "source",
        "checker",
        "checker_provider",
        "checker_model",
        "waterfall",
        "value_type",
        "answers",
    ):
        if key in spec:
            body[key] = spec[key]
    if spec["type"] == "research":
        body.pop("depends_on", None)  # The question itself names these columns.
        body["input_field"] = spec["inputs"][0]
    return body


def install(db, table, recipe):
    existing = set(db.scalars(select(Column.name).filter_by(table_id=table.id)))
    names = [entry.definition.name for entry in recipe.columns]
    if len(set(names)) != len(names) or set(names) & (
        existing | set(table.input_fields)
    ):
        raise HTTPException(
            409, "Choose distinct column names not already in the table"
        )
    available = existing | set(names)
    created = []
    specs = {}
    with db.begin_nested():
        for entry in recipe.columns:
            body = entry.definition
            if isinstance(body, Reasoning):
                spec = reasoning_spec(body, available)
                cls = ReasoningColumn
            elif isinstance(body, HttpColumn):
                spec = http_spec(db, body, table, available)
                cls = ResearchColumn
            elif isinstance(body, CalculatedColumn):
                spec = calculated_spec(body, table, available, body.name)
                cls = ResearchColumn
            elif isinstance(body, AIColumn):
                spec = ai_spec(body, table, available, body.name)
                cls = ResearchColumn
            elif isinstance(body, AnswerColumn):
                source = db.scalar(
                    select(Column).filter_by(table_id=table.id, name=body.column)
                )
                spec = answer_spec(
                    body,
                    recipe_spec(db, source.recipe_version_hash)
                    if source
                    else specs.get(body.column),
                )
                cls = ResearchColumn
            else:
                spec = (
                    contact_spec(body, table)
                    if isinstance(body, Contacts)
                    else research_spec(body, table, available)
                )
                cls = ResearchColumn
            specs[body.name] = spec
            segments = []
            for tag, rule in entry.segments.items():
                if (
                    not tag.strip()
                    or not isinstance(body, Reasoning)
                    or rule.name != body.name
                ):
                    raise HTTPException(
                        422, "Segment rules must target their reasoning column"
                    )
                segments.append(
                    {
                        "segment": tag,
                        "recipe_version_hash": version(
                            db, reasoning_spec(rule, available)
                        ),
                        "params": rule.params,
                    }
                )
            column = cls(
                name=body.name,
                table_id=table.id,
                recipe_version_hash=version(db, spec),
                params=body.params,
                segment_rules=segments,
                hidden=entry.hidden,
            )
            db.add(column)
            created.append(column)
        db.flush()
        try:
            plan(db, table.id, [])
        except PlanError as exc:
            raise HTTPException(422, str(exc)) from None
    return [{"id": c.id, "name": c.name, "kind": c.kind} for c in created]


@router.get("/recipes")
def list_recipes(page: Paging) -> list[dict[str, str]]:
    """List bundled YAML starters. Each starter expects a domain input field."""
    paths = sorted(LIBRARY.glob("*.yaml"))
    return [
        {"name": p.stem, "yaml_text": p.read_text()}
        for p in page.trim(paths[page.offset :])
    ]


@router.get(
    "/tables/{table_id}/recipe",
    response_class=Response,
    responses={200: {"content": {"application/yaml": {"schema": {"type": "string"}}}}},
)
def export_recipe(table_id: int, db: Database, auth: Auth):
    """Download column definitions and segment overrides without stored credentials, rows or observations."""
    if not db.get(Table, table_id, populate_existing=True):
        raise HTTPException(404, "Unknown table")
    entries = []
    for c in db.scalars(
        select(Column).filter_by(table_id=table_id).order_by(Column.id)
    ):
        source = recipe_spec(db, c.recipe_version_hash).get("source")
        if source == "http" and not sees_request(auth):
            raise HTTPException(
                403, f"Ask a signed-in workspace owner, because of the column {c.name}"
            )
        entries.append(
            {
                "definition": portable(db, c.name, c.recipe_version_hash, c.params),
                "segments": {
                    r["segment"]: portable(
                        db, c.name, r["recipe_version_hash"], r["params"]
                    )
                    for r in c.segment_rules
                },
                **({"hidden": True} if c.hidden else {}),
            }
        )
    if not entries:
        raise HTTPException(409, "Add a column before exporting a recipe")
    text = yaml.safe_dump(
        {"version": 1, "columns": entries}, allow_unicode=True, sort_keys=False
    )
    if len(text) > 250000 or len(entries) > 100:
        raise HTTPException(
            409, "Recipe exceeds the portable file size or column limit"
        )
    return Response(
        text,
        media_type="application/yaml",
        headers={
            "Content-Disposition": f'attachment; filename="table-{table_id}.yaml"'
        },
    )


@router.post("/tables/{table_id}/recipe", status_code=201)
def import_recipe(
    table_id: int, body: Upload, db: Database, auth: Auth
) -> dict[str, list[dict]]:
    """Validate and install a YAML recipe atomically without starting a run."""
    table = editable(db, table_id)
    recipe = parse_recipe(body.yaml_text)
    for entry in recipe.columns:
        if isinstance(entry.definition, HttpColumn):
            people_only(auth)
            key_access(auth, entry.definition.model_dump(include=PARTS))
    created = install(db, table, recipe)
    db.commit()
    return {"columns": created}
