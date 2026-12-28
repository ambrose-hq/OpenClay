"""Ready-made columns to look through and add. Each file in recipes/ is one template."""

from functools import cache
from typing import Annotated

import yaml
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StringConstraints

from api.ai_columns import AIColumn
from api.auth import Database
from api.column_groups import ApplyGroup, fields, mapped
from api.columns import editable
from api.paging import Paging
from api.recipe_files import LIBRARY, install

router = APIRouter(prefix="/v1")
GROUPS = ["Good fit", "Good timing", "Tools and product", "People and first emails"]
Text = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=4000, pattern=r"^[^\x00]+$"
    ),
]


class TemplateColumn(BaseModel):
    name: str
    source: str | None
    definition: dict


class Template(BaseModel):
    id: str
    title: str
    about: str
    group: str
    fields: list[str]
    columns: list[TemplateColumn]


class AddTemplate(ApplyGroup):
    instructions: dict[str, Text] = Field(default_factory=dict, max_length=100)


@cache
def library():
    """The files as written, so a model is chosen when a template is added."""
    found = {p.stem: yaml.safe_load(p.read_text()) for p in LIBRARY.glob("*.yaml")}
    return dict(
        sorted(
            found.items(), key=lambda t: (GROUPS.index(t[1]["group"]), t[1]["title"])
        )
    )


def source(definition):
    """Where answers come from, in the same words as a table's own columns."""
    if "instruction" in definition:
        return "ai"
    if "answer" in definition:
        return "answer"
    return (definition.get("waterfall") or [definition.get("source")])[0]


@router.get("/templates", response_model=list[Template])
def list_templates(page: Paging):
    """List the ready-made templates with their columns and the input fields they read."""
    return page.trim(
        [
            {
                "id": key,
                **{name: saved[name] for name in ("title", "about", "group")},
                "fields": fields(saved),
                "columns": [
                    {"name": d["name"], "source": source(d), "definition": d}
                    for d in (entry["definition"] for entry in saved["columns"])
                ],
            }
            for key, saved in list(library().items())[page.offset :]
        ]
    )


@router.post("/tables/{table_id}/templates/{template_id}", status_code=201)
def add_template(
    table_id: int, template_id: str, body: AddTemplate, db: Database
) -> dict[str, list[dict]]:
    """Add a template's columns to a table without starting a run. Match its input fields, and reword what the AI is asked by column name."""
    saved = library().get(template_id)
    if saved is None:
        raise HTTPException(404, "Unknown template")
    table = editable(db, table_id)
    recipe = mapped(table, saved, body.mapping)
    written = {
        entry.definition.name: entry.definition
        for entry in recipe.columns
        if isinstance(entry.definition, AIColumn)
    }
    if not body.instructions.keys() <= written.keys():
        raise HTTPException(422, "Only columns written by AI have an instruction")
    for name, text in body.instructions.items():
        written[name].instruction = text
    created = install(db, table, recipe)
    db.commit()
    return {"columns": created}
