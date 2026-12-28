"""A write-only, revocable source of rows and optional automatic enrichment."""

import json
import math
import secrets
import time
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from starlette.concurrency import run_in_threadpool

from api.auth import Auth, Database, Owner
from api.columns import editable
from api.limits import client_ip, spend
from api.requests import lock
from api.runs import Money
from api.versions import INTAKE, LARGE_IMPORT, attribution, snapshot
from shared.auth import digest
from shared.domains import normalize_domain
from shared.hashing import content_hash
from shared.models import IncomingReceipt, Row, Run, Table, TableVersion
from shared.runs import PlanError, plan
from shared.sandbox import enabled
from shared.workspaces import workspace_scope

router = APIRouter(prefix="/v1/tables/{table_id}")
public = APIRouter()


class Incoming(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mapping: dict[str, str] = Field(min_length=1, max_length=256)


class Automatic(BaseModel):
    model_config = ConfigDict(extra="forbid")
    column_ids: list[int] = Field(min_length=1, max_length=256)
    daily_budget: Money = Field(gt=0)
    cell_budget: Money = Field(gt=0)


def table_for(db, table_id, write=False):
    table = db.get(Table, table_id, populate_existing=True, with_for_update=write)
    if not table:
        raise HTTPException(404, "Unknown table")
    return table


@router.get("/incoming")
def read_incoming(table_id: int, db: Database, owner: Owner) -> dict:
    """Read the receiving path and mapping. The token is shown only on creation."""
    table = table_for(db, table_id)
    return {"path": f"/incoming/{table_id}", "mapping": table.incoming_mapping}


@router.put("/incoming")
def set_incoming(
    table_id: int, body: Incoming, db: Database, owner: Owner, response: Response
) -> dict:
    """Create or rotate a write-only token for this table."""
    table = table_for(db, table_id, True)
    fields = set(body.mapping.values())
    if (
        len(fields) != len(body.mapping)
        or not fields <= set(table.input_fields)
        or table.row_key_field not in fields
        or any(not k.strip() or "\x00" in k for k in body.mapping)
    ):
        raise HTTPException(422, "Map unique input fields including the row key")
    token = "oci_" + secrets.token_urlsafe(32)
    table.incoming_hash = digest(token)
    table.incoming_mapping = body.mapping
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return {"path": f"/incoming/{table_id}", "token": token, "mapping": body.mapping}


@router.delete("/incoming", status_code=204)
def revoke_incoming(table_id: int, db: Database, owner: Owner):
    """Revoke the table's token immediately."""
    table = table_for(db, table_id, True)
    table.incoming_hash = None
    table.incoming_mapping = None
    db.commit()


def parse_rows(data, table):
    pending = {}
    for item in data:
        if not isinstance(item, dict):
            raise HTTPException(422, "Expected objects")
        inputs = {}
        for key, target in table.incoming_mapping.items():
            if key in item:
                value = item[key]
                if (
                    isinstance(value, (list, dict))
                    or (isinstance(value, float) and not math.isfinite(value))
                    or "\x00" in str(value)
                ):
                    raise HTTPException(422, "Expected scalar fields")
                inputs[target] = "" if value is None else str(value)
        row_key = inputs.get(table.row_key_field, "").strip()
        if not row_key or len(row_key.encode()) > 1024:
            raise HTTPException(422, "Missing or oversized row key")
        if table.key_type == "domain":
            try:
                row_key = normalize_domain(row_key)
            except ValueError:
                raise HTTPException(422, "Invalid domain") from None
        pending.setdefault(row_key, {}).update(inputs)
    return pending


def accept(db, table_id, token, nonce, data):
    table = db.scalar(
        select(Table)
        .where(Table.id == table_id, Table.incoming_hash == digest(token))
        .with_for_update()
    )
    if not table:
        raise HTTPException(401, "Invalid receiving token")
    with workspace_scope(db, table.workspace_id):
        now = datetime.now(UTC)
        if nonce:
            db.execute(
                delete(IncomingReceipt).where(
                    IncomingReceipt.table_id == table_id,
                    IncomingReceipt.created_at < now - timedelta(days=1),
                )
            )
            key = digest(nonce)
            fingerprint = content_hash(data)
            receipt = db.get(IncomingReceipt, (table_id, key))
            if receipt:
                if receipt.fingerprint != fingerprint:
                    raise HTTPException(409, "Key already used for a different request")
                return
            db.add(
                IncomingReceipt(table_id=table_id, nonce=key, fingerprint=fingerprint)
            )
        pending = parse_rows(data, table)
        # One version a day, from before that day's rows, so the older ones last.
        today = select(TableVersion.id).where(
            TableVersion.table_id == table_id,
            TableVersion.actor == INTAKE,
            TableVersion.created_at > now - timedelta(days=1),
        )
        if len(pending) >= LARGE_IMPORT and not db.scalar(today.limit(1)):
            with attribution(db, INTAKE):
                snapshot(db, table_id, "Received rows")
        stmt = insert(Row)
        # The table lock serializes intake with start/resume. New keys are
        # outside a running job's pinned row list. Coalesce edits in arrival order.
        patch = func.coalesce(Row.pending_inputs, func.jsonb_build_object()).op("||")(
            stmt.excluded.inputs
        )
        if db.scalar(select(Run.id).filter_by(table_id=table_id, status="running")):
            changes = {"pending_inputs": patch}
        else:
            changes = {"inputs": Row.inputs.op("||")(patch), "pending_inputs": None}
        stmt = stmt.on_conflict_do_update(
            index_elements=[Row.table_id, Row.row_key], set_=changes
        )
        db.execute(
            stmt,
            [
                {
                    "workspace_id": table.workspace_id,
                    "table_id": table_id,
                    "row_key": key,
                    "inputs": inputs,
                }
                for key, inputs in pending.items()
            ],
        )
        db.commit()


@public.post("/incoming/{table_id}", status_code=204)
async def receive(table_id: int, request: Request, db: Database):
    """Upsert one JSON object or up to 500 objects with a receiving bearer token. Supports Idempotency-Key."""
    token = request.headers.get("authorization", "").removeprefix("Bearer ")
    if (
        not token.startswith("oci_")
        or len(token) != 47
        or request.headers.get("authorization") != "Bearer " + token
    ):
        raise HTTPException(401, "Invalid receiving token")
    with lock:
        now = time.monotonic()
        if spend(("intake-ip", client_ip(request)), 120, 60, now) or spend(
            ("intake-token", digest(token)), 60, 60, now
        ):
            raise HTTPException(429, "Too many requests", headers={"Retry-After": "60"})
    nonce = request.headers.get("idempotency-key")
    if nonce is not None and not 1 <= len(nonce.strip()) <= 160:
        raise HTTPException(422, "Invalid idempotency key")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 1_000_000:
            raise HTTPException(413, "Body too large")
        raw.extend(chunk)
    try:
        data = json.loads(raw)
        if not isinstance(data, list):
            data = [data]
        if not 1 <= len(data) <= 500:
            raise HTTPException(422, "Send between 1 and 500 objects")
        json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
    except (ValueError, RecursionError, UnicodeError):
        raise HTTPException(422, "Invalid JSON") from None
    await run_in_threadpool(accept, db, table_id, token, nonce, data)


def manage(auth):
    if auth and (auth[0]["role"] != "owner" or auth[1] == "mcp"):
        raise HTTPException(403, "Owner required")


@router.get("/auto-run")
def get_auto_run(table_id: int, db: Database) -> dict | None:
    """Read automatic run settings, or null when disabled."""
    table = table_for(db, table_id)
    if table.auto_error:
        return {"enabled": False, "reason": table.auto_error}
    return table.auto_settings


@router.put("/auto-run")
def set_auto_run(table_id: int, body: Automatic, db: Database, auth: Auth) -> dict:
    """Opt in to running selected columns on new rows under a daily UTC cap."""
    manage(auth)
    table = editable(db, table_id)
    try:
        plan(db, table_id, body.column_ids)
    except PlanError as exc:
        raise HTTPException(422, str(exc)) from None
    settings = {**body.model_dump(mode="json"), "test_mode": enabled(db, lock=True)}
    table.auto_error = None
    table.auto_settings = settings
    db.commit()
    return settings


@router.delete("/auto-run", status_code=204)
def disable_auto_run(table_id: int, db: Database, auth: Auth):
    """Stop automatic intake and clear rows awaiting an automatic run."""
    manage(auth)
    table = table_for(db, table_id, True)
    table.auto_error = None
    table.auto_settings = None
    db.execute(
        update(Row)
        .where(Row.table_id == table_id, Row.auto_pending)
        .values(auto_pending=False)
    )
    db.commit()
