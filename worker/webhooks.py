"""Sign each delivery attempt. Keep the event ID stable across retries and replays."""

import hashlib
import hmac
import json
import time
from datetime import UTC, datetime, timedelta

import urllib3
from cryptography.fernet import InvalidToken
from sqlalchemy import func, select

from shared.credentials import CredentialError, cipher
from shared.hooks import post
from shared.models import Event, Webhook, WebhookDelivery
from shared.workspaces import workspace_scope


def send(endpoint, event):
    binding, secret = json.loads(cipher().decrypt(endpoint.ciphertext))
    if binding != [endpoint.workspace_id, endpoint.url]:
        raise ValueError
    body = json.dumps(
        {
            "id": event.id,
            "type": event.type,
            "created_at": event.created_at.isoformat(),
            "payload": event.payload,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    stamp = str(int(time.time()))
    signature = hmac.new(
        secret.encode(), stamp.encode() + b"." + body, hashlib.sha256
    ).hexdigest()
    return post(
        endpoint.url,
        body,
        {
            "Content-Type": "application/json",
            "X-OpenClay-Timestamp": stamp,
            "X-OpenClay-Signature": "sha256=" + signature,
        },
    )


def deliver_one(db):
    item = db.scalar(
        select(WebhookDelivery)
        .where(WebhookDelivery.next_attempt <= func.now())
        .order_by(WebhookDelivery.next_attempt, WebhookDelivery.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if not item:
        return False
    with workspace_scope(db, item.workspace_id):
        endpoint = db.get(Webhook, item.endpoint_id, populate_existing=True)
        event = db.get(Event, item.event_id, populate_existing=True)
        try:
            code = send(endpoint, event)
        except (
            OSError,
            ValueError,
            InvalidToken,
            CredentialError,
            urllib3.exceptions.HTTPError,
        ):
            code = None
        now = datetime.now(UTC)
        item.attempts += 1
        item.status_code = code
        item.history = [*item.history, {"at": now.isoformat(), "status_code": code}]
        item.next_attempt = None
        if not (code and 200 <= code < 300) and item.attempts < 5:
            item.next_attempt = now + timedelta(seconds=30 * 2 ** (item.attempts - 1))
        db.flush()
    return True
