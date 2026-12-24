from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from test_incoming import append, dispatch
from test_memory import calls, execute  # noqa: F401
from test_reasoning import setup
from test_research import add, imported, run
from test_run_choices import estimate
from test_schedule import OPTIONS

from shared.models import Run
from worker.schedule import tick


def path(t, col):
    return f"/v1/tables/{t}/columns/{col}"


def test_condition_only_runs_true_cells_and_skips_for_free(client, db, calls):  # noqa: F811
    t = imported(client)
    col = add(client, t, source="pdl").json()["id"]
    append(client, t)
    for formula in ("{{missing}}", "{{employees}} > 5", "open('x')"):
        assert client.patch(path(t, col), json={"run_if": formula}).status_code == 422
    saved = client.patch(path(t, col), json={"run_if": "{{count}} >= 100"})
    assert saved.is_success, saved.text
    assert Decimal(estimate(client, t)["estimated_cost"]) == Decimal("0.1")
    status = run(client, db, t)
    assert status["done"] == status["skipped"] == 1 and status["failed"] == 0
    assert calls == ["example.org"]
    assert client.patch(path(t, col), json={"run_if": None}).is_success
    assert run(client, db, t)["done"] == 1
    assert calls == ["example.org", "extra.org"]


def test_condition_orders_dependencies_guards_rename_and_delete(client, db, calls):  # noqa: F811
    t, fact, fit, _ = setup(client)
    col = add(client, t, name="size", source="pdl").json()["id"]
    assert client.patch(path(t, col), json={"run_if": "{{fit}}"}).is_success
    assert (
        client.patch(path(t, fact["id"]), json={"run_if": "{{size}} > 1"}).status_code
        == 422
    )
    assert (
        client.delete(path(t, fit["id"]), params={"confirm": "fit"}).status_code == 409
    )
    assert client.patch(path(t, fit["id"]), json={"name": "qualified"}).is_success
    items = client.get(f"/v1/tables/{t}/columns").json()
    assert items[-1]["run_if"] == "{{qualified}}"
    assert execute(client, db, t, column_ids=[col])["done"] == 3
    assert calls == ["example.org"]


def test_schedule_and_auto_skip_without_provider(client, db, calls):  # noqa: F811
    t = imported(client)
    col = add(client, t, source="pdl").json()["id"]
    assert client.patch(path(t, col), json={"run_if": "{{count}} > 500"}).is_success
    base = f"/v1/tables/{t}"
    saved = client.put(base + "/schedule", json=OPTIONS)
    assert tick(
        db, datetime.fromisoformat(saved.json()["next_run"]) + timedelta(seconds=1)
    )
    assert db.scalar(select(Run)).checkpoint["skipped"] == 1
    assert client.put(
        base + "/auto-run",
        json={"column_ids": [col], "daily_budget": 1, "cell_budget": 1},
    ).is_success
    append(client, t)
    state = dispatch(db)
    assert state.status == "completed" and state.checkpoint["skipped"] == 1
    assert Decimal(state.checkpoint["spent"]) == 0 and not calls


def test_changed_condition_pauses_queued_work(client, db, calls):  # noqa: F811
    from worker.engine import work_one

    t = imported(client)
    col = add(client, t, source="pdl").json()["id"]
    rid = client.post(f"/tables/{t}/runs", json={"budget": 1, "cell_budget": 1}).json()[
        "id"
    ]
    assert client.post(f"/runs/{rid}/stop").is_success
    assert client.patch(path(t, col), json={"run_if": "false"}).is_success
    assert client.post(f"/runs/{rid}/resume").is_success
    work_one(db)
    assert not calls
    assert client.get(f"/runs/{rid}").json()["status"] == "paused"
