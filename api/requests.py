"""Authenticated access-key limits and durable, fail-closed replay of writes."""

import hashlib
import json
import os
import threading
import time
from datetime import UTC, datetime, timedelta

from cryptography.fernet import InvalidToken
from fastapi import HTTPException, Response
from sqlalchemy import delete, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from api.limits import spend
from shared.auth import digest
from shared.credentials import CredentialError, cipher
from shared.models import WriteRequest

lock = threading.Lock()


class Replay(Exception):
    def __init__(self, body, status, media_type):
        self.response = Response(
            body,
            status,
            media_type=media_type,
            headers={"Idempotency-Replayed": "true"},
        )


async def replay_response(request, exc):
    return exc.response


def admit(db, key, request):
    with lock:
        wait = spend(
            ("access", key.id),
            max(1, int(os.getenv("OPENCLAY_KEY_RPM", "120"))),
            60,
            time.monotonic(),
        )
    if wait:
        raise HTTPException(
            429, "Access key rate limit reached", headers={"Retry-After": str(wait)}
        )
    if not hasattr(request.state, "fingerprint"):
        return
    keys = request.headers.getlist("idempotency-key")
    if (
        len(keys) != 1
        or not 1 <= len(keys[0]) <= 160
        or not keys[0].isascii()
        or not keys[0].isprintable()
        or not keys[0].strip()
    ):
        raise HTTPException(
            422, "Use one printable Idempotency-Key of 1 to 160 characters"
        )
    try:
        box = cipher()
    except CredentialError:
        raise HTTPException(503, "Configure encryption for write replay") from None
    wid, kid, nonce = key.workspace_id, key.id, digest(keys[0])
    fingerprint = request.state.fingerprint
    db.execute(
        delete(WriteRequest).where(
            WriteRequest.created_at < datetime.now(UTC) - timedelta(hours=24)
        )
    )
    created = db.scalar(
        insert(WriteRequest)
        .values(workspace_id=wid, key_id=kid, nonce=nonce, fingerprint=fingerprint)
        .on_conflict_do_nothing()
        .returning(WriteRequest.key_id)
    )
    if created is None:
        row = db.get(WriteRequest, (kid, nonce), populate_existing=True)
        if not row or row.fingerprint != fingerprint:
            raise HTTPException(409, "Idempotency key used with different input")
        if not row.response:
            raise HTTPException(409, "Write is in progress or its outcome is unknown")
        try:
            metadata, body = box.decrypt(row.response).split(b"\n", 1)
            binding, status, media_type = json.loads(metadata)
            if binding != [wid, kid, nonce, fingerprint]:
                raise InvalidToken
        except (ValueError, InvalidToken):
            raise HTTPException(409, "Saved response unavailable") from None
        raise Replay(body, status, media_type)
    # Commit the claim before side effects, including non-transactional CRM posts.
    db.commit()
    request.state.claim = (db.get_bind(), box, wid, kid, nonce, fingerprint)


def finish(claim, status, media_type, body):
    bind, box, wid, kid, nonce, fingerprint = claim
    metadata = json.dumps([[wid, kid, nonce, fingerprint], status, media_type]).encode()
    with (
        Session(bind, join_transaction_mode="create_savepoint") as ledger,
        ledger.begin(),
    ):
        ledger.execute(
            update(WriteRequest)
            .where(
                WriteRequest.workspace_id == wid,
                WriteRequest.key_id == kid,
                WriteRequest.nonce == nonce,
                WriteRequest.fingerprint == fingerprint,
            )
            .values(response=box.encrypt(metadata + b"\n" + body))
        )


async def replay_writes(request, call_next):
    if (
        request.method in {"POST", "PUT", "PATCH", "DELETE"}
        and "idempotency-key" in request.headers
        and request.headers.get("authorization", "").lower().startswith("bearer ")
        and request.url.path.startswith(
            ("/v1/", "/tables", "/keys", "/csv/", "/runs/", "/scenarios/")
        )
    ):
        data = [
            request.method,
            request.url.path,
            request.url.query,
            request.headers.get("content-type"),
            hashlib.sha256(await request.body()).hexdigest(),
        ]
        request.state.fingerprint = digest(json.dumps(data))
    response = await call_next(request)
    if claim := getattr(request.state, "claim", None):
        body = b"".join([chunk async for chunk in response.body_iterator])
        await run_in_threadpool(
            finish,
            claim,
            response.status_code,
            response.headers.get("content-type"),
            body,
        )
        return Response(body, response.status_code, headers=dict(response.headers))
    return response
