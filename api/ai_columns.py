"""Columns that a model writes from facts already in the table."""

import os
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import select

from api.auth import Database
from api.columns import DEFAULT_MODEL, Name, editable, save
from api.contracts import ColumnInfo
from api.http_columns import column_names
from api.limits import one_of_few
from api.runs import Money
from api.scenarios import PreviewMeter
from shared.ai_column import used
from shared.credentials import CredentialError
from shared.models import Column, ResearchColumn, Row, Table
from shared.provider_runtime import ProviderError
from shared.providers import ModelProvider
from shared.runs import latest
from shared.workspaces import recipe_spec
from worker.ai import write
from worker.research import Unsupported

router = APIRouter(prefix="/v1/tables/{table_id}/ai")
Choice = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]


class Writer(BaseModel):
    """Which model writes."""

    model_config = ConfigDict(extra="forbid")
    model: str = Field(
        default_factory=lambda: os.getenv("OPENCLAY_MODEL", DEFAULT_MODEL),
        min_length=1,
        max_length=150,
    )
    provider: ModelProvider = Field(
        default_factory=lambda: os.getenv("OPENCLAY_PROVIDER", "openai"),
        validate_default=True,
    )


class Instruction(Writer):
    instruction: str = Field(min_length=1, max_length=4000)
    value_type: Literal["string", "number", "bool", "date", "list"] = "string"
    choices: list[Choice] | None = Field(None, min_length=2, max_length=50)
    lowest: float | None = Field(None, allow_inf_nan=False)
    highest: float | None = Field(None, allow_inf_nan=False)

    @model_validator(mode="after")
    def fits(self):
        if not self.instruction.strip() or "\x00" in self.instruction:
            raise ValueError("Write an instruction")
        if self.choices and (
            self.value_type != "string"
            or len({c.casefold() for c in self.choices}) != len(self.choices)
        ):
            raise ValueError("Use different text choices")
        limits = [n for n in (self.lowest, self.highest) if n is not None]
        if limits and (self.value_type != "number" or limits != sorted(limits)):
            raise ValueError("Use limits with a number, lowest first")
        return self


class AIColumn(Instruction):
    name: Name

    @property
    def params(self):
        return {}


def ai_spec(body, table, columns, name):
    names, secret = used(body.instruction)
    if secret:
        raise HTTPException(422, "Keys cannot be used in an instruction")
    if unknown := names - set(table.input_fields) - set(columns):
        raise HTTPException(422, "Unknown column " + sorted(unknown)[0][:100])
    if not names:
        raise HTTPException(422, "Use at least one column in the instruction")
    limits = {
        k: getattr(body, k)
        for k in ("choices", "lowest", "highest")
        if getattr(body, k) is not None
    }
    return {
        "type": "research",
        "source": "ai",
        "prompt": body.instruction.strip(),
        "fact_key": name,
        "value_type": body.value_type,
        "inputs": sorted(names & set(table.input_fields)),
        "depends_on": sorted(names - set(table.input_fields)),
        "tools": ["chat"],
        "provider": body.provider,
        "model": body.model,
        **limits,
    }


@router.post("", status_code=201, response_model=ColumnInfo)
def add_ai_column(table_id: int, body: AIColumn, db: Database):
    """Add a column that a model writes from other columns: text, a category, a number, a date, a list or yes or no."""
    table = editable(db, table_id)
    spec = ai_spec(body, table, column_names(db, table_id), body.name)
    return save(db, table, body, spec, ResearchColumn)


@router.put("/{column_id}", response_model=ColumnInfo)
def edit_ai_column(table_id: int, column_id: int, body: AIColumn, db: Database):
    """Replace the instruction behind an AI column. Its name stays the same."""
    table = editable(db, table_id)
    col = db.get(Column, column_id, populate_existing=True)
    if col is None or col.table_id != table.id:
        raise HTTPException(404, "Unknown column")
    current = recipe_spec(db, col.recipe_version_hash)
    if body.name != col.name or current.get("source") != "ai":
        raise HTTPException(422, "Keep column name and type")
    # A renamed column keeps the name its earlier results were saved under.
    spec = ai_spec(body, table, column_names(db, table_id), current["fact_key"])
    return save(db, table, body, spec, ResearchColumn, col)


def known_values(db, table_id, row_ids):
    """The table, its column names, and what the chosen rows hold now, by row."""
    table = db.get(Table, table_id, populate_existing=True)
    if table is None:
        raise HTTPException(404, "Unknown table")
    ids = list(dict.fromkeys(row_ids))
    rows = dict(
        db.execute(
            select(Row.id, Row.inputs).where(Row.table_id == table_id, Row.id.in_(ids))
        ).all()
    )
    if len(rows) != len(ids):
        raise HTTPException(404, "Unknown row")
    names = dict(
        db.execute(select(Column.id, Column.name).filter_by(table_id=table_id)).all()
    )
    cells = latest(db, ids, list(names))
    return (
        table,
        list(names.values()),
        {
            i: {**rows[i], **{names[c]: x.value for c, x in cells.get(i, {}).items()}}
            for i in ids
        },
    )


class Trial(Instruction):
    row_ids: list[int] = Field(min_length=1, max_length=5)
    budget: Money = Decimal("0.05")


@router.post("/try", dependencies=[Depends(one_of_few)])
def try_instruction(table_id: int, body: Trial, db: Database) -> dict:
    """Write answers for up to five rows within a budget, without saving them. A null value is left blank in a run."""
    table, columns, rows = known_values(db, table_id, body.row_ids)
    spec = ai_spec(body, table, columns, "answer")
    meter = PreviewMeter(db, body.budget)
    meter.column_name, meter.provider = "ai column preview", body.provider
    answers = []
    for row_id, values in rows.items():
        try:
            value = write(spec, values, meter)
        except Unsupported:
            value = None
        except (ProviderError, CredentialError) as error:
            raise HTTPException(422, str(error)) from None
        answers.append({"row_id": row_id, "value": value})
    return {
        "answers": answers,
        "cost": str(meter.cost),
        "test_mode": meter.test_mode,
    }
