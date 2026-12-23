from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from api.auth import Database
from shared.domains import normalize_domain
from shared.models import AccountNote
from shared.workspaces import workspace_id

router = APIRouter(prefix="/v1/account-notes")


class Note(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    text: str = Field(min_length=1, max_length=5000, pattern=r"^[^\x00]+$")


def canonical(domain):
    try:
        return normalize_domain(domain)
    except ValueError:
        raise HTTPException(422, "Use a company domain") from None


def get_note(db, domain):
    note = db.get(
        AccountNote, (workspace_id(db), canonical(domain)), populate_existing=True
    )
    if not note:
        raise HTTPException(404, "Unknown note")
    return note


@router.get("/{domain}", response_model=Note)
def read_note(domain: str, db: Database):
    """Read the saved note for one domain in this workspace."""
    return get_note(db, domain)


@router.put("/{domain}", response_model=Note)
def save_note(domain: str, body: Note, db: Database):
    """Explicitly save or replace a company note across workspace tables."""
    stmt = insert(AccountNote).values(
        workspace_id=workspace_id(db), domain=canonical(domain), text=body.text
    )
    db.execute(
        stmt.on_conflict_do_update(
            index_elements=["workspace_id", "domain"], set_={"text": body.text}
        )
    )
    db.commit()
    return body


@router.delete("/{domain}", status_code=204)
def remove_note(domain: str, db: Database):
    """Remove the workspace note from all tables."""
    db.delete(get_note(db, domain))
    db.commit()


def row_domain(table, row):
    if table.key_type == "domain":
        return row["inputs"].get(table.row_key_field)
    for field, value in row["inputs"].items():
        if (
            field.strip().lower()
            in {"domain", "company domain", "website", "company website", "url"}
            and value
        ):
            try:
                return normalize_domain(value)
            except ValueError:
                continue
    return None


def add_notes(db, table, rows):
    domains = {}
    for rid, row in rows.items():
        domains[rid] = row_domain(table, row)
    notes = {}
    query = select(AccountNote.domain, AccountNote.text).where(
        AccountNote.workspace_id == workspace_id(db)
    )
    # Avoid building a large IN list for workspaces without any notes.
    if len(rows) <= 500 or db.scalar(select(query.exists())):
        keys = list(set(domains.values()) - {None})
        for offset in range(0, len(keys), 5000):
            batch = query.where(AccountNote.domain.in_(keys[offset : offset + 5000]))
            notes.update(db.execute(batch).all())
    for rid, domain in domains.items():
        rows[rid]["domain"] = domain
        rows[rid]["account_note"] = notes.get(domain)
