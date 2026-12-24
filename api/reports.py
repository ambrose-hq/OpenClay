"""Build an allowlisted client snapshot. Public reads only access the snapshot."""

import secrets
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import cast, func, literal_column, select
from sqlalchemy.dialects.postgresql import JSONB

from api.auth import Database, Owner
from api.columns import editable
from api.grid import rejected
from shared.auth import digest
from shared.credentials import SEARCHERS
from shared.domains import normalize_domain
from shared.models import Cell, CellRun, ClientReport, Column, Evidence, Row

router = APIRouter(prefix="/v1/tables/{table_id}/reports")
public = APIRouter()


class Publish(BaseModel):
    column_id: int
    domain_field: str | None = None
    expires_in_hours: int = Field(168, ge=1, le=720)


class Read(BaseModel):
    token: str = Field(max_length=128)


def source(e):
    if e.provider.startswith("test"):
        return "Sample data"
    if e.source_url.startswith("input:"):
        return "Imported records"
    if e.provider in SEARCHERS:
        try:
            host = normalize_domain(e.source_url)
            if not any(
                k in host.split(".")
                for k in (
                    "apollo",
                    "hunter",
                    "peopledatalabs",
                    "openai",
                    "anthropic",
                    "adaption",
                    "serper",
                )
            ):
                return "https://" + host
        except ValueError:
            pass
    return "Company records"


def snapshot(db, table, body):
    field = body.domain_field or table.row_key_field
    if field not in table.input_fields:
        raise HTTPException(422, "Choose the account domain field")
    if not db.scalar(
        select(Column.id).filter_by(
            id=body.column_id, table_id=table.id, kind="reasoning"
        )
    ):
        raise HTTPException(404, "Unknown criterion")
    rows = db.execute(
        select(Row, CellRun.evidence_ids, CellRun.change)
        .join(Cell, Cell.row_id == Row.id)
        .join(CellRun, CellRun.id == Cell.latest_run_id)
        .where(
            Row.table_id == table.id,
            Cell.column_id == body.column_id,
            CellRun.value == cast(literal_column("'true'"), JSONB),
        )
        .order_by(Row.id)
    ).all()
    # Never tell a client that a company qualifies on proof the checker rejected.
    weak = rejected(db, table.id)
    proven = [item for item in rows if weak.isdisjoint(item[1])]
    left_out = len(rows) - len(proven)
    rows = proven
    ids = {i for _, refs, _ in rows for i in refs}
    evidence = {
        e.id: e
        for e in db.scalars(
            select(Evidence).where(Evidence.table_id == table.id, Evidence.id.in_(ids))
        )
    }
    accounts = []
    for row, refs, change in rows:
        try:
            domain = normalize_domain(row.inputs.get(field) or "")
        except ValueError:
            raise HTTPException(
                422, "A selected row lacks a valid account domain"
            ) from None
        facts = [evidence[i] for i in refs if i in evidence]
        sources = sorted({source(e) for e in facts})
        reason = "Meets the selection criteria."
        if (change or {}).get("kind") == "user_correction":
            reason = "Confirmed during account review."
        elif facts:
            reason = f"Meets the selection criteria based on {len(facts)} supporting fact(s)."
            for e in facts:
                if e.fact_key == "employees" and type(e.value) is int:
                    reason = f"Meets the selection criteria with {e.value:,} employees."
        accounts.append(
            {
                "domain": domain,
                "reason": reason,
                "sources": sources or ["Account review"],
            }
        )
    return accounts, left_out


@router.post("", status_code=201)
def publish_report(
    table_id: int, body: Publish, db: Database, owner: Owner, response: Response
) -> dict:
    """Publish a read-only snapshot of qualifying accounts, without those whose proof the checker rejected. Only the owner receives the new link."""
    table = editable(db, table_id)
    accounts, left_out = snapshot(db, table, body)
    token = secrets.token_urlsafe(32)
    report = ClientReport(
        table_id=table_id,
        digest=digest(token),
        expires_at=datetime.now(UTC) + timedelta(hours=body.expires_in_hours),
        accounts=accounts,
    )
    db.add(report)
    db.flush()
    response.headers["Cache-Control"] = "no-store"
    result = {
        "id": report.id,
        "link": "/report#" + token,
        "expires_at": report.expires_at,
        "count": len(accounts),
        "left_out": left_out,
    }
    db.commit()
    return result


@router.get("")
def list_reports(table_id: int, db: Database, owner: Owner) -> list[dict]:
    """List report IDs and expiration dates without revealing access tokens."""
    from shared.models import Table

    if not db.get(Table, table_id, populate_existing=True):
        raise HTTPException(404, "Unknown table")
    return [
        {"id": i, "expires_at": d}
        for i, d in db.execute(
            select(ClientReport.id, ClientReport.expires_at)
            .filter_by(table_id=table_id)
            .order_by(ClientReport.id.desc())
        )
    ]


@router.delete("/{report_id}", status_code=204)
def revoke_report(table_id: int, report_id: int, db: Database, owner: Owner):
    """Revoke the link and delete its snapshot."""
    report = db.scalar(select(ClientReport).filter_by(table_id=table_id, id=report_id))
    if not report:
        raise HTTPException(404, "Unknown report")
    db.delete(report)
    db.commit()


@public.post("/v1/reports/read")
def read_report(body: Read, db: Database, response: Response) -> dict:
    """Read only the public fields for a valid, unexpired share token."""
    report = db.scalar(
        select(ClientReport).where(
            ClientReport.digest == digest(body.token),
            ClientReport.expires_at > func.now(),
        )
    )
    if not report:
        raise HTTPException(404, "Report unavailable")
    response.headers["Cache-Control"] = "no-store"
    return {"accounts": report.accounts, "expires_at": report.expires_at}
