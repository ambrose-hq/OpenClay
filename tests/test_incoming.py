from decimal import Decimal

from sqlalchemy import select
from test_memory import calls  # noqa: F401
from test_partners import auth, create, partner  # noqa: F401
from test_research import add, imported
from test_workspaces import account, hosted  # noqa: F401

from shared.models import Row, Run, Table, UsageCharge
from worker.automatic import tick_automatic
from worker.engine import work_one

MAPPING = {"mapping": {"site": "domain", "size": "count"}}


def receive(client, t):
    response = client.put(f"/v1/tables/{t}/incoming", json=MAPPING)
    assert response.is_success, response.text
    return response.json()["path"], auth(response.json()["token"])


def test_write_only_replay_rotation_and_limits(client, db, hosted):  # noqa: F811
    _, owner = account(db, "anna")
    client.headers.update(owner)
    t = imported(client)
    other = imported(client)
    url, token = receive(client, t)
    assert token["Authorization"][7:] not in db.get(Table, t).incoming_hash
    assert client.get(f"/tables/{t}", headers=token).status_code == 401
    assert client.post(f"/incoming/{other}", headers=token, json={}).status_code == 401
    data = [
        {"site": "test.org", "size": 5},
        {"site": "test.org", "size": 9},
        {"site": "example.org", "size": 6},
    ]
    key = {**token, "Idempotency-Key": "once"}
    assert client.post(url, json=data, headers=key).status_code == 204
    assert client.post(
        url, json={"site": "test.org", "size": 8}, headers=token
    ).is_success
    assert client.post(url, json=data, headers=key).status_code == 204
    assert client.post(url, json=data[:1], headers=key).status_code == 409
    assert {
        r.row_key: r.inputs["count"]
        for r in db.scalars(select(Row).filter_by(table_id=t))
    } == {"test.org": "8", "example.org": "6"}
    assert not tick_automatic(db)
    assert (
        client.post(url, json=[{"site": "ok.org"}, {}], headers=token).status_code
        == 422
    )
    assert client.post(url, json=data * 200, headers=token).status_code == 422
    assert client.post(url, content="a" * 1000001, headers=token).status_code == 413
    _, next_token = receive(client, t)
    assert client.post(url, json=data, headers=token).status_code == 401
    assert client.post(url, json=data, headers=next_token).is_success
    assert client.delete(f"/v1/tables/{t}/incoming").is_success
    assert client.post(url, json=data, headers=next_token).status_code == 401
    assert client.get(f"/v1/tables/{t}/incoming").json()["mapping"] is None
    assert len(client.get(f"/tables/{t}").json()["rows"]) == 2


def enable(client, t, cap="0.15"):
    col = add(client, t, source="pdl").json()["id"]
    path = f"/v1/tables/{t}/auto-run"
    body = {"column_ids": [col], "daily_budget": cap, "cell_budget": "1"}
    assert client.get(path).json() is None
    assert client.put(path, json={**body, "daily_budget": 0}).status_code == 422
    res = client.put(path, json=body)
    assert res.is_success, res.text
    return path


def dispatch(db):
    assert tick_automatic(db)
    db.commit()
    while work_one(db):
        pass
    return db.scalar(select(Run).order_by(Run.id.desc()))


def append(client, t):
    res = client.post(
        f"/tables/{t}/import",
        json={
            "csv_text": "site,size\\nextra.org,45\\n".replace("\\n", "\n"),
            "mapping": {"site": "domain", "size": "count"},
            "row_key_field": "domain",
        },
    )
    assert res.is_success, res.text


