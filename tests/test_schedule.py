from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from test_research import add, imported, run
from test_workspaces import account

from shared.models import Event, Row, Run, Workspace
from shared.provider_runtime import Result
from shared.providers import Providers
from worker.engine import work_one

OPTIONS = {"frequency": "daily", "budget": "1", "cell_budget": "0.1"}


def test_paid_refresh_only_when_stale_and_notify(client, db, monkeypatch):
    from worker.schedule import tick

    monkeypatch.setenv("OPENCLAY_PRICES", '{"pdl":0.1}')
    seen = []

    def company(self, domain):
        seen.append(domain)
        return Result({"match": True, "employee_count": len(seen)}, Decimal("0.1"))

    monkeypatch.setattr(Providers, "company", company)
    t = imported(client)
    col = add(client, t, source="pdl").json()["id"]
    assert run(client, db, t)["done"] == 1
    path = f"/v1/tables/{t}/schedule"
    saved = client.put(
        path, json={**OPTIONS, "column_ids": [col], "alert_if": "new > old"}
    )
    assert saved.is_success, saved.text
    assert not tick(db)
    due = datetime.fromisoformat(saved.json()["next_run"]) + timedelta(seconds=1)
    assert tick(db, due)
    assert not tick(db, due)
    assert work_one(db)
    db.commit()
    assert len(seen) == 2
    row = db.scalar(select(Row.id).filter_by(table_id=t))
    cell = f"/v1/tables/{t}/cells/{row}/{col}"
    change = client.get(cell).json()[0]["change"]
    assert change["kind"] == "source_changed" and change["scheduled"]
    assert change["old_quotes"] != change["new_quotes"]
    assert client.put(cell + "/correction", json={"value": 10}).is_success
    assert tick(db, due + timedelta(days=1))
    assert not work_one(db)
    assert len(seen) == 2
    event = db.scalar(select(Event).filter_by(type="alert.raised"))
    assert event.payload["column_id"] == col and event.payload["table_id"] == t
    (alert,) = client.get(f"/v1/tables/{t}/alerts").json()
    assert (alert["old"], alert["new"]) == (1, 2)
    assert client.delete(path).status_code == 204
    assert not tick(db, due + timedelta(days=2))


def test_schedule_isolation_and_fresh_rows(client, db, monkeypatch):
    from shared.models import Schedule
    from worker.schedule import tick

    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    a, alice = account(db, "alice")
    _, bob = account(db, "bob")
    db.get(Workspace, a).test_mode = True
    db.commit()
    client.headers.update(alice)
    t = imported(client)
    assert add(client, t, source="apollo").is_success
    run(client, db, t)
    path = f"/v1/tables/{t}/schedule"
    for method in ("get", "put", "delete"):
        assert (
            client.request(method, path, headers=bob, json=OPTIONS).status_code == 404
        )
    assert (
        client.put(path, json={**OPTIONS, "alert_if": "other > 1"}).status_code == 422
    )
    assert client.put(
        path, json={**OPTIONS, "frequency": "weekly", "budget": 0}
    ).is_success
    row = Row(
        workspace_id=a, table_id=t, row_key="other.org", inputs={"domain": "other.org"}
    )
    db.add(row)
    db.scalar(select(Schedule)).next_run = datetime.now(UTC) - timedelta(seconds=10)
    db.flush()
    assert tick(db)
    scheduled = db.scalar(select(Run).where(Run.status == "running"))
    assert scheduled.scope["row_ids"] == [row.id]
    assert work_one(db)
    db.commit()
    assert client.get(f"/v1/tables/{t}/alerts").json() == []
    assert client.get(f"/v1/tables/{t}/alerts", headers=bob).status_code == 404


def test_schedule_never_promotes_sandbox_to_paid_dispatch(client, db, monkeypatch):
    from sqlalchemy import func

    from worker.schedule import tick

    db.get(Workspace, 1).test_mode = True
    db.commit()
    t = imported(client)
    assert add(client, t, source="apollo").is_success
    path = f"/v1/tables/{t}/schedule"
    saved = client.put(path, json={**OPTIONS, "frequency": "weekly"})
    due = datetime.fromisoformat(saved.json()["next_run"])
    db.get(Workspace, 1).test_mode = False
    db.commit()
    assert tick(db, due)
    assert db.scalar(select(func.count()).select_from(Run)) == 0
    assert not tick(db, due)
    assert client.get(path).json()["test_mode"]


def test_refresh_bypasses_stale_provider_cache(db):
    from shared.provider_runtime import cached

    calls = []

    def send():
        calls.append(True)
        return Result({"value": len(calls)})

    def load():
        return cached(db, "pdl", "unit", {}, "test", send, ttl=100000)

    assert load().data["value"] == 1 and load().hit
    db.info["refresh_before"] = datetime.now(UTC).isoformat()
    assert load().data["value"] == 2 and load().hit


def test_retry_backoff_resets_after_success(client, db):
    from shared.models import Schedule
    from worker.schedule import tick

    t = imported(client)
    assert add(client, t, source="apollo").is_success
    url = f"/v1/tables/{t}/schedule"
    due = datetime.fromisoformat(client.put(url, json=OPTIONS).json()["next_run"])
    db.get(Workspace, 1).test_mode = True
    db.commit()
    for minutes in (5, 10, 20, 40, 80, 160, 320, 360, 360):
        assert tick(db, due)
        due += timedelta(minutes=minutes)
        assert db.get(Schedule, t).next_run == due
    db.get(Workspace, 1).test_mode = False
    db.commit()
    assert tick(db, due)
    assert db.get(Schedule, t).next_run == due + timedelta(days=1)
    assert tick(db, due + timedelta(days=1))
    assert db.get(Schedule, t).next_run == due + timedelta(days=1, minutes=5)
