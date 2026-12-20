"""Import the visible values from a Clay CSV without inferring executable formulas."""

import csv
from io import StringIO

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import insert

from api.auth import Database
from shared.models import Row, Table
from shared.workspaces import workspace_id

router = APIRouter(prefix="/v1/import/clay")


class Export(BaseModel):
    model_config = ConfigDict(extra="forbid")
    csv_text: str = Field(min_length=1, max_length=10_000_000)
    name: str = Field(default="Clay export", min_length=1, max_length=200)
    key_field: str | None = None


class Layout(BaseModel):
    fields: list[str]
    row_key_field: str
    rows: int
    duplicate_lines: list[int]


class Imported(Layout):
    table_id: int
    inserted: int


def distinct(fields, label):
    name = label
    i = 2
    while name in fields:
        name = f"{label} ({i})"
        i += 1
    return name


def read_export(body, write=None):
    if "\x00" in body.csv_text or "\x00" in body.name or not body.name.strip():
        raise HTTPException(422, "Choose a named UTF-8 export without null characters")
    reader = csv.reader(
        StringIO(body.csv_text.removeprefix("\ufeff"), newline=""), strict=True
    )
    try:
        headers = next(reader, [])
        if not 1 <= len(headers) <= 256 or any(len(h) > 512 for h in headers):
            raise HTTPException(
                422, "Choose 1 to 256 columns with headers up to 512 characters"
            )
        fields = []
        for i, label in enumerate(headers, 1):
            fields.append(distinct(fields, label.strip() or f"Column {i}"))
        key = body.key_field
        if key is None:
            key = distinct(fields, "clay_row")
            fields.append(key)
        elif key not in fields:
            raise HTTPException(422, "Choose a key field from the preview")
        seen = set()
        duplicates = []
        count = 0
        for row in reader:
            if not row:
                continue
            if len(row) != len(headers):
                raise HTTPException(
                    422, f"Unexpected number of fields at CSV line {reader.line_num}"
                )
            count += 1
            if body.key_field is None:
                row.append(str(count))
            values = dict(zip(fields, row, strict=True))
            identity = values[key].strip()
            if not identity or len(identity.encode()) > 1024:
                raise HTTPException(
                    422, f"Invalid row key at CSV line {reader.line_num}"
                )
            if identity in seen:
                duplicates.append(reader.line_num)
                continue
            seen.add(identity)
            if write:
                write(identity, values)
    except csv.Error:
        raise HTTPException(
            422, f"Invalid or oversized field at CSV line {reader.line_num}"
        ) from None
    if not count:
        raise HTTPException(422, "Export at least one data row")
    return Layout(
        fields=fields, row_key_field=key, rows=count, duplicate_lines=duplicates
    )


@router.post("/preview", response_model=Layout)
def preview_clay(body: Export):
    """Validate a Clay CSV and preview distinct field names, row count, key and duplicate lines without writing."""
    return read_export(body)


@router.post("", response_model=Imported, status_code=201)
def import_clay(body: Export, db: Database):
    """Create a workspace table from exported text. Keep all rows unless a key field is explicitly chosen."""
    layout = read_export(body)
    table = Table(
        name=body.name.strip(),
        input_fields=layout.fields,
        row_key_field=layout.row_key_field,
        key_type="text",
    )
    db.add(table)
    db.flush()
    pending = []

    def write(identity, values):
        pending.append(
            {
                "table_id": table.id,
                "workspace_id": workspace_id(db),
                "row_key": identity,
                "inputs": values,
            }
        )
        if len(pending) >= 500:
            db.execute(insert(Row), pending)
            pending.clear()

    read_export(body, write)
    if pending:
        db.execute(insert(Row), pending)
    result = Imported(
        **layout.model_dump(),
        table_id=table.id,
        inserted=layout.rows - len(layout.duplicate_lines),
    )
    db.commit()
    return result
