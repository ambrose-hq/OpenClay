"""CSV boundaries. Row identity is local to one table and fixed at creation."""

import csv
import io
import json
import re
import tempfile
from typing import Annotated, Literal

import anyio
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from api.contracts import ImportReport
from api.grid import grid_columns, read_csv
from api.versions import LARGE_IMPORT, snapshot
from api.views import GridQuery, apply_query
from shared.db import get_session
from shared.domains import normalize_domain
from shared.models import Cell, CellRun, Column, Row, Table
from shared.workspaces import workspace_id

router = APIRouter(prefix="/tables")
Database = Annotated[Session, Depends(get_session)]


class ImportCSV(BaseModel):
    csv_text: str = Field(min_length=1, max_length=10_000_000)
    mapping: dict[str, str] = Field(min_length=1, max_length=256)
    row_key_field: str = Field(min_length=1)
    key_type: Literal["domain", "text"] | None = None
    name: str = Field(default="Imported table", min_length=1, max_length=200)


def parse_upload(upload: ImportCSV, key_type: str):
    reader = read_csv(upload.csv_text, strict=True)
    header = next(reader, [])
    mapping = upload.mapping
    fields = list(mapping.values())
    if (
        len(header) != len(set(header))
        or not mapping.keys() <= set(header)
        or len(fields) != len(set(fields))
        or upload.row_key_field not in fields
        or any(not field.strip() or "\x00" in field for field in [*fields, upload.name])
    ):
        raise HTTPException(
            422, "Use unique headers and map the key to a named input field"
        )
    indexes = {target: header.index(source) for source, target in mapping.items()}
    for record in reader:
        line = reader.line_num
        if len(record) != len(header) or any("\x00" in v for v in record):
            yield line, None, "invalid field count or character"
            continue
        inputs = {name: record[i] for name, i in indexes.items()}
        key = inputs[upload.row_key_field].strip()
        if not key or len(key.encode()) > 1024:
            yield line, None, "missing or oversized key"
            continue
        if key_type == "domain":
            try:
                key = normalize_domain(key)
            except ValueError as exc:
                yield line, None, str(exc)
                continue
        yield line, key, inputs


def nothing_added(invalid):
    """Say what was wrong with a file that had no row to add."""
    problems = {}
    for row in invalid:
        problems.setdefault(row["reason"], []).append(row["line"])
    parts = ["No table was made, because no row could be added."]
    # The web app reads these sentences to put them in its own words.
    for reason, lines in sorted(problems.items(), key=lambda p: -len(p[1])):
        s = "" if len(lines) == 1 else "s"
        first = ", ".join(map(str, lines[:5])) + (" and more" if lines[5:] else "")
        parts.append(f"{len(lines)} row{s}: {reason} (line{s} {first}).")
    return " ".join(parts)


@router.post("/import", response_model=ImportReport)
def create_table(upload: ImportCSV, db: Database):
    return import_csv(upload, None, db)


@router.post("/{table_id}/import", response_model=ImportReport)
def append_rows(table_id: int, upload: ImportCSV, db: Database):
    return import_csv(upload, table_id, db)


