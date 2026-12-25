"""Cap paid dispatches across every table and preview in a client workspace."""

from datetime import UTC, datetime, timedelta
from decimal import ROUND_UP, Decimal

from sqlalchemy import func, select

from shared.credentials import READERS
from shared.models import Table, UsageCharge, Workspace
from shared.workspaces import workspace_id


class MonthlyLimit(Exception):
    pass


class DailyLimit(Exception):
    pass


def month_bounds(date):
    first = datetime(date.year, date.month, 1, tzinfo=UTC)
    return first, first.replace(
        year=date.year + int(date.month == 12), month=date.month % 12 + 1
    )


def provider_for(step, model_provider):
    step = step.removesuffix(".again")
    if step.startswith(("apollo.", "hunter.", "reoon", "fullenrich")):
        return step.split(".")[0]
    if step.startswith("page-"):
        reader = step.rpartition("-")[2]
        return reader if reader in READERS else "youcom"
    return {
        "company": "pdl",
        "search": "serper",
        "search-youcom": "youcom",
        "apollo": "apollo",
        "hunter": "hunter",
    }.get(step, model_provider or step)


def day_total(wid, table_id, now):
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return select(func.coalesce(func.sum(UsageCharge.amount), 0)).where(
        UsageCharge.workspace_id == wid,
        UsageCharge.auto_table_id == table_id,
        UsageCharge.occurred_at >= day,
        UsageCharge.occurred_at < day + timedelta(days=1),
    )


def reserve(db, column, provider, ceiling, job_id=None, step=None, auto_table_id=None):
    if not ceiling:
        return None
    wid = workspace_id(db)
    # Serialize cap edits and reservations, never hold this lock over the network.
    cap = db.scalar(
        select(Workspace.monthly_cap)
        .where(Workspace.id == wid, Workspace.parent_id.is_not(None))
        .with_for_update(key_share=True)
    )
    if cap is None and auto_table_id is None:
        return None
    settings = None
    if auto_table_id is not None:
        settings = db.scalar(
            select(Table.auto_settings)
            .where(Table.id == auto_table_id)
            .with_for_update(key_share=True)
        )
        if not settings:
            raise DailyLimit
    now = datetime.now(UTC)
    start, end = month_bounds(now)
    used = (
        cap is not None
        and db.scalar(
            select(func.sum(UsageCharge.amount)).where(
                UsageCharge.workspace_id == wid,
                UsageCharge.occurred_at >= start,
                UsageCharge.occurred_at < end,
            )
        )
        or Decimal(0)
    )
    amount = ceiling.quantize(Decimal("0.00000001"), rounding=ROUND_UP)
    if settings:
        spent = db.scalar(day_total(wid, auto_table_id, now))
        if spent + amount > Decimal(settings["daily_budget"]):
            raise DailyLimit
    if cap is not None and used + amount > cap:
        raise MonthlyLimit
    charge = UsageCharge(
        auto_table_id=auto_table_id,
        workspace_id=wid,
        column_name=column,
        provider=provider,
        job_id=job_id,
        step=step,
        amount=amount,
        pending=True,
        occurred_at=now,
    )
    db.add(charge)
    return charge


def settle(charge, cost):
    if charge is not None:
        charge.amount = cost
        charge.pending = False