def test_new_rows_only_and_daily_limit_across_runs(client, db, hosted, calls):  # noqa: F811
    _, owner = account(db, "anna")
    client.headers.update(owner)
    t = imported(client)
    url, token = receive(client, t)
    path = enable(client, t)
    assert not tick_automatic(db)
    assert client.post(
        url, json=[{"site": "new.org"}, {"site": "example.org"}], headers=token
    ).is_success
    assert dispatch(db).status == "completed"
    assert calls == ["new.org"]
    assert not tick_automatic(db)
    append(client, t)
    run = dispatch(db)
    assert run.status == "paused" and run.checkpoint["reason"] == "daily budget", (
        run.checkpoint
    )
    assert calls == ["new.org"]
    assert db.scalar(select(UsageCharge.amount)) == Decimal("0.10")
    assert client.delete(path).is_success
    assert client.post(url, json={"site": "later.org"}, headers=token).is_success
    assert not tick_automatic(db)


def test_monthly_limit_applies_before_dispatch(client, db, partner, calls):  # noqa: F811
    client.headers.update(auth(create(client, cap="0.05")["token"]))
    t = imported(client)
    enable(client, t)
    append(client, t)
    run = dispatch(db)
    assert run.status == "paused" and run.checkpoint["reason"] == "monthly cap", (
        run.checkpoint
    )
    assert calls == []


def test_receiver_rate_and_ownership(client, db, hosted):  # noqa: F811
    _, owner = account(db, "anna")
    _, other = account(db, "other")
    client.headers.update(owner)
    t = imported(client)
    assert (
        client.put(f"/v1/tables/{t}/incoming", json=MAPPING, headers=other).status_code
        == 404
    )
    url, token = receive(client, t)
    for _ in range(60):
        assert client.post(url, json={}, headers=token).status_code == 422
    assert (
        client.post(url, json={"site": "later.org"}, headers=token).status_code == 429
    )


def test_pending_reservations_and_next_utc_day(client, db):
    from datetime import timedelta

    import pytest

    from shared.usage import DailyLimit, reserve

    t = imported(client)
    enable(client, t)
    charge = reserve(db, "first", "pdl", Decimal("0.1"), auto_table_id=t)
    db.flush()
    with pytest.raises(DailyLimit):
        reserve(db, "second", "pdl", Decimal("0.1"), auto_table_id=t)
    charge.occurred_at -= timedelta(days=1)
    assert reserve(db, "second", "pdl", Decimal("0.1"), auto_table_id=t).pending


def test_active_run_accepts_new_keys_and_defers_edits(client, db, hosted, calls):  # noqa: F811
    _, owner = account(db, "anna")
    client.headers.update(owner)
    t = imported(client)
    url, token = receive(client, t)
    enable(client, t, "1")
    assert (
        client.post(url, json={"site": "one.org", "size": 1}, headers=token).status_code
        == 204
    )
    assert tick_automatic(db)
    db.commit()
    body = [{"site": "two.org", "size": 2}, {"site": "one.org", "size": 3}]
    key = {**token, "Idempotency-Key": "busy"}
    assert client.post(url, json=body, headers=key).status_code == 204
    assert (
        client.post(url, json={"site": "one.org", "size": 4}, headers=token).status_code
        == 204
    )
    assert client.post(url, json=body, headers=key).status_code == 204

    def counts():
        return {
            r.row_key: r.inputs["count"]
            for r in db.scalars(select(Row).filter_by(table_id=t))
        }

    assert counts()["one.org"] == "1" and counts()["two.org"] == "2"
    assert not tick_automatic(db)
    assert work_one(db)
    db.commit()
    assert dispatch(db).status == "completed"
    assert counts()["one.org"] == "4" and calls == ["one.org", "two.org"]
    assert not tick_automatic(db)


def test_deferred_updates_drain_without_auto_run(client, db, hosted):  # noqa: F811
    _, owner = account(db, "anna")
    client.headers.update(owner)
    t = imported(client)
    url, token = receive(client, t)
    add(client, t, source="input", input_field="count")
    assert client.post(
        f"/tables/{t}/runs", json={"budget": 1, "cell_budget": 1}
    ).is_success
    assert (
        client.post(
            url, json={"site": "example.org", "size": 12}, headers=token
        ).status_code
        == 204
    )
    assert work_one(db)
    db.commit()
    assert tick_automatic(db)
    db.commit()
    row = db.scalar(select(Row).filter_by(table_id=t))
    assert row.inputs["count"] == "12" and row.pending_inputs is None
    assert not tick_automatic(db)