def import_csv(upload: ImportCSV, table_id: int | None, db: Session):
    fields = list(upload.mapping.values())
    key = upload.row_key_field
    key_type = upload.key_type
    if table_id is None:
        key_type = key_type or (
            "domain" if key.lower() in {"website", "url", "domain"} else "text"
        )
        table = Table(
            name=upload.name, input_fields=fields, row_key_field=key, key_type=key_type
        )
    else:
        table = db.get(Table, table_id, populate_existing=True)
        if table is None:
            raise HTTPException(404, "Table not found")
        if (
            table.row_key_field != key
            or set(table.input_fields) != set(fields)
            or (key_type is not None and key_type != table.key_type)
        ):
            raise HTTPException(422, "Mapping and key must match the existing table")

    pending = {}
    duplicates = []
    invalid = []
    try:
        for line, row_key, inputs in parse_upload(upload, table.key_type):
            if row_key is None:
                invalid.append({"line": line, "reason": inputs})
            elif row_key in pending:
                duplicates.append(line)
            else:
                pending[row_key] = (line, inputs)
    except csv.Error as exc:
        raise HTTPException(422, f"Malformed CSV: {exc}") from exc

    if table_id is None and invalid and not pending:
        raise HTTPException(422, nothing_added(invalid))
    if table_id is not None and len(pending) >= LARGE_IMPORT:
        snapshot(db, table.id, f"Imported CSV with {len(pending)} rows")
    db.add(table)
    db.flush()
    inserted = set()
    if pending:
        stmt = (
            insert(Row)
            .on_conflict_do_nothing(index_elements=[Row.table_id, Row.row_key])
            .returning(Row.row_key)
        )
        inserted.update(
            db.scalars(
                stmt,
                [
                    {
                        "workspace_id": workspace_id(db),
                        "table_id": table.id,
                        "row_key": k,
                        "inputs": inputs,
                    }
                    for k, (_, inputs) in pending.items()
                ],
            )
        )
    duplicates.extend(pending[k][0] for k in pending.keys() - inserted)
    result = {
        "table_id": table.id,
        "inserted": len(inserted),
        "duplicate_lines": sorted(duplicates),
        "invalid_rows": invalid,
    }
    db.commit()
    return result


def csv_value(value):
    if value is None:
        return ""
    if isinstance(value, str):
        if re.fullmatch(
            r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value
        ):
            return value
        # Prevent untrusted text from being interpreted as a spreadsheet formula.
        if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(
            ("\t", "\r", "\n")
        ):
            return "'" + value
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def export_rows(db, table, query=None):
    columns = db.execute(
        select(Column.id, Column.name)
        .where(Column.table_id == table.id)
        .order_by(Column.position.asc().nulls_last(), Column.id)
    ).all()
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)

    def encode(values):
        buffer.seek(0)
        buffer.truncate()
        writer.writerow(map(csv_value, values))
        return buffer.getvalue()

    yield encode(table.input_fields + [name for _, name in columns])
    if query is None:
        query = select(Row).where(Row.table_id == table.id)
    rows = db.scalars(query.order_by(Row.id).execution_options(yield_per=500))
    for batch in rows.partitions(500):
        values = db.execute(
            select(Cell.row_id, Cell.column_id, CellRun.value)
            .join(CellRun, Cell.latest_run_id == CellRun.id)
            .where(Cell.row_id.in_([row.id for row in batch]))
        )
        latest = {(row_id, column_id): value for row_id, column_id, value in values}
        yield "".join(
            encode(
                [row.inputs.get(field) for field in table.input_fields]
                + [latest.get((row.id, col)) for col, _ in columns]
            )
            for row in batch
        )


class Download(StreamingResponse):
    """A finished CSV file. Someone who reads it slowly holds no database connection."""

    media_type = "text/csv"
    longest = 300  # Seconds. After that the connection is closed.

    def __init__(self, db, rows, headers):
        file = tempfile.SpooledTemporaryFile(1_000_000)
        try:
            for part in rows:
                file.write(part.encode())
        except BaseException:
            file.close()
            raise
        db.commit()  # This gives the connection back.
        file.seek(0)
        self.file = file
        super().__init__(iter(lambda: file.read(65536), b""), headers=headers)

    async def __call__(self, scope, receive, send):
        try:
            with anyio.move_on_after(self.longest):
                await super().__call__(scope, receive, send)
        finally:
            self.file.close()


@router.get("/{table_id}/export")
def export_csv(table_id: int, db: Database, definition: GridQuery):
    table = db.get(Table, table_id, populate_existing=True)
    if table is None:
        raise HTTPException(404, "Table not found")
    query = select(Row).where(Row.table_id == table.id)
    if definition:
        query = apply_query(query, definition, table, grid_columns(db, table_id))
    return Download(
        db,
        export_rows(db, table, query),
        {"Content-Disposition": f'attachment; filename="table-{table_id}.csv"'},
    )
