import os
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from api.contracts import ColumnInfo
from shared.ai_column import used
from shared.contact_checks import OPTIONS
from shared.credentials import DEFAULT_MODEL, ModelProvider
from shared.db import get_session
from shared.domains import normalize_domain
from shared.formulas import parse
from shared.models import (
    Column,
    ReasoningColumn,
    RecipeVersion,
    ResearchColumn,
    Row,
    Run,
    Schedule,
    Table,
)
from shared.runs import RENAMED, PlanError, plan
from shared.signals import watchable
from shared.workspaces import recipe_spec, workspace_id

router = APIRouter()
Database = Annotated[Session, Depends(get_session)]
Name = Annotated[str, Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_]{0,62}$")]


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: Name
    prompt: str = Field(min_length=1, max_length=300)
    value_type: Literal["string", "number", "bool", "date", "list"] = "string"


class Research(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    prompt: str = Field(min_length=1, max_length=1500)
    source: Literal["web", "pdl", "input", "apollo", "hunter", "reoon"] = "web"
    checker: bool = False
    checker_model: str | None = Field(None, min_length=1, max_length=150)
    checker_provider: ModelProvider | None = None
    waterfall: list[Literal["pdl", "apollo", "hunter", "web"]] | None = Field(
        None, min_length=1, max_length=4
    )
    input_field: str
    value_type: Literal["number", "bool", "string", "date", "list"] | None = None
    model: str = Field(
        default_factory=lambda: os.getenv("OPENCLAY_MODEL", DEFAULT_MODEL),
        min_length=1,
        max_length=150,
    )
    provider: ModelProvider = Field(
        default_factory=lambda: os.getenv("OPENCLAY_PROVIDER", "openai"),
        validate_default=True,
    )
    params: dict[str, str | int | float | bool] = Field(default_factory=dict)
    answers: list[Answer] | None = Field(None, min_length=2, max_length=5)


class AnswerColumn(BaseModel):
    """One answer of a web question that gives several."""

    model_config = ConfigDict(extra="forbid")
    name: Name
    column: Name
    answer: Name

    @property
    def params(self):
        return {}


def answer_spec(body, source):
    """Show one answer of the web question whose recipe is given."""
    found = next(
        (a for a in (source or {}).get("answers", []) if a["name"] == body.answer), None
    )
    if found is None:
        raise HTTPException(422, "Choose an answer of a web question")
    return {
        "type": "research",
        "source": "answer",
        "prompt": found["prompt"],
        "fact_key": body.name,
        "value_type": found["value_type"],
        "inputs": [],
        "depends_on": [body.column],
        "answer": body.answer,
        "fact": f"{source['fact_key']}.{body.answer}",
        "tools": [],
    }


def checker_choice(body):
    """Return the model that checks answers, or nothing when it also writes them."""
    if bool(body.checker_model) != bool(body.checker_provider):
        raise HTTPException(422, "Choose both a checker model and its provider")
    choice = (body.checker_provider, body.checker_model)
    answers = (body.provider, body.model)
    if not body.checker_model and answers == (
        os.getenv("OPENCLAY_PROVIDER", "openai"),
        os.getenv("OPENCLAY_MODEL", DEFAULT_MODEL),
    ):
        # Someone who picks another model may have no key for the default checker.
        choice = (
            os.getenv("OPENCLAY_CHECKER_PROVIDER"),
            os.getenv("OPENCLAY_CHECKER_MODEL"),
        )
    if not all(choice) or choice == answers:
        return {}
    return {"checker_provider": choice[0], "checker_model": choice[1]}


def research_spec(body, table, columns=()):
    if body.input_field not in table.input_fields:
        raise HTTPException(422, "Choose an existing input field")
    q = body.prompt.strip().lower()
    if not q:
        raise HTTPException(422, "Question is empty")
    numeric = any(
        w in q for w in ("how many", "number of", "employee count", "funding")
    )
    boolean = q.split()[0] in {
        "is",
        "are",
        "does",
        "do",
        "has",
        "have",
        "can",
        "did",
        "was",
        "were",
        "will",
    }
    kind = body.value_type or ("number" if numeric else "bool" if boolean else "string")
    if body.source == "reoon":
        kind = "string"
    spec = {
        "type": "research",
        "prompt": body.prompt,
        "fact_key": body.name,
        "value_type": kind,
        "inputs": [body.input_field],
        "source": body.source,
        "tools": [body.source],
    }
    order = body.waterfall or [body.source]
    if body.waterfall:
        if len(set(order)) != len(order) or (
            "source" in body.model_fields_set and order[0] != body.source
        ):
            raise HTTPException(
                422, "Use unique providers and put the selected source first"
            )
        spec.update(source=order[0], waterfall=order, tools=order)
    if "web" in order:
        spec.update(
            model=body.model, provider=body.provider, tools=["search", "fetch", "chat"]
        )
    if body.waterfall:
        spec["tools"] = order
    answers = [answer.model_dump() for answer in body.answers or []]
    names, secret = used("\n".join([body.prompt, *(a["prompt"] for a in answers)]))
    if (names or secret or answers) and order != ["web"]:
        raise HTTPException(
            422, "Name columns or ask for several answers in a web question only"
        )
    if secret:
        raise HTTPException(422, "Keys cannot be used in a question")
    if unknown := names - set(table.input_fields) - set(columns):
        raise HTTPException(422, "Unknown column " + sorted(unknown)[0][:100])
    spec["inputs"] += sorted(names & set(table.input_fields) - {body.input_field})
    if made := names - set(table.input_fields):
        spec["depends_on"] = sorted(made)
    if answers:
        if len({a["name"] for a in answers} | {body.name}) != len(answers) + 1:
            raise HTTPException(422, "Give the question and each answer its own name")
        spec.update(answers=answers, value_type="list")
    if set(order) & {"pdl", "apollo", "hunter"}:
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
                422,
                "Choose employee count, industry, funding or location for company enrichment",
            )
        spec["field"] = field
        if not body.value_type and field in ("employee_count", "total_funding_raised"):
            spec["value_type"] = "number"
    if body.checker:
        spec.update(
            checker=True,
            model=body.model,
            provider=body.provider,
            **checker_choice(body),
        )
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
        .values(
            workspace_id=workspace_id(db), spec=spec, content_hash=recipe.content_hash
        )
        .on_conflict_do_nothing()
    )
    return recipe.content_hash


