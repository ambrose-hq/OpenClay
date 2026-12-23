from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from shared.models import CellRun, CellRunEvidence, Evidence
from shared.provider_runtime import Result
from shared.providers import Providers
from worker.engine import work_one


def imported(client):
    return client.post(
        "/tables/import",
        json={
            "csv_text": "Site,Count\\nexample.org,430\\n".replace("\\n", "\n"),
            "mapping": {"Site": "domain", "Count": "count"},
            "row_key_field": "domain",
        },
    ).json()["table_id"]


def add(client, table, **kw):
    return client.post(
        f"/tables/{table}/research",
        json={
            "name": "employees",
            "input_field": "domain",
            "prompt": "How many employees?",
            **kw,
        },
    )


def run(client, db, table):
    res = client.post(f"/tables/{table}/runs", json={"budget": "2", "cell_budget": "1"})
    assert res.status_code == 201, res.text
    while work_one(db):
        pass
    return client.get("/runs/" + str(res.json()["id"])).json()


def test_input_and_reference(client, db):
    table = imported(client)
    assert add(client, table, source="input", input_field="count").status_code == 201
    assert run(client, db, table)["done"] == 1
    fact = db.scalar(select(Evidence).filter_by(table_id=table))
    cell = db.scalar(select(CellRun).filter_by(table_id=table))
    assert (
        fact.value == 430 and fact.quote == "430" and fact.source_url == "input:count"
    )
    assert db.get(CellRunEvidence, (cell.id, fact.id))
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(CellRunEvidence(cell_run_id=cell.id, evidence_id=-1))
        db.flush()


@pytest.mark.parametrize("quote", ["430 staff", "430  staff", "It's 430 staff", "431 staff", None])
def test_web_research(client, db, monkeypatch, quote):
    monkeypatch.setenv(
        "OPENCLAY_PRICES",
        '{"serper":0.01,"openai/demo/input":1,"openai/demo/output":1}',
    )
    url = "https://example.org/about"
    monkeypatch.setattr(
        Providers,
        "search",
        lambda *_: Result({"results": [{"url": url}]}, Decimal("0.01")),
    )
    monkeypatch.setattr(
        Providers, "fetch", lambda *_: Result({"text": "It\u2019s 430\nstaff today."})
    )
    monkeypatch.setattr(
        Providers,
        "chat",
        lambda *_: Result({"json": {"value": 430, "source_url": url, "quote": quote}}),
    )
    table = imported(client)
    assert add(client, table, model="demo").status_code == 201
    result = run(client, db, table)
    fact = db.scalar(select(Evidence).filter_by(table_id=table))
    if quote and quote != "431 staff":
        assert (
            fact.value == 430
            and fact.source_url == url
            and fact.cost == Decimal("0.01")
        )
    else:
        assert result["unsupported"] == 1 and fact is None


def test_failed_pages_are_replaced(client, db, monkeypatch):
    from shared.provider_runtime import ProviderError

    monkeypatch.setenv(
        "OPENCLAY_PRICES",
        '{"serper":0.01,"openai/demo/input":1,"openai/demo/output":1}',
    )
    urls = [f"https://example.org/{i}" for i in range(8)]
    monkeypatch.setattr(
        Providers,
        "search",
        lambda *_: Result({"results": [{"url": u} for u in urls]}, Decimal("0.01")),
    )
    opened, prompts = [], []

    def fetch(self, url):
        opened.append(url)
        if url in urls[:2]:
            raise ProviderError("Blocked")
        return Result({"text": "We have 430 staff today."})

    def chat(self, provider, model, prompt):
        prompts.append(prompt)
        return Result(
            {"json": {"value": 430, "source_url": "https://example.org/", "quote": "430 staff"}}
        )

    monkeypatch.setattr(Providers, "fetch", fetch)
    monkeypatch.setattr(Providers, "chat", chat)
    table = imported(client)
    add(client, table, model="demo")
    assert run(client, db, table)["done"] == 1
    assert opened == ["https://example.org/"] + urls[:5]
    assert db.scalar(select(Evidence.source_url).filter_by(table_id=table)) == urls[2]
    assert all(f'"{key}" is' in prompts[0] for key in ("value", "source_url", "quote"))
