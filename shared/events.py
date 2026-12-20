"""Record events in the producer transaction. Delivery happens after commit."""

from copy import deepcopy

from sqlalchemy.orm import Session

from shared.formulas import formula_value
from shared.models import Event, Run


def emit(session: Session, workspace_id: int, type: str, payload: dict) -> Event:
    """Stage one JSON event. The caller controls flush, commit and rollback."""
    if session.info.get("workspace_id", workspace_id) != workspace_id:
        raise ValueError("Workspace mismatch")
    if type not in {"run.finished", "run.paused", "alert.raised"} or not isinstance(
        payload, dict
    ):
        raise ValueError("Invalid event type or payload")
    event = Event(workspace_id=workspace_id, type=type, payload=deepcopy(payload))
    session.add(event)
    return event


def end_run(
    session: Session, run: Run, checkpoint: dict, *, pause_reason: str | None = None
):
    """Call while holding the run lock. Late workers cannot duplicate a pause."""
    if run.status != "running":
        return
    payload = {
        "run_id": run.id,
        "table_id": run.table_id,
        **{
            field: checkpoint[field]
            for field in ("total", "done", "failed", "skipped", "unsupported", "spent")
        },
    }
    if pause_reason is None:
        run.status = "completed"
        emit(session, run.workspace_id, "run.finished", payload)
    else:
        run.status = "paused"
        checkpoint["reason"] = pause_reason
        emit(
            session, run.workspace_id, "run.paused", {**payload, "reason": pause_reason}
        )


def changed(db, run, previous, current):
    if (
        not run.scope.get("refresh_before")
        or previous is None
        or previous.value == current.value
    ):
        return
    selected = run.scope["column_ids"]
    if selected and current.column_id not in selected:
        return
    rule = run.scope.get("alert_if")
    if rule:
        try:
            if not formula_value(rule, {"old": previous.value, "new": current.value}):
                return
        except (TypeError, ValueError, KeyError):
            return
    # Alert destinations receive references, never the contents of a contact cell.
    emit(
        db,
        run.workspace_id,
        "alert.raised",
        {
            "table_id": run.table_id,
            "run_id": run.id,
            "column_id": current.column_id,
            "row_id": current.row_id,
            "previous_result": previous.id,
            "current_result": current.id,
        },
    )