def same_recipe(db, version_hash, spec):
    """The saved recipe when `spec` asks the same, so its answers still fit.

    Only the saved one knows the names that its columns had before.
    """
    saved = recipe_spec(db, version_hash)
    return saved if {k: v for k, v in saved.items() if k != RENAMED} == spec else spec


def put(db, table, body, spec, cls, existing=None):
    if existing is None:
        if body.name in table.input_fields or db.scalar(
            select(Column.id).filter_by(table_id=table.id, name=body.name)
        ):
            raise HTTPException(409, "Name is already in use")
        existing = cls(name=body.name, table_id=table.id)
        db.add(existing)
    else:
        spec = same_recipe(db, existing.recipe_version_hash, spec)
    with db.no_autoflush:
        existing.recipe_version_hash = version(db, spec)
        existing.params = body.params
    db.flush()
    return existing


def save(db, table, body, spec, cls, existing=None, answers=()):
    """Save a column, and one more for each of the given answers of its question."""
    existing = put(db, table, body, spec, cls, existing)
    for name in answers:
        part = AnswerColumn(name=name, column=body.name, answer=name)
        put(db, table, part, answer_spec(part, spec), ResearchColumn)
    try:
        plan(db, table.id, [])
    except PlanError as exc:
        raise HTTPException(422, str(exc)) from None
    result = {
        "id": existing.id,
        "name": existing.name,
        "spec": spec,
        "params": existing.params,
        "version": existing.recipe_version_hash,
    }
    db.commit()
    return result


@router.post("/tables/{table_id}/research", status_code=201, response_model=ColumnInfo)
def research(table_id: int, body: Research, db: Database):
    """Add a research column. In a web question {{name}} stands for a column, and each of its answers gets its own column."""
    table = editable(db, table_id)
    names = db.scalars(select(Column.name).filter_by(table_id=table.id)).all()
    spec = research_spec(body, table, names)
    answers = [answer["name"] for answer in spec.get("answers", [])]
    return save(db, table, body, spec, ResearchColumn, answers=answers)


