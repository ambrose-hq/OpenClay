from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from api.auth import Database
from api.paging import Paging
from api.runs import Limits
from shared.formulas import parse
from shared.models import CellRun, Column, Event, Evidence, Schedule, Table
from shared.runs import PlanError, plan
from shared.sandbox import enabled
from shared.signals import PEOPLE, position, watchable
from shared.workspaces import recipe_spec

router = APIRouter(prefix="/v1/tables/{table_id}")


SignalKind = Literal[
    "funding", "hiring", "news", "job_change", "new_hire", "promotion", "question"
]


class SignalWatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    column_id: int = Field(gt=0)
    kind: SignalKind


class Recurring(Limits):
    model_config = ConfigDict(extra="forbid")
    frequency: Literal["daily", "weekly"]
    column_ids: list[int] = Field(default_factory=list)
    alert_if: str | None = Field(None, max_length=1000)
    signals: list[SignalWatch] = Field(default_factory=list, max_length=50)


class RecurringInfo(Recurring):
    next_run: datetime
    test_mode: bool


def table(db, table_id, lock=False):
    if not db.get(Table, table_id, populate_existing=True, with_for_update=lock):
        raise HTTPException(404, "Unknown table")


def get(db, table_id):
    row = db.get(Schedule, table_id, populate_existing=True)
    if row is None:
        raise HTTPException(404, "Unknown schedule")
    return row


@router.put("/schedule", response_model=RecurringInfo)
def schedule_refresh(table_id: int, body: Recurring, db: Database):
    """Schedule daily or weekly refreshes of stale rows with a per-run budget and optional old/new alert rule."""
    table(db, table_id, True)
    try:
        plan(db, table_id, body.column_ids)
        if body.alert_if is not None and not parse(body.alert_if)[1] <= {"old", "new"}:
            raise ValueError("Use old and new in the alert formula")
    except (ValueError, PlanError) as exc:
        raise HTTPException(422, str(exc)) from None
    seen = set()
    for watch in body.signals:
        if watch.column_id in seen or (
            body.column_ids and watch.column_id not in body.column_ids
        ):
            raise HTTPException(422, "Choose one signal per scheduled column")
        seen.add(watch.column_id)
        col = db.scalar(
            select(Column).filter_by(
                table_id=table_id, id=watch.column_id, kind="research"
            )
        )
        spec = recipe_spec(db, col.recipe_version_hash) if col else {}
        if watch.kind not in watchable(spec):
            raise HTTPException(
                422,
                "Choose a contacts column with Apollo for signals about people"
                if watch.kind in PEOPLE
                else "Choose a yes or no question to the web"
                if watch.kind == "question"
                else "Choose a company research column for each signal",
            )
    row = db.get(Schedule, table_id, populate_existing=True)
    if not row:
        row = Schedule(table_id=table_id)
    row.retry_count = 0
    row.settings = {**body.model_dump(mode="json"), "test_mode": enabled(db)}
    row.next_run = datetime.now(UTC) + timedelta(
        days=1 if body.frequency == "daily" else 7
    )
    db.add(row)
    db.commit()
    return {**row.settings, "next_run": row.next_run}


@router.get("/schedule", response_model=RecurringInfo)
def read_schedule(table_id: int, db: Database):
    """Read the table's current refresh settings and next due time in UTC."""
    row = get(db, table_id)
    return {**row.settings, "next_run": row.next_run}


@router.delete("/schedule", status_code=204)
def cancel_schedule(table_id: int, db: Database):
    """Cancel future scheduled refreshes while leaving existing runs intact."""
    db.delete(get(db, table_id))
    db.commit()


def answer(event, values, key):
    value = values.get(event.payload[key])
    if event.payload.get("signal") in PEOPLE:
        if event.payload["signal"] == "new_hire" and key == "previous_result":
            return None  # They were not there.
        detail = event.signal_source
        return position(value[detail["index"]], detail["domain"]) if value else None
    return value


@router.get("/alerts")
def change_alerts(
    table_id: int, db: Database, page: Paging, signal: SignalKind | None = None
) -> list[dict]:
    """Read change alerts newest first with the old and new answers and links to the row, column and run."""
    table(db, table_id)
    query = (
        select(Event)
        .where(
            Event.type == "alert.raised", Event.payload.contains({"table_id": table_id})
        )
        .order_by(Event.id.desc())
    )
    if signal:
        query = query.where(Event.payload.contains({"signal": signal}))
    events = page.trim(db.scalars(page.query(query)).all())
    proof_ids = [
        e.payload["evidence_id"] for e in events if e.payload.get("evidence_id")
    ]
    sources = (
        {
            key: {"url": url, "quote": quote, "provider": provider}
            for key, url, quote, provider in db.execute(
                select(
                    Evidence.id, Evidence.source_url, Evidence.quote, Evidence.provider
                ).where(Evidence.table_id == table_id, Evidence.id.in_(proof_ids))
            )
        }
        if proof_ids
        else {}
    )
    values = dict(
        db.execute(
            select(CellRun.id, CellRun.value).where(
                CellRun.table_id == table_id,
                CellRun.id.in_(
                    e.payload[key]
                    for e in events
                    for key in ("previous_result", "current_result")
                ),
            )
        ).all()
    )
    return [
        {
            "id": e.id,
            "created_at": e.created_at,
            **e.payload,
            **(
                {"source": sources.get(e.payload["evidence_id"], e.signal_source)}
                if "evidence_id" in e.payload
                else {}
            ),
            "old": answer(e, values, "previous_result"),
            "new": answer(e, values, "current_result"),
        }
        for e in events
    ]
