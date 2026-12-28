"""Copy a table or recover a retained version into a new table."""

from datetime import datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select

from api.auth import Auth, Database, for_good
from api.columns import editable
from api.contracts import TableCreated
from api.paging import Paging
from api.versions import definition, materialize, parts
from shared.models import Table, TableVersion, VersionPart

router = APIRouter(prefix="/v1/tables/{table_id}")


class Destination(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=200, pattern=r"^[^\x00]+$")


class CopyTable(Destination):
    include_rows: bool = False
    include_answers: bool = False


class VersionInfo(BaseModel):
    id: int
    reason: str
    actor: str
    created_at: datetime


@router.post("/copy", status_code=201, response_model=TableCreated)
def copy_table(table_id: int, body: CopyTable, db: Database):
    """Copy column definitions and optionally rows and current answers with proof into a new table."""
    table = editable(db, table_id)
    if body.include_answers and not body.include_rows:
        raise HTTPException(422, "Include rows to copy answers")
    batches = parts(db, table_id, body.include_answers) if body.include_rows else ()
    return materialize(db, body.name, definition(db, table), batches)


@router.get("/versions", response_model=list[VersionInfo])
def table_versions(table_id: int, db: Database, page: Paging):
    """List retained versions from before changes, newest first."""
    if not db.get(Table, table_id, populate_existing=True):
        raise HTTPException(404, "Unknown table")
    query = (
        select(TableVersion)
        .filter_by(table_id=table_id)
        .order_by(TableVersion.id.desc())
    )
    return page.trim(db.scalars(page.query(query)).all())


@router.delete("/versions/{version_id}", status_code=204)
def delete_table_version(table_id: int, version_id: int, db: Database, auth: Auth):
    """Permanently remove one saved version and its stored data. Owner required."""
    for_good(auth)
    removed = db.scalar(
        delete(TableVersion)
        .where(TableVersion.table_id == table_id, TableVersion.id == version_id)
        .returning(TableVersion.id)
    )
    if removed is None:
        raise HTTPException(404, "Unknown table version")
    db.commit()


@router.post(
    "/versions/{version_id}/restore", status_code=201, response_model=TableCreated
)
def restore_table(table_id: int, version_id: int, body: Destination, db: Database):
    """Restore a version into a new table with no active links or automatic runs."""
    version = db.scalar(
        select(TableVersion)
        .filter_by(id=version_id, table_id=table_id)
        .with_for_update(read=True)
    )
    if not version:
        raise HTTPException(404, "Unknown table version")
    batches = db.scalars(
        select(VersionPart.payload)
        .where(VersionPart.version_id == version.id)
        .order_by(VersionPart.part)
        .execution_options(yield_per=1)
    )
    return materialize(db, body.name, version.definition, batches)
