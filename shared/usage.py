"""Cap paid dispatches across every table and preview in a client workspace."""

from datetime import UTC, datetime
from decimal import ROUND_UP, Decimal

from sqlalchemy import func, select

from shared.credentials import READERS
from shared.models import UsageCharge, Workspace
from shared.workspaces import workspace_id


class MonthlyLimit(Exception):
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


def reserve(db, column, provider, ceiling, job_id=None, step=None):
    if not ceiling:
        return None
    wid = workspace_id(db)
    # Serialize cap edits and reservations, never hold this lock over the network.
    cap = db.scalar(
        select(Workspace.monthly_cap)
        .where(Workspace.id == wid, Workspace.parent_id.is_not(None))
        .with_for_update(key_share=True)
    )
    if cap is None:
        return None
    now = datetime.now(UTC)
    start, end = month_bounds(now)
    used = db.scalar(
        select(func.sum(UsageCharge.amount)).where(
            UsageCharge.workspace_id == wid,
            UsageCharge.occurred_at >= start,
            UsageCharge.occurred_at < end,
        )
    ) or Decimal(0)
    amount = ceiling.quantize(Decimal("0.00000001"), rounding=ROUND_UP)
    if used + amount > cap:
        raise MonthlyLimit
    charge = UsageCharge(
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
