"""An owner manages direct clients. All day-to-day work uses the client's own key."""

import csv
from datetime import UTC, datetime
from io import StringIO
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from api.auth import Auth, Database
from api.columns import Name, Reasoning, editable, reasoning_spec, save
from api.contracts import ClientInfo, ColumnInfo, NewClientInfo, UsageReport
from api.csv_io import csv_value
from api.paging import Paging
from api.runs import Money
from shared.auth import issue_token
from shared.formulas import parse
from shared.models import (
    ClientRecipe,
    Column,
    Membership,
    ReasoningColumn,
    SharedRecipe,
    UsageCharge,
    Workspace,
)
from shared.usage import month_bounds
from shared.workspaces import workspace_id

router = APIRouter(prefix="/v1")


def account(db: Database, auth: Auth):
    if not auth or auth[1] not in ("session", "access") or auth[0]["role"] != "owner":
        raise HTTPException(403, "Owner access required")
    return auth[0]


Owner = Annotated[dict, Depends(account)]


def parent(db: Database, caller: Owner):
    if db.get(Workspace, caller["workspace_id"]).parent_id is not None:
        raise HTTPException(403, "Use the parent workspace")
    return caller


Parent = Annotated[dict, Depends(parent)]


def client_workspace(client_id: int, db: Database, caller: Parent):
    row = db.scalar(
        select(Workspace).filter_by(id=client_id, parent_id=caller["workspace_id"])
    )
    if not row:
        raise HTTPException(404, "Unknown client")
    return row


Client = Annotated[Workspace, Depends(client_workspace)]
ClientName = Annotated[str, Field(min_length=1, max_length=120)]


