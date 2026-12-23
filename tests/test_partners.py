from decimal import Decimal

import pytest
from test_reasoning import setup
from test_research import add, imported, run
from test_scenarios import preview
from test_workspaces import account

from shared.provider_runtime import Result
from shared.providers import Providers

ROOT = "/v1/clients"


def auth(token):
    return {"Authorization": "Bearer " + token}


@pytest.fixture
def partner(client, db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    monkeypatch.setenv("OPENCLAY_PRICES", '{"pdl":0.1}')
    _, owner = account(db, "agency")
    secret = client.post(
        "/v1/access-keys", headers=owner, json={"name": "partner"}
    ).json()["token"]
    client.headers.update(auth(secret))
    return auth(secret)


def create(client, name="Client A", cap="0.10"):
    r = client.post(ROOT, json={"name": name, "monthly_cap": cap})
    assert r.status_code == 201, r.text
    return r.json()


def test_only_parent_can_manage_client(client, db, partner):
    customer = create(client)
    path = f"{ROOT}/{customer['id']}"
    assert customer["token"] not in client.get(ROOT).text
    assert client.get(path).json()["name"] == "Client A"
    _, outsider = account(db, "outsider")
    _, member = account(db, "guest", "member")
    assert (
        client.post(
            ROOT, headers=member, json={"name": "other", "monthly_cap": 1}
        ).status_code
        == 403
    )
    assert client.get(path, headers=outsider).status_code == 404
    assert client.get(path + "/usage", headers=outsider).status_code == 404
    assert (
        client.patch(path, headers=outsider, json={"monthly_cap": 2}).status_code == 404
    )
    client.headers.update(auth(customer["token"]))
    assert client.get("/v1/me").json()["workspace_id"] == customer["id"]
    assert client.patch(path, json={"monthly_cap": 2}).status_code == 403
    assert client.get("/tables").json() == []
    assert (
        client.post(ROOT, json={"name": "nested", "monthly_cap": 2}).status_code == 403
    )


def test_monthly_cap_across_tables_pause_resume_and_csv(
    client, db, partner, monkeypatch
):
    customer = create(client)
    path = f"{ROOT}/{customer['id']}"
    calls = []

    def company(self, domain):
        calls.append(domain)
        return Result({"match": True, "employee_count": 400}, Decimal("0.1"))

    monkeypatch.setattr(Providers, "company", company)
    client.headers.update(auth(customer["token"]))
    tables = []
    for _ in range(2):
        t = imported(client)
        tables.append(t)
        assert add(client, t, source="pdl").is_success
    assert run(client, db, tables[0])["done"] == 1
    # Identical questions on another table are free even at the monthly cap.
    reused = run(client, db, tables[1])
    assert reused["memory_hits"] == 1 and Decimal(reused["spent"]) == 0
    assert (
        client.post(
            f"/tables/{tables[1]}/import",
            json={
                "csv_text": "Site,Count\nother.example,300",
                "mapping": {"Site": "domain", "Count": "count"},
                "row_key_field": "domain",
            },
        ).json()["inserted"]
        == 1
    )
    paused = run(client, db, tables[1])
    assert paused["status"] == "paused" and paused["reason"] == "monthly cap"
    assert len(calls) == 1
    report = client.get(path + "/usage", headers=partner).json()
    assert Decimal(report["spent"]) == Decimal("0.1")
    assert (
        report["items"][0]["provider"] == "pdl"
        and report["items"][0]["column"] == "employees"
    )
    csv = client.get(path + "/usage?format=csv", headers=partner)
    assert "text/csv" in csv.headers["content-type"] and "employees,pdl" in csv.text
    assert (
        Decimal(
            client.get(path + "/usage?month=2024-01", headers=partner).json()["spent"]
        )
        == 0
    )
    assert client.patch(path, headers=partner, json={"monthly_cap": "0.20"}).is_success
    assert client.post(f"/runs/{paused['id']}/resume").is_success
    from worker.engine import work_one

    assert work_one(db)
    assert len(calls) == 2
    assert Decimal(
        client.get(path + "/usage", headers=partner).json()["spent"]
    ) == Decimal("0.2")


def test_reservations_compete_before_settlement(db, client, partner):
    from shared.usage import MonthlyLimit, reserve, settle
    from shared.workspaces import workspace_scope

    wid = create(client)["id"]
    with workspace_scope(db, wid):
        first = reserve(db, "employees", "pdl", Decimal("0.08"))
        db.flush()
        with pytest.raises(MonthlyLimit):
            reserve(db, "industry", "pdl", Decimal("0.08"))
        settle(first, Decimal("0.02"))
        db.flush()
        assert reserve(db, "industry", "pdl", Decimal("0.08")) is not None


def test_refresh_honors_zero_cap(client, db, partner, monkeypatch):
    customer = create(client, cap=0)
    client.headers.update(auth(customer["token"]))
    t, col, *_ = setup(client)
    assert client.put(
        f"/tables/{t}/columns/{col['id']}",
        json={
            "name": "employees",
            "source": "pdl",
            "input_field": "domain",
            "prompt": "Employee count",
        },
    ).is_success
    monkeypatch.setattr(
        Providers, "company", lambda *_: pytest.fail("dispatched over cap")
    )
    draft = preview(client, t)
    result = client.post(f"/scenarios/{draft['id']}/refresh", json={"budget": 1})
    assert result.status_code == 409 and "monthly cap" in result.text


def test_shared_recipe_copies_only_approved_settings(client, db, partner):
    clients = [create(client, name) for name in ("A", "B", "C")]
    recipe = client.post(
        "/v1/shared-recipes",
        json={
            "name": "qualified",
            "formula": "employees >= threshold",
            "params": {"threshold": 200},
        },
    )
    assert recipe.status_code == 201, recipe.text
    rid = recipe.json()["id"]
    for customer, threshold in zip(clients[:2], (500, 300), strict=True):
        res = client.put(
            f"/v1/shared-recipes/{rid}/clients/{customer['id']}",
            json={"params": {"threshold": threshold}},
        )
        assert res.is_success, res.text
    for i, customer in enumerate(clients):
        client.headers.update(auth(customer["token"]))
        t, *_ = setup(client)
        r = client.post(f"/v1/tables/{t}/shared-recipes/{rid}")
        if i == 2:
            assert r.status_code == 404
        else:
            assert r.is_success, r.text
            run(client, db, t)
            value = client.get(f"/tables/{t}").json()["rows"][0]["values"][
                str(r.json()["id"])
            ]
            assert value is (i == 1)


def test_concurrent_dispatches_share_one_limit(db):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from sqlalchemy import delete
    from sqlalchemy.orm import Session

    from shared.db import engine
    from shared.models import UsageCharge, Workspace
    from shared.usage import MonthlyLimit, reserve

    with Session(engine) as session, session.begin():
        row = Workspace(
            name="reservation race", parent_id=1, monthly_cap=Decimal("0.10")
        )
        session.add(row)
        session.flush()
        wid = row.id
    gate = Barrier(2, timeout=10)

    def dispatch(name):
        with Session(engine, info={"workspace_id": wid}) as ledger, ledger.begin():
            gate.wait()
            try:
                reserve(ledger, name, "pdl", Decimal("0.08"))
            except MonthlyLimit:
                return False
            return True

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(dispatch, ["A", "B"])) == [False, True]
    finally:
        with Session(engine) as session, session.begin():
            session.execute(delete(UsageCharge).where(UsageCharge.workspace_id == wid))
            session.execute(delete(Workspace).where(Workspace.id == wid))


