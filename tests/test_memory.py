from decimal import Decimal

import pytest
from sqlalchemy import func, select
from test_research import add, imported, run

from shared.memory import question_hash
from shared.models import CompanyFact, Evidence, Row, Workspace
from shared.provider_runtime import Result
from shared.providers import Providers


@pytest.fixture
def calls(monkeypatch):
    monkeypatch.setenv("OPENCLAY_PRICES", '{"pdl":0.1}')
    seen = []

    def company(self, domain):
        seen.append(domain)
        return Result(
            {"match": True, "employee_count": 100 + len(seen)}, Decimal("0.1")
        )

    monkeypatch.setattr(Providers, "company", company)
    return seen


def sheet(client, db, **opts):
    t = imported(client)
    col = add(client, t, **{"source": "pdl", **opts}).json()
    rid = db.scalar(select(Row.id).filter_by(table_id=t))
    return t, f"/v1/tables/{t}/cells/{rid}/{col['id']}"


def test_write_and_withdraw(client, db, calls):
    t, cell = sheet(client, db)
    assert run(client, db, t)["done"] == 1
    fact = db.scalar(select(CompanyFact))
    assert (
        fact.domain == "example.org"
        and fact.kind == "researched"
        and not fact.test_mode
    )
    assert fact.cost == Decimal("0.1") and fact.fetched_at == db.scalar(
        select(Evidence.fetched_at)
    )
    for value in [500, 700]:
        assert client.put(cell + "/correction", json={"value": value}).is_success
        override = db.scalars(select(CompanyFact).filter_by(kind="corrected")).one()
        assert override.value == value and override.question_hash == fact.question_hash
    assert client.delete(cell + "/correction").is_success
    assert db.scalars(select(CompanyFact)).one().id == fact.id
    assert client.delete(
        f"/v1/tables/{t}", params={"confirm": "Imported table"}
    ).is_success
    assert db.scalar(select(CompanyFact.id)) == fact.id


def test_key_semantics():
    spec = {
        "source": "web",
        "value_type": "number",
        "prompt": "  Staff   count ",
        "provider": "openai",
        "model": "demo",
        "fact_key": "n",
    }
    key = question_hash(spec, {})
    assert key == question_hash(
        {**spec, "fact_key": "other", "prompt": "Staff count"}, {}
    )
    assert key != question_hash(spec, {"country": "UK"})
    for field, value in [
        ("prompt", "Size?"),
        ("model", "new"),
        ("provider", "anthropic"),
        ("checker", True),
        ("waterfall", ["pdl", "web"]),
        ("value_type", "string"),
    ]:
        assert key != question_hash({**spec, field: value}, {})


def test_excluded_sources(client, db):
    from test_contacts import add as contacts

    db.get(Workspace, 1).test_mode = True
    db.commit()
    t = imported(client)
    assert contacts(client, t).is_success
    assert add(client, t, source="input", input_field="count").is_success
    assert run(client, db, t)["done"] == 2
    assert not db.scalar(select(func.count()).select_from(CompanyFact))


def test_directory_owner_forget_and_isolation(client, db, calls, monkeypatch):
    from test_workspaces import account

    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    wid, alice = account(db, "alice")
    _, bob = account(db, "bob")
    client.headers.update(alice)
    t, cell = sheet(client, db)
    run(client, db, t)
    path = "/v1/companies/WWW.EXAMPLE.ORG"
    assert client.get(path, headers=bob).status_code == 404
    assert client.delete(path + "/memory", headers=bob).status_code == 404
    entry = client.get(path).json()["facts"][0]
    assert (
        entry["value"] == 101
        and entry["age_days"] == 0
        and entry["quote"]
        and not entry["corrected"]
    )
    assert client.put(cell + "/correction", json={"value": 999}).is_success
    assert client.put(
        "/v1/account-notes/example.org", json={"text": "Follow up"}
    ).is_success
    current = client.get(path).json()
    assert current["note"] == "Follow up" and len(current["facts"]) == 1
    assert current["facts"][0]["value"] == 999 and current["facts"][0]["corrected"]
    db.get(Workspace, wid).test_mode = True
    db.commit()
    assert client.get(path).json()["facts"] == []
    db.get(Workspace, wid).test_mode = False
    db.commit()
    key = client.post("/v1/access-keys", json={"name": "read"}).json()["token"]
    assert (
        client.delete(
            path + "/memory", headers={"Authorization": "Bearer " + key}
        ).status_code
        == 403
    )
    assert client.delete(path + "/memory").status_code == 204
    assert client.get(path).json()["facts"] == []
    assert client.get(cell).json()[0]["value"] == 999