def keep_answers(db, table, col, old, spec):
    """Update the columns that show this question's answers. Returns the new answers."""
    kept = {answer["name"] for answer in spec.get("answers", [])}
    for part in db.scalars(select(ResearchColumn).filter_by(table_id=table.id)).all():
        shown = recipe_spec(db, part.recipe_version_hash)
        if shown.get("source") != "answer" or shown["depends_on"] != [col.name]:
            continue
        if shown["answer"] not in kept:
            raise HTTPException(409, f"Delete the column {part.name} first")
        body = AnswerColumn(
            name=shown["fact_key"], column=col.name, answer=shown["answer"]
        )
        changed = same_recipe(db, part.recipe_version_hash, answer_spec(body, spec))
        part.recipe_version_hash = version(db, changed)
    before = {answer["name"] for answer in old.get("answers", [])}
    return [a["name"] for a in spec.get("answers", []) if a["name"] not in before]


class Reasoning(BaseModel):
    use_examples: bool = False
    model_config = ConfigDict(extra="forbid")
    name: Name
    formula: str | None = Field(default=None, max_length=1000)
    prompt: str | None = Field(default=None, max_length=1500)
    depends_on: list[Name] = Field(default_factory=list)
    params: dict[Name, str | int | float | bool] = Field(default_factory=dict)
    model: str = Field(
        default_factory=lambda: os.getenv("OPENCLAY_MODEL", DEFAULT_MODEL),
        min_length=1,
        max_length=150,
    )
    provider: ModelProvider = Field(
        default_factory=lambda: os.getenv("OPENCLAY_PROVIDER", "openai"),
        validate_default=True,
    )


def reasoning_spec(body, available):
    if bool(body.formula) == bool(body.prompt):
        raise HTTPException(422, "Supply one formula or judgement question")
    if set(body.params) & set(available):
        raise HTTPException(422, "Parameters cannot shadow columns")
    spec = {"type": "reasoning", "inputs": []}
    if body.use_examples:
        if body.formula or not {"industry", "employees"} <= set(body.depends_on):
            raise HTTPException(
                422, "Examples require a judgment with industry and employees"
            )
        spec["use_examples"] = True
    if body.formula:
        try:
            deps = parse(body.formula)[1] - body.params.keys()
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        spec["formula"] = body.formula
    else:
        deps = set(body.depends_on)
        spec.update(prompt=body.prompt, provider=body.provider, model=body.model)
    if not deps or not deps <= set(available) or body.name in deps:
        raise HTTPException(422, "Reference existing fact columns by name")
    spec["depends_on"] = sorted(deps)
    return spec


@router.post("/tables/{table_id}/reasoning", status_code=201, response_model=ColumnInfo)
def reasoning(table_id: int, body: Reasoning, db: Database):
    table = editable(db, table_id)
    names = db.scalars(select(Column.name).filter_by(table_id=table.id)).all()
    return save(db, table, body, reasoning_spec(body, names), ReasoningColumn)


def keep_alert(db, table, col, spec):
    """Refuse a change that would leave this column's alert with nothing to watch."""
    schedule = db.get(Schedule, table.id, populate_existing=True)
    watches = schedule.settings.get("signals", []) if schedule else []
    if not watchable(spec) and any(w["column_id"] == col.id for w in watches):
        raise HTTPException(409, "Turn off this column's alert in the schedule first")


@router.put("/tables/{table_id}/columns/{column_id}", response_model=ColumnInfo)
def edit(table_id: int, column_id: int, body: Research | Reasoning, db: Database):
    table = editable(db, table_id)
    col = db.get(Column, column_id, populate_existing=True)
    if col is None or col.table_id != table.id:
        raise HTTPException(404, "Unknown column")
    if body.name != col.name or isinstance(body, Research) != isinstance(
        col, ResearchColumn
    ):
        raise HTTPException(422, "Keep column name and type")
    names = db.scalars(select(Column.name).filter_by(table_id=table.id)).all()
    if isinstance(body, Reasoning):
        return save(db, table, body, reasoning_spec(body, names), type(col), col)
    old = recipe_spec(db, col.recipe_version_hash)
    spec = research_spec(body, table, names)
    if spec.get("answers"):
        # Its answers are saved under the name the question had at first.
        spec["fact_key"] = old["fact_key"]
    keep_alert(db, table, col, spec)
    added = keep_answers(db, table, col, old, spec)
    return save(db, table, body, spec, type(col), col, added)