def tomorrow(db):
    from datetime import timedelta

    for charge in db.scalars(select(UsageCharge)):
        charge.occurred_at -= timedelta(days=1)
    db.commit()


def test_daily_resume_and_new_arrivals_share_one_wait(client, db, hosted, calls):  # noqa: F811
    _, owner = account(db, "anna")
    client.headers.update(owner)
    t = imported(client)
    url, token = receive(client, t)
    enable(client, t)
    for i in range(3):
        assert (
            client.post(url, json={"site": f"a{i}.org"}, headers=token).status_code
            == 204
        )
        if i < 2:
            run = dispatch(db)
    assert run.status == "paused" and run.checkpoint["reason"] == "daily budget"
    assert not tick_automatic(db)
    assert len(list(db.scalars(select(Run)))) == 2
    tomorrow(db)
    assert dispatch(db).id == run.id and run.status == "completed"
    assert calls == ["a0.org", "a1.org"]
    pending = dispatch(db)
    assert pending.status == "paused" and not tick_automatic(db)
    tomorrow(db)
    assert dispatch(db).status == "completed"
    assert calls == ["a0.org", "a1.org", "a2.org"]
    assert not tick_automatic(db)


def test_batch_spans_days_and_user_stop_is_final(client, db, hosted, calls):  # noqa: F811
    _, owner = account(db, "anna")
    client.headers.update(owner)
    t = imported(client)
    url, token = receive(client, t)
    enable(client, t)
    assert client.post(
        url, json=[{"site": f"a{i}.org"} for i in range(3)], headers=token
    ).is_success
    run = dispatch(db)
    assert run.status == "paused" and run.checkpoint["reason"] == "daily budget"
    tomorrow(db)
    assert dispatch(db).id == run.id and run.status == "paused"
    assert calls == ["a0.org", "a1.org"]
    assert client.post(f"/runs/{run.id}/stop").is_success
    tomorrow(db)
    assert not tick_automatic(db) and run.status == "stopped"
    assert not work_one(db)


def test_auto_column_delete_guard_and_invalid_settings(client, db):
    t = imported(client)
    path = enable(client, t)
    settings = client.get(path).json()
    col = settings["column_ids"][0]
    url = f"/v1/tables/{t}/columns/{col}"
    assert client.get(url + "/dependencies").json()["auto_run"] is True
    res = client.delete(url, params={"confirm": "employees"})
    assert res.status_code == 409 and "auto-run" in res.text
    assert client.delete(path).is_success
    assert client.delete(url, params={"confirm": "employees"}).is_success
    # An old installation might still contain a dangling selection.
    db.get(Table, t).auto_settings = settings
    db.commit()
    append(client, t)
    assert tick_automatic(db)
    db.commit()
    error = client.get(path).json()
    assert error["enabled"] is False and "column" in error["reason"]
    assert not tick_automatic(db)


def test_one_busy_token_leaves_room_for_others(client, db, hosted):  # noqa: F811
    from api.limits import buckets

    _, owner = account(db, "anna")
    client.headers.update(owner)
    busy, first = receive(client, imported(client))
    quiet, second = receive(client, imported(client))
    replies = [client.post(busy, json={}, headers=first).status_code for _ in range(130)]
    assert replies == [422] * 60 + [429] * 70
    assert client.post(quiet, json={}, headers=second).status_code == 422
    # Made-up tokens stop at the address's limit, and are not remembered after it.
    made_up = [{"Authorization": "Bearer oci_" + f"{n:043d}"} for n in range(80)]
    codes = [client.post(busy, json={}, headers=token).status_code for token in made_up]
    assert codes[0] == 401 and codes[-1] == 429
    assert sum(key[0] == "intake-token" for key in buckets) <= 61
