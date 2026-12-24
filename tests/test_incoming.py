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
