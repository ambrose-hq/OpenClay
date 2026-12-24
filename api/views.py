"""Apply validated grid queries before pagination. Save definitions, never results."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import Numeric, case, cast, func, literal_column, select
from sqlalchemy.orm import aliased

from api.auth import Database
from api.paging import Paging
from shared.models import (
    Cell,
    CellRun,
    CellRunEvidence,
    Column,
    Evidence,
    Job,
    Row,
    Table,
    TableView,
)

router = APIRouter(prefix="/v1/tables/{table_id}/views")


class Target(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    field: str | None = Field(None, min_length=1, pattern=r"^[^\x00]+$")
    column_id: int | None = Field(None, gt=0, le=2147483647)

    @model_validator(mode="after")
    def single_target(self):
        if (self.field is None) == (self.column_id is None):
            raise ValueError("Choose one input field or column id")
        return self


class Order(Target):
    direction: Literal["asc", "desc"] = "asc"
    numeric: bool = False


class Predicate(Target):
    op: Literal[
        "eq",
        "ne",
        "contains",
        "gt",
        "gte",
        "lt",
        "lte",
        "in",
        "blank",
        "filled",
        "failed",
        "weak",
        "proven",
    ]
    value: str | float | bool | list[str | float] | None = None

    @model_validator(mode="after")
    def check_operand(self):
        if (self.op == "in") != isinstance(self.value, list):
            raise ValueError("Give a list of values to match any of them")
        unary = self.op in {"blank", "filled", "failed", "weak", "proven"}
        if unary != (self.value is None):
            raise ValueError("Check the filter value")
        if self.op in {"failed", "weak", "proven"} and not self.column_id:
            raise ValueError("Only calculated cells have state")
        choices = self.value if isinstance(self.value, list) else [self.value]
        if not 1 <= len(choices) <= 50 or any(
            isinstance(v, str) and ("\x00" in v or len(v) > 2000) for v in choices
        ):
            raise ValueError("Invalid text filter")
        return self


class ViewQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    filters: list[Predicate] = Field(default_factory=list, max_length=12)
    sort: list[Order] = Field(default_factory=list, max_length=4)


class SavedView(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120, pattern=r"^[^\x00]+$")
    query: ViewQuery


class ViewInfo(SavedView):
    id: int


def validate(query, table, ids):
    for target in [*query.filters, *query.sort]:
        if target.field is not None and target.field not in table.input_fields:
            raise HTTPException(422, "Unknown input field")
        if target.column_id and target.column_id not in ids:
            raise HTTPException(422, "Unknown column")


def numeric(value):
    # Mixed CSV fields can contain arbitrary text. Never cast a malformed number.
    return case(
        (
            func.btrim(value).op("~")(
                r"^[+-]?([0-9]{1,200}(\.[0-9]{0,200})?|\.[0-9]{1,200})$"
            ),
            cast(value, Numeric),
        )
    )


def condition(rule, value, result):
    if rule.op in {"weak", "proven"}:
        weak = (
            select(CellRunEvidence.cell_run_id)
            .join(Evidence, Evidence.id == CellRunEvidence.evidence_id)
            .where(
                CellRunEvidence.cell_run_id == result.id,
                Evidence.verification["flagged"].as_boolean(),
            )
            .exists()
        )
        if rule.op == "weak":
            return weak
        return func.nullif(func.btrim(value), "").is_not(None) & ~weak
    if rule.op == "failed":
        latest = (
            select(Job.row_id, Job.status)
            .where(Job.column_id == rule.column_id)
            .distinct(Job.row_id)
            .order_by(Job.row_id, Job.run_id.desc())
            .subquery()
        )
        return Row.id.in_(
            select(latest.c.row_id).where(latest.c.status == "failed")
        ) & result.change["kind"].astext.is_distinct_from("user_correction")
    if rule.op in {"blank", "filled"}:
        blank = func.nullif(func.btrim(value), "").is_(None)
        return blank if rule.op == "blank" else ~blank
    if rule.op == "contains":
        return func.strpos(func.lower(value), func.lower(str(rule.value))) > 0
    if rule.op == "in":
        words = [v.strip().lower() for v in rule.value if isinstance(v, str)]
        numbers = [v for v in rule.value if isinstance(v, float)]
        return func.lower(func.btrim(value)).in_(words) | numeric(value).in_(numbers)
    if isinstance(rule.value, float):
        left, right = numeric(value), rule.value
    else:
        left, right = func.lower(value), str(rule.value).lower()
    return {
        "eq": left == right,
        "ne": (left != right) & func.nullif(func.btrim(value), "").is_not(None),
        "gt": left > right,
        "gte": left >= right,
        "lt": left < right,
        "lte": left <= right,
    }[rule.op]


def apply_query(stmt, query, table, columns):
    types = {c["id"]: c["value_type"] for c in columns}
    validate(query, table, types)
    results = {}
    for target in [*query.filters, *query.sort]:
        cid = target.column_id
        if cid and cid not in results:
            pointer, result = aliased(Cell), aliased(CellRun)
            stmt = stmt.outerjoin(
                pointer, (pointer.row_id == Row.id) & (pointer.column_id == cid)
            ).outerjoin(result, result.id == pointer.latest_run_id)
            results[cid] = result
        result = results.get(cid)
        value = (
            result.value.op("#>>")(literal_column("'{}'::text[]"))
            if cid
            else Row.inputs[target.field].astext
        )
        if isinstance(target, Predicate):
            stmt = stmt.where(condition(target, value, result))
        else:
            key = (
                numeric(value)
                if target.numeric or types.get(cid) == "number"
                else func.lower(func.nullif(func.btrim(value), ""))
            )
            stmt = stmt.order_by(
                (key.desc() if target.direction == "desc" else key.asc()).nulls_last()
            )
    return stmt


def get_view(db, table_id, view_id):
    item = db.scalar(select(TableView).filter_by(table_id=table_id, id=view_id))
    if not item:
        raise HTTPException(404, "Unknown view")
    return item


def save(db, table_id, body, view_id=None):
    table = db.get(Table, table_id, with_for_update=True)
    if not table:
        raise HTTPException(404, "Unknown table")
    validate(
        body.query,
        table,
        set(db.scalars(select(Column.id).filter_by(table_id=table_id))),
    )
    item = get_view(db, table_id, view_id) if view_id else TableView(table_id=table_id)
    match = db.scalar(select(TableView.id).filter_by(table_id=table_id, name=body.name))
    if match and match != view_id:
        raise HTTPException(409, "View name in use")
    item.name, item.query = body.name, body.query.model_dump(exclude_none=True)
    db.add(item)
    db.flush()
    info = ViewInfo(id=item.id, **body.model_dump())
    db.commit()
    return info


@router.get("")
def list_views(table_id: int, db: Database, page: Paging) -> list[ViewInfo]:
    """List this table's shared view definitions."""
    if not db.get(Table, table_id, populate_existing=True):
        raise HTTPException(404, "Unknown table")
    return page.trim(
        db.scalars(
            page.query(
                select(TableView).filter_by(table_id=table_id).order_by(TableView.id)
            )
        ).all()
    )


