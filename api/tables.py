from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from api.columns import Database
from shared.models import Table

router = APIRouter()


class NewTable(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    row_key_field: str = Field(min_length=1, max_length=100)
    key_type: Literal["text", "domain"] = "text"
    fields: list[str] = Field(default_factory=list)


@router.post("/tables", status_code=201)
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
