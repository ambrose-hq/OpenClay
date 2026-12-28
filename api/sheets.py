"""Google Sheets without connecting a Google account: read a shared sheet, or keep one up to date."""

import logging
import re
import secrets
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urljoin, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from urllib3.exceptions import HTTPError

from api.auth import Database, Owner
from api.csv_io import Download, export_rows
from api.limits import one_of_few, spend
from api.requests import lock
from shared import hooks
from shared.auth import digest
from shared.models import SheetLink, Table
from shared.workspaces import workspace_id, workspace_scope

router = APIRouter(prefix="/v1")
public = APIRouter()

LASTS = timedelta(days=90)
LARGEST = 10_000_000  # The same limit as an uploaded CSV.
PRIVATE = (
    "This sheet can't be opened. In Google Sheets choose Share, "
    "set General access to “Anyone with the link”, then try again."
)


class SheetAddress(BaseModel):
    link: str = Field(min_length=1, max_length=2000)


class SheetText(BaseModel):
    csv_text: str


class SheetLinkState(BaseModel):
    created_at: datetime | None
    expires_at: datetime | None


class NewSheetLink(BaseModel):
    link: str


def csv_address(link):
    """Where Google serves one tab of a sheet as CSV."""
    try:
        parts = urlsplit(link.strip())
    except ValueError:
        parts = urlsplit("")
    sheet = re.match(
        r"/spreadsheets/(?:u/\d+/)?d/([A-Za-z0-9_-]{20,})(?:/|$)", parts.path
    )
    if parts.hostname != "docs.google.com" or not sheet:
        raise HTTPException(422, "Paste the full link to a Google Sheet")
    tab = parse_qs(parts.fragment).get("gid") or parse_qs(parts.query).get("gid")
    address = f"https://docs.google.com/spreadsheets/d/{sheet[1]}/export?format=csv"
    return address + (f"&gid={tab[0]}" if tab and tab[0].isdecimal() else "")


@router.post("/sheets/read", response_model=SheetText)
def read_sheet(body: SheetAddress, _: None = Depends(one_of_few)):
    """Read one tab of a Google Sheet that anyone with the link can view. Saves nothing: pass the text to the CSV import."""
    address = csv_address(body.link)
    headers = {"Accept-Encoding": "identity", "User-Agent": "OpenProspect"}
    try:
        for _hop in range(3):
            status, reply, raw = hooks.request(
                "GET", address, None, headers, limit=LARGEST, timeout=20
            )
            if status not in (301, 302, 303, 307, 308):
                break
            address = urljoin(address, reply.get("Location", ""))
            host = urlsplit(address).hostname or ""
            # A private sheet sends visitors to Google's sign-in page.
            if host != "docs.google.com" and not host.endswith(
                ".googleusercontent.com"
            ):
                raise HTTPException(422, PRIVATE)
    except (ValueError, OSError, HTTPError):
        raise HTTPException(
            422, "Google didn't send this sheet. It may be over 10 MB. Try again."
        ) from None
    if status == 429 or status >= 500:
        raise HTTPException(503, "Google Sheets is busy. Try again in a minute.")
    if status != 200 or not reply.get("Content-Type", "").startswith("text/csv"):
        raise HTTPException(422, PRIVATE)
    return {"csv_text": raw.decode("utf-8", "replace")}


def existing(db, table_id):
    table = db.get(Table, table_id, populate_existing=True)
    if table is None:
        raise HTTPException(404, "Unknown table")
    return table


@router.get("/tables/{table_id}/sheet-link", response_model=SheetLinkState)
def read_sheet_link(table_id: int, db: Database, owner: Owner):
    """Say when the table's live link was made and when it ends, without revealing it. Null means there is none."""
    existing(db, table_id)
    made = db.scalar(select(SheetLink.created_at).filter_by(table_id=table_id))
    return {"created_at": made, "expires_at": made and made + LASTS}


@router.post(
    "/tables/{table_id}/sheet-link", status_code=201, response_model=NewSheetLink
)
def make_sheet_link(table_id: int, db: Database, owner: Owner, response: Response):
    """Make a private link that always serves the table's current rows as CSV, for IMPORTDATA in Google Sheets. It works for 90 days and ends the table's earlier link. Save it: it is shown once."""
    existing(db, table_id)
    token = secrets.token_urlsafe(32)
    stmt = insert(SheetLink).values(
        workspace_id=workspace_id(db), table_id=table_id, digest=digest(token)
    )
    db.execute(
        stmt.on_conflict_do_update(
            index_elements=["table_id"],
            set_={
                "digest": stmt.excluded.digest,
                "created_at": stmt.excluded.created_at,
            },
        )
    )
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return {"link": f"/v1/sheets/{token}.csv"}


@router.delete("/tables/{table_id}/sheet-link", status_code=204)
def remove_sheet_link(table_id: int, db: Database, owner: Owner):
    """End the table's live link at once."""
    link = db.scalar(select(SheetLink).filter_by(table_id=table_id))
    if link is None:
        raise HTTPException(404, "This table has no live link")
    db.delete(link)
    db.commit()


@public.get("/v1/sheets/{token}.csv")
def sheet_csv(token: str, db: Database):
    """Serve the table's current rows to anyone who holds its live link."""
    link = db.scalar(select(SheetLink).filter_by(digest=digest(token)))
    if link is None or link.created_at + LASTS <= datetime.now(UTC):
        raise HTTPException(404, "This link has ended")
    with lock:
        wait = spend(("sheet", link.table_id), 60, 600, time.monotonic())
    if wait:
        raise HTTPException(429, "Too many reads", headers={"Retry-After": str(wait)})

    with workspace_scope(db, link.workspace_id):
        return Download(
            db,
            export_rows(db, db.get(Table, link.table_id)),
            {"Cache-Control": "no-store", "X-Robots-Tag": "noindex"},
        )


class HideLinks(logging.Filter):
    """The link is the key to the table, so keep it out of the server's log."""

    def filter(self, record):
        if isinstance(record.args, tuple):
            record.args = tuple(
                re.sub(r"/v1/sheets/[^/?]+\.csv", "/v1/sheets/(hidden).csv", part)
                if isinstance(part, str)
                else part
                for part in record.args
            )
        return True


logging.getLogger("uvicorn.access").addFilter(HideLinks())