@router.post("", status_code=201)
def create_view(table_id: int, body: SavedView, db: Database) -> ViewInfo:
    """Save a live filter and sort for this workspace table."""
    return save(db, table_id, body)


@router.put("/{view_id}")
def replace_view(
    table_id: int, view_id: int, body: SavedView, db: Database
) -> ViewInfo:
    """Rename or replace the definition of a saved view."""
    return save(db, table_id, body, view_id)


@router.delete("/{view_id}", status_code=204)
def delete_view(table_id: int, view_id: int, db: Database):
    """Remove a view without changing any table data."""
    db.delete(get_view(db, table_id, view_id))
    db.commit()


def grid_query(
    table_id: int,
    db: Database,
    view_id: int | None = Query(None, gt=0),
    query: str | None = Query(
        None,
        max_length=12000,
        description="JSON ViewQuery with filters and sort, instead of view_id",
    ),
):
    if view_id and query is not None:
        raise HTTPException(422, "Choose a saved view or query")
    try:
        definition = ViewQuery.model_validate_json(query) if query is not None else None
    except ValidationError:
        raise HTTPException(422, "Invalid view query") from None
    if view_id:
        definition = ViewQuery.model_validate(get_view(db, table_id, view_id).query)
    return definition


GridQuery = Annotated[ViewQuery | None, Depends(grid_query)]
