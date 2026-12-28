"""Owners agree on a fixed set of answers. No grants on the underlying table."""

import secrets
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from api.auth import Auth, Database, Owner
from api.columns import editable
from api.notes import row_domain
from api.paging import Paging
from api.reports import source
from shared.auth import digest
from shared.credentials import SEARCHERS
from shared.models import (
    AccountShare,
    Cell,
    CellRun,
    Column,
    Evidence,
    RecipeVersion,
    Row,
    ShareInvite,
)
from shared.workspaces import workspace_id

router = APIRouter(prefix="/v1/account-shares")
# The two-party metadata and snapshot are the only cross-workspace resource.
# Core queries below explicitly bind the active workspace to the permitted side.
shares = AccountShare.__table__
c = shares.c


class Grant(BaseModel):
    model_config = ConfigDict(extra="forbid")
    table_id: int
    invite_code: SecretStr = Field(min_length=1, max_length=128)
    row_ids: list[int] = Field(min_length=1, max_length=500)
    column_ids: list[int] = Field(min_length=1, max_length=30)


class GrantResult(BaseModel):
    id: int
    count: int
    status: str
    includes_contacts: bool


class Invite(BaseModel):
    invite_code: str
    expires_at: datetime


@router.post("/invites", status_code=201, response_model=Invite)
def create_share_invite(db: Database, owner: Owner, response: Response):
    """Issue a single-use code to a receiving owner. It replaces any earlier code and expires in 24 hours."""
    code = secrets.token_urlsafe(32)
    expires = datetime.now(UTC) + timedelta(days=1)
    stmt = insert(ShareInvite).values(
        workspace_id=workspace_id(db), digest=digest(code), expires_at=expires
    )
    db.execute(
        stmt.on_conflict_do_update(
            index_elements=["workspace_id"],
            set_={"digest": stmt.excluded.digest, "expires_at": expires},
        )
    )
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return {"invite_code": code, "expires_at": expires}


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
        if e.provider in SEARCHERS:
            ref["quote"] = e.quote
        evidence[e.id] = ref
    output = {}
    for row in rows:
        domain = row_domain(table, {"inputs": row.inputs})
        if not domain:
            raise HTTPException(422, "Select rows with a company domain")
        output[row.id] = {"row_id": row.id, "domain": domain, "answers": {}}
    for cell in cells:
        output[cell.row_id]["answers"][columns[cell.column_id]] = {
            "value": answer(cell.value),
            "corrected": cell.corrected,
            "evidence": [evidence[i] for i in cell.evidence_ids if i in evidence],
        }
    if any(not row["answers"] for row in output.values()):
        raise HTTPException(422, "Select researched accounts")
    versions = {cell.recipe_version_hash for cell in cells}
    versions.update(
        db.scalars(select(Column.recipe_version_hash).where(Column.id.in_(columns)))
    )
    contacts = db.scalar(
        select(RecipeVersion.content_hash)
        .where(
            RecipeVersion.content_hash.in_(versions),
            RecipeVersion.spec["source"].astext == "contacts",
        )
        .limit(1)
    )
    return list(output.values()), bool(contacts)


@router.post("", status_code=201, response_model=GrantResult)
def grant_accounts(body: Grant, db: Database, owner: Owner) -> dict:
    """Offer selected row and column snapshots to one other workspace."""
    table = editable(db, body.table_id)
    accounts, includes_contacts = project(db, table, body)
    # A single conditional DELETE consumes the capability atomically with the grant.
    invites = ShareInvite.__table__
    target = db.scalar(
        delete(invites)
        .where(
            invites.c.digest == digest(body.invite_code.get_secret_value()),
            invites.c.expires_at > func.now(),
            invites.c.workspace_id != workspace_id(db),
        )
        .returning(invites.c.workspace_id)
    )
    if target is None:
        raise HTTPException(404, "Invalid or expired share invitation")
    grant = AccountShare(
        table_id=table.id,
        target_workspace_id=target,
        granted_by=owner["user"]["id"],
        accounts=accounts,
    )
    db.add(grant)
    db.flush()
    result = {
        "id": grant.id,
        "count": len(grant.accounts),
        "status": "pending",
        "includes_contacts": includes_contacts,
    }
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
    # The row ID is only for the owner's own deletions.
    return {
        "accounts": [
            {k: v for k, v in account.items() if k != "row_id"} for account in accounts
        ]
    }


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


def withdraw_rows(db, table_id, ids):
    """Take these rows out of every share of this table, and return those found."""
    found = set()
    for share in db.scalars(
        select(AccountShare).filter_by(table_id=table_id).with_for_update()
    ):
        left = [a for a in share.accounts if a.get("row_id") not in ids]
        if len(left) < len(share.accounts):
            found |= ids & {a.get("row_id") for a in share.accounts}
            share.accounts = left
    return found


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
