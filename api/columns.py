from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from shared.db import get_session
from shared.models import Column, RecipeVersion, ResearchColumn, Run, Table

router = APIRouter()
Database = Annotated[Session, Depends(get_session)]
Name = Annotated[str, Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_]{0,62}$")]


class Research(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    prompt: str = Field(min_length=1, max_length=1500)
    source: Literal["web", "pdl", "input"] = "web"
    input_field: str
    value_type: Literal["number", "bool", "string", "date", "list"] | None = None
    model: str = Field(default="gpt-4o-mini", min_length=1, max_length=150)
    provider: Literal["openai", "anthropic"] = "openai"
    params: dict[str, str | int | float | bool] = Field(default_factory=dict)


def research_spec(body, table):
    if body.input_field not in table.input_fields:
        raise HTTPException(422, "Choose an existing input field")
    q = body.prompt.strip().lower()
    if not q:
        raise HTTPException(422, "Question is empty")
    numeric = any(
        w in q for w in ("how many", "number of", "employee count", "funding")
    )
    boolean = q.split()[0] in {"is", "are", "does", "do", "has", "have", "can"}
    kind = body.value_type or ("number" if numeric else "bool" if boolean else "string")
    spec = {
        "type": "research",
        "prompt": body.prompt,
        "fact_key": body.name,
        "value_type": kind,
        "inputs": [body.input_field],
        "source": body.source,
        "tools": [body.source],
    }
    if body.source == "web":
        spec.update(
            model=body.model, provider=body.provider, tools=["search", "fetch", "chat"]
        )
    if body.source == "pdl":
        field = next(
            (
                field
                for word, field in [
                    ("employee", "employee_count"),
                    ("funding", "total_funding_raised"),
                    ("industry", "industry"),
                    ("location", "location"),
                ]
                if word in q
            ),
            None,
        )
        if not field:
            raise HTTPException(
                422, "Choose employee count, industry, funding or location for PDL"
            )
        spec["field"] = field
        if not body.value_type and field in ("employee_count", "total_funding_raised"):
            spec["value_type"] = "number"
    return spec


def editable(db, table_id):
    table = db.get(Table, table_id, with_for_update=True)
    if table is None:
        raise HTTPException(404, "Unknown table")
    if db.scalar(select(Run.id).filter_by(table_id=table_id, status="running")):
        raise HTTPException(409, "Stop the run first")
    return table


def version(db, spec):
    recipe = RecipeVersion(spec)
    db.execute(
        insert(RecipeVersion)
        .values(spec=spec, content_hash=recipe.content_hash)
        .on_conflict_do_nothing()
    )
    return recipe.content_hash


def save(db, table, body, spec, cls, existing=None):
    if existing is None:
        if body.name in table.input_fields or db.scalar(
            select(Column.id).filter_by(table_id=table.id, name=body.name)
        ):
            raise HTTPException(409, "Name is already in use")
        existing = cls(name=body.name, table_id=table.id)
        db.add(existing)
    with db.no_autoflush:
        existing.recipe_version_hash = version(db, spec)
        existing.params = body.params
    db.flush()
    result = {
        "id": existing.id,
        "name": existing.name,
        "spec": spec,
        "params": existing.params,
        "version": existing.recipe_version_hash,
    }
    db.commit()
    return result


@router.post("/tables/{table_id}/research", status_code=201)
def research(table_id: int, body: Research, db: Database):
    table = editable(db, table_id)
    return save(db, table, body, research_spec(body, table), ResearchColumn)
