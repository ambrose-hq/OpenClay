from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from api.auth import Auth, for_good
from api.columns import Database
from api.contracts import TableCreated
from shared.models import Table

router = APIRouter()


class NewTable(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    row_key_field: str = Field(min_length=1, max_length=100)
    key_type: Literal["text", "domain"] = "text"
    fields: list[str] = Field(default_factory=list)


@router.post("/tables", status_code=201, response_model=TableCreated)
def create(body: NewTable, db: Database):
    fields = body.fields or [body.row_key_field]
    if body.row_key_field not in fields or len(set(fields)) != len(fields):
        raise HTTPException(422, "Include the key in a list of unique fields")
    table = Table(
        name=body.name,
        row_key_field=body.row_key_field,
        key_type=body.key_type,
        input_fields=fields,
    )
    db.add(table)
    db.commit()
    return {"table_id": table.id}


@router.delete("/tables/{table_id}", status_code=204)
def delete_table(table_id: int, confirm: str, db: Database, auth: Auth):
    from sqlalchemy import String, cast, delete, select, text, update

    from api.columns import editable
    from api.shares import withdraw_table
    from shared.mail import cancel
    from shared.models import (
        Campaign,
    Cell,
        CellRun,
        CellRunEvidence,
        Column,
        Email,
        Evidence,
        Job,
        Receipt,
        Row,
        Run,
        Scenario,
    )

    for_good(auth)
    table = editable(db, table_id)
    if confirm != table.name:
        raise HTTPException(409, "Confirm the exact table name")
    jobs = select(Job.id).join(Run).where(Run.table_id == table_id)
    if db.scalar(
        select(Receipt.job_id).where(Receipt.job_id.in_(jobs), Receipt.result.is_(None))
    ):
        raise HTTPException(409, "Resolve outstanding charges before deleting")
    db.execute(
        text("SELECT set_config('openclay.delete_table',:id,true)"),
        {"id": str(table_id)},
    )
    db.execute(delete(Receipt).where(Receipt.job_id.in_(jobs)))
    db.execute(
        delete(Job).where(Job.run_id.in_(select(Run.id).filter_by(table_id=table_id)))
    )
    db.execute(
        delete(Cell).where(Cell.row_id.in_(select(Row.id).filter_by(table_id=table_id)))
    )
    db.execute(
        delete(CellRunEvidence).where(
            CellRunEvidence.cell_run_id.in_(
                select(CellRun.id).filter_by(table_id=table_id)
            )
        )
    )
    for model in (CellRun, Evidence, Run, Scenario, Column, Row):
        db.execute(delete(model).filter_by(table_id=table_id))
    withdraw_table(db, table_id)
    # Keep only the send times, which count toward the mailbox's daily limit.
    cancel(db, "Table deleted", Email.table_id == table_id)
    db.execute(
        update(Email)
        .where(Email.table_id == table_id)
        .values(
            address=cast(Email.id, String),
            subject="",
            body="",
            unsubscribe_url="",
            campaign_id=None,
        )
    )
    db.execute(delete(Campaign).filter_by(table_id=table_id))
    db.delete(table)
    db.commit()
