import json
import secrets
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from api.auth import Database
from api.contracts import DeliveryInfo
from api.keys import KeyRoute
from api.paging import Paging
from api.partners import Owner
from shared.credentials import cipher
from shared.hooks import destination
from shared.models import Run, Webhook, WebhookDelivery, Workspace
from shared.workspaces import workspace_id

router = APIRouter(prefix="/v1", route_class=KeyRoute)


class Settings(BaseModel):
    test_mode: bool


@router.get("/settings", response_model=Settings)
def read_settings(db: Database):
    """Read whether this workspace uses deterministic zero-cost providers."""
    return db.get(Workspace, workspace_id(db))


@router.put("/settings", response_model=Settings)
def set_settings(body: Settings, db: Database, caller: Owner):
    """Select test providers for this workspace when no run is active or paused."""
    workspace = db.get(Workspace, workspace_id(db), with_for_update={"key_share": True})
    if workspace.test_mode != body.test_mode and db.scalar(
        select(Run.id).where(Run.status.in_(["running", "paused"]))
    ):
        raise HTTPException(409, "Finish active runs before changing provider mode")
    workspace.test_mode = body.test_mode
    db.commit()
    return body


class Subscription(BaseModel):
    url: str = Field(max_length=2048)
    events: list[Literal["run.finished", "run.paused", "alert.raised"]] = Field(
        min_length=1, max_length=3
    )


class Endpoint(Subscription):
    id: int


class Created(Endpoint):
    secret: str


@router.post("/webhooks", status_code=201, response_model=Created)
def subscribe(body: Subscription, db: Database, caller: Owner):
    """Register a public HTTPS receiver (up to ten per workspace). Save the signing secret from this response."""
    try:
        destination(body.url)
    except ValueError:
        raise HTTPException(422, "Choose a public HTTPS webhook URL") from None
    secret = secrets.token_urlsafe(32)
    wid = workspace_id(db)
    # Serialize the count and insert for this workspace, including concurrent requests.
    db.get(Workspace, wid, with_for_update={"key_share": True})
    if (
        db.scalar(
            select(func.count()).select_from(Webhook).where(Webhook.workspace_id == wid)
        )
        >= 10
    ):
        raise HTTPException(409, "A workspace can have up to 10 webhooks")
    ciphertext = cipher().encrypt(json.dumps([[wid, body.url], secret]).encode())
    endpoint = db.scalar(
        insert(Webhook)
        .values(workspace_id=wid, ciphertext=ciphertext, **body.model_dump())
        .on_conflict_do_nothing()
        .returning(Webhook.id)
    )
    if not endpoint:
        raise HTTPException(409, "Webhook already registered")
    db.commit()
    return {"id": endpoint, "secret": secret, **body.model_dump()}


@router.get("/webhooks", response_model=list[Endpoint])
def subscriptions(db: Database, caller: Owner, page: Paging):
    """List workspace subscriptions without signing secrets."""
    return page.trim(db.scalars(page.query(select(Webhook).order_by(Webhook.id))).all())


def endpoint(db, endpoint_id):
    item = db.get(Webhook, endpoint_id, populate_existing=True)
    if item is None:
        raise HTTPException(404, "Unknown webhook")
    return item


@router.delete("/webhooks/{endpoint_id}", status_code=204)
def unsubscribe(endpoint_id: int, db: Database, caller: Owner):
    """Remove a webhook, its pending deliveries and its delivery history."""
    db.delete(endpoint(db, endpoint_id))
    db.commit()


@router.get("/webhooks/{endpoint_id}/deliveries", response_model=list[DeliveryInfo])
def deliveries(endpoint_id: int, db: Database, caller: Owner, page: Paging):
    """Read recent deliveries, attempt times, HTTP status codes and the next retry."""
    endpoint(db, endpoint_id)
    rows = db.scalars(
        page.query(
            select(WebhookDelivery)
            .filter_by(endpoint_id=endpoint_id)
            .order_by(WebhookDelivery.id.desc())
        )
    ).all()
    return [
        {
            "id": r.id,
            "event_id": r.event_id,
            "attempts": r.attempts,
            "status_code": r.status_code,
            "history": r.history,
            "next_attempt": r.next_attempt,
        }
        for r in page.trim(rows)
    ]


@router.post("/webhooks/{endpoint_id}/deliveries/{delivery_id}/replay", status_code=202)
def replay(endpoint_id: int, delivery_id: int, db: Database, caller: Owner):
    """Queue a new signed delivery of a completed or exhausted event to its original receiver."""
    old = db.scalar(
        select(WebhookDelivery).filter_by(id=delivery_id, endpoint_id=endpoint_id)
    )
    if old is None:
        raise HTTPException(404, "Unknown delivery")
    if old.next_attempt is not None:
        raise HTTPException(409, "Delivery still pending")
    item = WebhookDelivery(endpoint_id=endpoint_id, event_id=old.event_id)
    db.add(item)
    db.commit()
    return {"id": item.id}
