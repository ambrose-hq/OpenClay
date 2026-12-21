"""Owners agree on a fixed set of answers. No grants on the underlying table."""

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select, update

from api.auth import Auth, Database, Owner
from api.columns import editable
from api.notes import row_domain
from api.paging import Paging
from api.reports import source
from shared.models import AccountShare, Cell, CellRun, Column, Evidence, Row, Workspace
from shared.workspaces import workspace_id

router = APIRouter(prefix="/v1/account-shares")
# The two-party metadata and snapshot are the only cross-workspace resource.
# Core queries below explicitly bind the active workspace to the permitted side.
shares = AccountShare.__table__
c = shares.c


class Grant(BaseModel):
    model_config = ConfigDict(extra="forbid")
    table_id: int
    target_workspace_id: int
    row_ids: list[int] = Field(min_length=1, max_length=500)
    column_ids: list[int] = Field(min_length=1, max_length=30)


def unavailable():
    return HTTPException(404, "Unknown share")


def answer(value):
    if not isinstance(value, list):
        return value
    safe = []
    for item in value:
        if isinstance(item, dict):
            safe.append(
                {
                    key: v
                    for key, v in item.items()
                    if key in {"name", "title", "email", "confidence"}
                    and isinstance(v, (str, int, float))
                }
            )
        elif isinstance(item, (int, str, float)):
            safe.append(item)
    return safe


def project(db, table, body):
    columns = dict(
        db.execute(
            select(Column.id, Column.name).where(
                Column.table_id == table.id, Column.id.in_(body.column_ids)
            )
        ).all()
    )
    rows = db.scalars(
        select(Row)
        .where(Row.table_id == table.id, Row.id.in_(body.row_ids))
        .order_by(Row.id)
    ).all()
    if len(rows) != len(set(body.row_ids)) or set(columns) != set(body.column_ids):
        raise HTTPException(404, "Unknown account or column")
    cells = db.scalars(
        select(CellRun)
        .join(Cell, Cell.latest_run_id == CellRun.id)
        .where(
            CellRun.table_id == table.id,
            CellRun.row_id.in_(body.row_ids),
            CellRun.column_id.in_(body.column_ids),
        )
    ).all()
    ids = {i for result in cells for i in result.evidence_ids}
    evidence = {}
    for e in db.scalars(
        select(Evidence).where(Evidence.table_id == table.id, Evidence.id.in_(ids))
    ):
        ref = {"source": source(e), "date": e.fetched_at.isoformat()}
        if e.provider == "serper":
            ref["quote"] = e.quote
        evidence[e.id] = ref
    output = {}
    for row in rows:
        domain = row_domain(table, {"inputs": row.inputs})
        if not domain:
            raise HTTPException(422, "Select rows with a company domain")
        output[row.id] = {"domain": domain, "answers": {}}
    for cell in cells:
        output[cell.row_id]["answers"][columns[cell.column_id]] = {
            "value": answer(cell.value),
            "corrected": cell.corrected,
            "evidence": [evidence[i] for i in cell.evidence_ids if i in evidence],
        }
    if any(not row["answers"] for row in output.values()):
        raise HTTPException(422, "Select researched accounts")
    return list(output.values())


@router.post("", status_code=201)
def grant_accounts(body: Grant, db: Database, owner: Owner) -> dict:
    """Offer selected row and column snapshots to one other workspace."""
    table = editable(db, body.table_id)
    if workspace_id(db) == body.target_workspace_id:
        raise HTTPException(422, "Choose a different workspace")
    if not db.get(Workspace, body.target_workspace_id):
        raise HTTPException(404, "Unknown workspace")
    grant = AccountShare(
        table_id=table.id,
        target_workspace_id=body.target_workspace_id,
        granted_by=owner["user"]["id"],
        accounts=project(db, table, body),
    )
    db.add(grant)
    db.flush()
    result = {"id": grant.id, "count": len(grant.accounts), "status": "pending"}
    db.commit()
    return result


def parties(db):
    wid = workspace_id(db)
    return or_(c.workspace_id == wid, c.target_workspace_id == wid)


@router.get("")
def account_shares(db: Database, owner: Owner, page: Paging) -> list[dict]:
    """List invitations and the consent timeline without returning account data."""
    stmt = (
        select(
            c.id,
            c.workspace_id,
            c.target_workspace_id,
            c.granted_at,
            c.accepted_at,
            c.revoked_at,
            c.revoked_by,
            func.jsonb_array_length(c.accounts).label("count"),
        )
        .where(parties(db))
        .order_by(c.id.desc())
    )
    records = page.trim([dict(r) for r in db.execute(page.query(stmt)).mappings()])
    return records


@router.post("/{share_id}/accept")
def accept_accounts(share_id: int, db: Database, owner: Owner) -> dict:
    """The invited owner accepts a pending grant. Revoked grants cannot be restored."""
    changed = db.scalar(
        update(shares)
        .where(
            c.id == share_id,
            c.target_workspace_id == workspace_id(db),
            c.accepted_at.is_(None),
            c.revoked_at.is_(None),
        )
        .values(accepted_by=owner["user"]["id"], accepted_at=func.now())
        .returning(c.id)
    )
    if not changed:
        raise unavailable()
    db.commit()
    return {"id": changed, "status": "accepted"}


@router.get("/{share_id}")
def shared_accounts(
    share_id: int, db: Database, response: Response, auth: Auth
) -> dict:
    """Read an accepted snapshot only as its intended recipient."""
    if not auth:
        raise unavailable()
    accounts = db.scalar(
        select(c.accounts).where(
            c.id == share_id,
            c.target_workspace_id == workspace_id(db),
            c.accepted_at.is_not(None),
            c.revoked_at.is_(None),
        )
    )
    if accounts is None:
        raise unavailable()
    response.headers["Cache-Control"] = "no-store"
    return {"accounts": accounts}


@router.delete("/{share_id}", status_code=204)
def withdraw_accounts(share_id: int, db: Database, owner: Owner):
    """Either owner can immediately erase the payload and record revocation."""
    changed = db.scalar(
        update(shares)
        .where(c.id == share_id, parties(db), c.revoked_at.is_(None))
        .values(revoked_at=func.now(), revoked_by=owner["user"]["id"], accounts=[])
        .returning(c.id)
    )
    if not changed:
        raise unavailable()
    db.commit()


def withdraw_table(db, table_id):
    db.execute(
        update(AccountShare)
        .where(
            AccountShare.table_id == table_id,
            AccountShare.workspace_id == workspace_id(db),
        )
        .values(
            revoked_at=func.coalesce(AccountShare.revoked_at, func.now()),
            table_id=None,
            accounts=[],
        )
    )
