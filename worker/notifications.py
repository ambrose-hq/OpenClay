"""A separate consumer keeps Slack latency and failures out of cell transactions."""

from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import func, select

from integrations import slack
from shared.credentials import CredentialError
from shared.integrations import decrypt
from shared.models import Event, Integration, SlackDelivery
from shared.sandbox import enabled
from shared.signals import PEOPLE
from shared.workspaces import workspace_scope


def message(event):
    data = event.payload
    if event.type == "run.finished":
        text = f"Run {data.get('run_id')} finished. {data.get('done', 0)} completed, {data.get('failed', 0)} failed."
    else:
        text = "Alert raised."
        if data.get("signal") == "question":
            text = f"Your question was answered with yes on row {data['row_id']}, column {data['column_id']}. Observed {data['observed_at'][:10]}."
        elif data.get("signal") in ("funding", "hiring", "news", *PEOPLE):
            kind = data["signal"].replace("_", " ").capitalize()
            text = f"{kind} signal on row {data['row_id']}, column {data['column_id']}. Observed {data['observed_at'][:10]}."
        elif isinstance(data.get("alert_id"), int):
            text = f"Alert {data['alert_id']} raised."
    if isinstance(data.get("table_id"), int):
        text += f" Table {data['table_id']}."
    return {"text": text, "mrkdwn": False}


def deliver_one(db):
    item = db.scalar(
        select(SlackDelivery)
        .where(SlackDelivery.next_attempt <= func.now())
        .order_by(SlackDelivery.event_id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if item is None:
        return False
    with workspace_scope(db, item.workspace_id):
        row = db.get(Integration, item.integration_id, populate_existing=True)
        event = db.get(Event, item.event_id, populate_existing=True)
        if (
            enabled(db)
            or not row
            or not event
            or row.provider != "slack"
            or event.type not in row.events
        ):
            db.delete(item)
        else:
            try:
                slack.post(decrypt(row)["webhook_url"], message(event))
            except (CredentialError, slack.SlackError, httpx.HTTPError, ValueError):
                item.attempts += 1
                if item.attempts >= 5:
                    db.delete(item)
                else:
                    item.next_attempt = datetime.now(UTC) + timedelta(
                        seconds=30 * 2 ** (item.attempts - 1)
                    )
            else:
                db.delete(item)
        db.flush()
    return True
