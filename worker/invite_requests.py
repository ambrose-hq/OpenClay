"""Requests for an invitation are kept for 12 months, as the privacy page says."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete

from shared.models import InviteRequest

KEPT = timedelta(days=365)


def forget_old(db):
    db.execute(
        delete(InviteRequest).where(InviteRequest.asked_at < datetime.now(UTC) - KEPT)
    )