class NewClient(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: ClientName
    monthly_cap: Money


class Changes(NewClient):
    name: ClientName | None = None
    monthly_cap: Money | None = None


def summary(row):
    return {"id": row.id, "name": row.name, "monthly_cap": str(row.monthly_cap)}


@router.post("/clients", status_code=201, response_model=NewClientInfo)
def create_client(body: NewClient, db: Database, caller: Parent):
    """Create an isolated workspace and return its initial access key once."""
    row = Workspace(**body.model_dump(), parent_id=caller["workspace_id"])
    db.add(row)
    db.flush()
    uid = caller["user"]["id"]
    db.add(Membership(workspace_id=row.id, user_id=uid, role="owner"))
    db.flush()
    token = issue_token(db, row.id, uid, kind="access", name="Initial client key")
    data = summary(row)
    db.commit()
    return {**data, "token": token}


@router.get("/clients", response_model=list[ClientInfo])
def list_clients(db: Database, caller: Parent, page: Paging):
    """List the client workspaces directly managed by this owner."""
    return page.trim(
        [
            summary(row)
            for row in db.scalars(
                page.query(
                    select(Workspace)
                    .filter_by(parent_id=caller["workspace_id"])
                    .order_by(Workspace.id)
                )
            )
        ]
    )


@router.get("/clients/{client_id}", response_model=ClientInfo)
def get_client(client: Client):
    """Read a client's name and monthly spending cap."""
    return summary(client)


@router.patch("/clients/{client_id}", response_model=ClientInfo)
def update_client(body: Changes, db: Database, client: Client):
    """Rename a client or change the limit for subsequent paid calls."""
    if body.name is None and body.monthly_cap is None:
        raise HTTPException(422, "Supply a name or monthly cap")
    if body.name is not None:
        client.name = body.name
    if body.monthly_cap is not None:
        client.monthly_cap = body.monthly_cap
    db.commit()
    return summary(client)


@router.get("/clients/{client_id}/usage", response_model=UsageReport)
def client_usage(
    db: Database,
    client: Client,
    month: Annotated[str | None, Query(pattern=r"^[0-9]{4}-[0-9]{2}$")] = None,
    format: Literal["json", "csv"] = "json",
):
    """Report settled spend and open reservations by column and provider for a UTC month."""
    try:
        start, end = month_bounds(
            datetime.strptime(month, "%Y-%m") if month else datetime.now(UTC)
        )
    except (ValueError, OverflowError):
        raise HTTPException(422, "Choose a valid month (YYYY-MM)") from None
    month = start.strftime("%Y-%m")
    # The parent session cannot see client ORM rows. Aggregate only the verified child.
    c = UsageCharge.__table__.c
    rows = db.execute(
        select(
            c.column_name,
            c.provider,
            func.count(),
            func.sum(c.amount).filter(~c.pending),
            func.sum(c.amount).filter(c.pending),
        )
        .where(c.workspace_id == client.id, c.occurred_at >= start, c.occurred_at < end)
        .group_by(c.column_name, c.provider)
        .order_by(c.column_name, c.provider)
    )
    items = []
    spent = reserved = 0
    for column, provider, calls, paid, held in rows:
        spent += paid or 0
        reserved += held or 0
        items.append(
            {
                "column": column,
                "provider": provider,
                "calls": calls,
                "spent": str(paid or 0),
                "reserved": str(held or 0),
            }
        )
    if format == "csv":
        out = StringIO()
        writer = csv.writer(out)
        writer.writerow(["month", "column", "provider", "calls", "spent", "reserved"])
        for item in items:
            writer.writerow(map(csv_value, [month, *item.values()]))
        return Response(
            out.getvalue(),
            media_type="text/csv",
            headers={
                "Content-Disposition": f'attachment; filename="usage-{client.id}-{month}.csv"'
            },
        )
    return {
        "month": month,
        "spent": str(spent),
        "reserved": str(reserved),
        "items": items,
    }


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    params: dict[Name, str | int | float | bool] = Field(default_factory=dict)


@router.post("/shared-recipes", status_code=201)
def share_recipe(body: Reasoning, db: Database, caller: Parent):
    """Publish a reasoning template. The target table's dependencies are checked on install."""
    try:
        names = (
            parse(body.formula)[1] - body.params.keys()
            if body.formula
            else body.depends_on
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    reasoning_spec(body, names)
    recipe = SharedRecipe(template=body.model_dump())
    db.add(recipe)
    db.commit()
    return {"id": recipe.id, "template": recipe.template}


@router.put("/shared-recipes/{recipe_id}/clients/{client_id}")
def set_client_recipe(recipe_id: int, body: Settings, db: Database, client: Client):
    """Assign a parent template to one client with overrides for declared parameters."""
    recipe = db.get(SharedRecipe, recipe_id, populate_existing=True)
    if not recipe:
        raise HTTPException(404, "Unknown recipe")
    if not body.params.keys() <= recipe.template["params"].keys():
        raise HTTPException(422, "Override only declared parameters")
    db.execute(
        insert(ClientRecipe)
        .values(
            workspace_id=workspace_id(db),
            client_id=client.id,
            recipe_id=recipe_id,
            params=body.params,
        )
        .on_conflict_do_update(
            index_elements=["recipe_id", "client_id"], set_={"params": body.params}
        )
    )
    db.commit()
    return body


@router.post(
    "/tables/{table_id}/shared-recipes/{recipe_id}",
    status_code=201,
    response_model=ColumnInfo,
)
def install_recipe(table_id: int, recipe_id: int, db: Database, caller: Owner):
    """Install a snapshot of an assigned template in the calling client's table."""
    table = editable(db, table_id)
    # Only read the assignment matching both the client and its actual parent.
    parent_id = db.get(Workspace, workspace_id(db)).parent_id
    r = SharedRecipe.__table__.c
    a = ClientRecipe.__table__.c
    row = db.execute(
        select(r.template, a.params).where(
            a.workspace_id == parent_id,
            a.client_id == workspace_id(db),
            a.recipe_id == recipe_id,
            r.workspace_id == a.workspace_id,
            r.id == a.recipe_id,
        )
    ).one_or_none()
    if not row:
        raise HTTPException(404, "Unknown recipe")
    body = Reasoning.model_validate(row.template)
    body.params.update(row.params)
    names = db.scalars(select(Column.name).filter_by(table_id=table_id)).all()
    return save(db, table, body, reasoning_spec(body, names), ReasoningColumn)
