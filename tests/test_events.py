from decimal import Decimal

import pytest
from sqlalchemy import select
from test_runs import OPTIONS, sheet

from shared.provider_runtime import Result
from shared.runs import start
from shared.workspaces import workspace_scope
from worker.engine import work_one


def events(db):
    from shared.models import Event

    return db.scalars(select(Event).order_by(Event.id)).all()


def test_run_events_and_no_work_completion(db):
    table = sheet(db, 2)
    first = start(db, table, OPTIONS)
    assert work_one(db)
    assert events(db) == []
    assert work_one(db)
    second = start(db, table, OPTIONS)
    results = events(db)
    assert [e.type for e in results] == ["run.finished", "run.finished"]
    assert [e.payload["run_id"] for e in results] == [first.id, second.id]
    assert results[0].payload["done"] == results[1].payload["skipped"] == 2
    assert all(
        e.workspace_id == first.workspace_id and e.payload["table_id"] == table
        for e in results
    )


def test_budget_pause_then_resume(client, db):
    run = start(db, sheet(db, 1), OPTIONS | {"budget": "0"})

    def paid(spec, params, fields, parents, meter):
        meter.call("lookup", Decimal(1), lambda _: Result({}, Decimal("0.5")))
        return True, "formula"

    assert work_one(db, paid)
    assert not work_one(db, paid)
    (paused,) = events(db)
    assert paused.type == "run.paused" and paused.payload["reason"] == "budget"
    assert client.post(
        f"/runs/{run.id}/resume", json={"budget": 1, "cell_budget": 1}
    ).is_success
    assert work_one(db, paid)
    assert [e.type for e in events(db)] == ["run.paused", "run.finished"]
    assert Decimal(events(db)[1].payload["spent"]) == Decimal("0.5")


def test_early_stop_emits_once(db):
    run = start(db, sheet(db, 3, {"unknown": {"missing": "value"}}), OPTIONS)
    while work_one(db):
        pass
    (event,) = events(db)
    assert run.status == "paused" and event.type == "run.paused"
    assert event.payload["reason"] == "early stop"


def test_emit_rollback_and_isolation(db):
    from shared.events import emit
    from shared.models import Workspace

    other = Workspace(name="Other")
    db.add(other)
    db.flush()
    with workspace_scope(db, other.id):
        with pytest.raises(ValueError):
            emit(db, 1, "alert.raised", {})
        with pytest.raises(ValueError):
            emit(db, other.id, "unknown", {})
        with db.begin_nested() as savepoint:
            emit(db, other.id, "alert.raised", {"alert_id": 1})
            db.flush()
            assert len(events(db)) == 1
            savepoint.rollback()
        assert events(db) == []
        emit(db, other.id, "alert.raised", {"alert_id": 2})
        db.flush()
    with workspace_scope(db, 1):
        assert events(db) == []
    assert events(db)[0].payload == {"alert_id": 2}
