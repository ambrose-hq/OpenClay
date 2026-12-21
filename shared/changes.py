from sqlalchemy import select

from shared.models import Evidence


def explain(db, previous, ids, scheduled=False, criteria=False):
    if not previous:
        return {"kind": "initial"}
    detail = {
        "previous_id": previous.id,
        "kind": "scheduled_refresh" if scheduled else "criteria_change",
    }
    if not criteria and previous.evidence_ids != ids:
        quotes = dict(
            db.execute(
                select(Evidence.id, Evidence.quote).where(
                    Evidence.id.in_([*previous.evidence_ids, *ids])
                )
            ).all()
        )
        old = [quotes[i] for i in previous.evidence_ids]
        new = [quotes[i] for i in ids]
        if old != new:
            detail.update(
                kind="source_changed",
                old_quotes=old,
                new_quotes=new,
                scheduled=scheduled,
            )
    return detail