def test_ambiguous_charge_released_only_after_resolution(
    client, db, partner, monkeypatch
):
    from shared.provider_runtime import LostResponse

    customer = create(client)
    path = f"{ROOT}/{customer['id']}/usage"
    client.headers.update(auth(customer["token"]))
    t = imported(client)
    assert add(client, t, source="pdl").is_success

    def lost(*args):
        raise LostResponse("no response")

    monkeypatch.setattr(Providers, "company", lost)
    paused = run(client, db, t)
    assert Decimal(client.get(path, headers=partner).json()["reserved"]) == Decimal(
        "0.1"
    )
    result = client.post(
        f"/runs/{paused['id']}/resolve",
        json={**paused["unconfirmed"][0], "outcome": "not charged"},
    )
    assert result.is_success, result.text
    report = client.get(path, headers=partner).json()
    assert Decimal(report["spent"]) == Decimal(report["reserved"]) == 0


def test_provider_keys_are_per_client(client, partner, monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("OPENCLAY_ENCRYPTION_KEY", Fernet.generate_key().decode())
    a, b = create(client), create(client, "B")
    assert client.post(
        "/keys",
        headers=auth(a["token"]),
        json={"provider": "pdl", "key": "only-client-A"},
    ).is_success
    assert client.get("/keys", headers=auth(b["token"])).json() == []
    assert client.get("/keys").json() == []