class EditRow(BaseModel):
    inputs: dict[str, str] = Field(default_factory=dict)
    tags: list[str] | None = None


@router.patch("/tables/{table_id}/rows/{row_id}")
def edit_input(table_id: int, row_id: int, body: EditRow, db: Database):
    table = editable(db, table_id)
    row = db.get(Row, row_id, populate_existing=True)
    if row is None or row.table_id != table.id:
        raise HTTPException(404, "Unknown row")
    if not body.inputs.keys() <= set(table.input_fields) or any(
        "\x00" in value for value in [*body.inputs.values(), *(body.tags or [])]
    ):
        raise HTTPException(422, "Choose valid input fields and values")
    if table.row_key_field in body.inputs:
        key = body.inputs[table.row_key_field].strip()
        if not key or len(key.encode()) > 1024:
            raise HTTPException(422, "Missing or oversized row key")
        if table.key_type == "domain":
            try:
                key = normalize_domain(key)
            except ValueError:
                raise HTTPException(422, "Invalid domain") from None
        if db.scalar(
            select(Row.id).where(
                Row.table_id == table.id, Row.id != row.id, Row.row_key == key
            )
        ):
            raise HTTPException(409, "Row key already in use")
        row.row_key = key
    row.inputs = {**row.inputs, **body.inputs}
    if body.tags is not None:
        row.segment_tags = body.tags
    db.commit()
    return {"id": row.id, "inputs": row.inputs, "tags": row.segment_tags}


class Contacts(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: Name
    input_field: str
    role: str = Field(min_length=1, max_length=120)
    limit: int = Field(default=1, ge=1, le=5)
    # Apollo only when asked for, since its terms limit this use.
    providers: list[Literal["hunter", "apollo"]] = Field(
        default_factory=lambda: ["hunter"], min_length=1, max_length=2
    )
    verify_emails: bool = False
    mobile_numbers: bool = False

    @property
    def params(self):
        return {}


def contact_spec(body, table):
    if body.input_field not in table.input_fields or len(set(body.providers)) != len(
        body.providers
    ):
        raise HTTPException(422, "Choose a domain field and distinct providers")
    # Leave options out when off, so existing recipes keep their hashes.
    options = [option for option in OPTIONS if getattr(body, option)]
    return {
        "type": "research",
        "source": "contacts",
        "value_type": "list",
        "role": body.role,
        "prompt": body.role,
        "fact_key": body.name,
        "inputs": [body.input_field],
        "providers": body.providers,
        "limit": body.limit,
        "tools": body.providers + [OPTIONS[o].split(".")[0] for o in options],
        **dict.fromkeys(options, True),
    }


@router.post("/tables/{table_id}/contacts", status_code=201, response_model=ColumnInfo)
def find_work_contacts(table_id: int, body: Contacts, db: Database):
    """Add a research column for named work contacts by domain and job title. Start a budgeted run to populate it."""
    table = editable(db, table_id)
    return save(db, table, body, contact_spec(body, table), ResearchColumn)


@router.put("/tables/{table_id}/contacts/{column_id}", response_model=ColumnInfo)
def edit_contacts(table_id: int, column_id: int, body: Contacts, db: Database):
    """Change who a contacts column finds and how. People already found stay until its next run."""
    table = editable(db, table_id)
    col = db.get(Column, column_id, populate_existing=True)
    if col is None or col.table_id != table.id:
        raise HTTPException(404, "Unknown column")
    current = recipe_spec(db, col.recipe_version_hash)
    if body.name != col.name or current.get("source") != "contacts":
        raise HTTPException(422, "Keep column name and type")
    # A renamed column keeps the name its earlier results were saved under.
    spec = {**contact_spec(body, table), "fact_key": current["fact_key"]}
    keep_alert(db, table, col, spec)
    return save(db, table, body, spec, type(col), col)
