from decimal import Decimal

import pytest
from sqlalchemy import func, select
from test_research import add, imported, run

from shared.memory import domain_for, question_hash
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


def test_company_homepages_only(client, db):
    spec = {"type": "research", "source": "web", "inputs": ["site"]}
    for value in ["acme.com", "https://www.acme.com/"]:
        assert domain_for(spec, {"site": value}) == "acme.com"
    for value in ["acme.com/a", "acme.com?q=1", "https://acme.com/#abc"]:
        assert domain_for(spec, {"site": value}) is None

    db.get(Workspace, 1).test_mode = True
    db.commit()
    for company in ["acme", "globex"]:
        t, cell = sheet(client, db, source="web", model="demo")
        row = db.scalar(select(Row).filter_by(table_id=t))
        row.inputs = {"domain": f"https://www.linkedin.com/company/{company}"}
        db.commit()
        assert run(client, db, t)["done"] == 1
        assert client.put(cell + "/correction", json={"value": 77}).is_success
    assert not db.scalar(select(func.count()).select_from(CompanyFact))


def test_correction_after_forget(client, db, calls, monkeypatch):
    from test_workspaces import account

    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    _, alice = account(db, "alice")
    client.headers.update(alice)
    t, cell = sheet(client, db)
    run(client, db, t)
    path = "/v1/companies/example.org"
    for value in [777, 888]:
        assert client.delete(path + "/memory").status_code == 204
        assert client.put(cell + "/correction", json={"value": value}).is_success
        fact = client.get(path).json()["facts"][0]
        assert fact["corrected"] and fact["value"] == value
    assert client.delete(path + "/memory").status_code == 204
    row = db.scalar(select(Row).filter_by(table_id=t))
    row.inputs = {"domain": "elsewhere.example"}
    db.commit()
    assert client.put(cell + "/correction", json={"value": 999}).is_success
    assert not db.scalar(select(func.count()).select_from(CompanyFact))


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


def execute(client, db, t, **options):
    from worker.engine import work_one

    response = client.post(
        f"/v1/tables/{t}/runs", json={"budget": "1", "cell_budget": "1", **options}
    )
    assert response.is_success, response.text
    while work_one(db):
        db.commit()
    return client.get(f"/v1/runs/{response.json()['id']}").json()


@pytest.mark.parametrize(
    ("first", "second", "days"),
    [("Acme Inc", "Globex Inc", 30), ("acme.example", "globex.example", 0)],
)
def test_reverting_web_input_reuses_local_answer(
    client, db, monkeypatch, first, second, days
):
    from test_combined_search import GOOD, patch

    url = "https://news.example/staff"
    patch(monkeypatch, [GOOD] * 3, serper=[url])
    searches = []

    def search(self, query):
        searches.append(query)
        return Result({"results": [{"url": url}]}, Decimal("0.001"))

    monkeypatch.setattr(Providers, "search", search)
    t, _ = sheet(client, db, source="web", model="demo")
    row = db.scalar(select(Row).filter_by(table_id=t))
    for index, name in enumerate((first, second, first)):
        row.inputs = {"domain": name}
        db.commit()
        if index == 2:
            estimate = client.post(
                f"/v1/tables/{t}/runs/estimate", json={"max_age_days": days}
            ).json()
            assert (
                estimate["memory_hits"] == 0
                and Decimal(estimate["estimated_cost"]) == 0
            )
        result = execute(client, db, t, max_age_days=days)
        assert result["status"] == "completed"
    assert len(searches) == 2
    assert result["skipped"] == 1 and result["memory_hits"] == 0


def test_reverted_input_respects_correction(client, db, calls):
    a, path = sheet(client, db)
    b, other = sheet(client, db)
    execute(client, db, a)
    execute(client, db, b)
    row = db.scalar(select(Row).filter_by(table_id=b))
    row.inputs = {"domain": "other.example"}
    db.commit()
    execute(client, db, b)
    assert client.put(path + "/correction", json={"value": 777}).is_success
    row.inputs = {"domain": "example.org"}
    db.commit()
    assert execute(client, db, b)["memory_hits"] == 1
    assert client.get(other).json()[0]["value"] == 777
    assert client.delete(path + "/correction").is_success
    execute(client, db, b)
    assert client.get(other).json()[0]["value"] == 101
    assert len(calls) == 2


def test_reuse_quotes_estimates_and_deletion(client, db, calls):
    first, _ = sheet(client, db)
    execute(client, db, first)
    old = db.scalar(select(Evidence))
    assert client.delete(
        f"/v1/tables/{first}", params={"confirm": "Imported table"}
    ).is_success
    t, cell = sheet(client, db, name="staff")
    est = client.post(f"/v1/tables/{t}/runs/estimate", json={}).json()
    assert est["memory_hits"] == 1 and Decimal(est["estimated_cost"]) == 0
    result = execute(client, db, t, budget="0", cell_budget="0")
    assert result["memory_hits"] == 1 and Decimal(result["spent"]) == 0
    evidence = db.scalar(select(Evidence).filter_by(table_id=t))
    assert evidence.from_memory and evidence.cost == 0 and evidence.quote == old.quote
    assert (
        evidence.fetched_at == old.fetched_at and evidence.source_url == old.source_url
    )
    assert client.get(cell).json()[0]["change"]["memory"]["kind"] == "researched"
    assert len(calls) == 1


def test_corrected_wins_and_withdrawal_invalidates_reuse(client, db, calls):
    a, path = sheet(client, db)
    b, second = sheet(client, db)
    execute(client, db, a)
    execute(client, db, b)
    assert client.put(path + "/correction", json={"value": 333}).is_success
    assert execute(client, db, b)["memory_hits"] == 1
    assert client.get(second).json()[0]["value"] == 333
    other, _ = sheet(client, db)
    assert execute(client, db, other, max_age_days=0)["memory_hits"] == 0
    c, third = sheet(client, db)
    assert execute(client, db, c)["memory_hits"] == 1
    assert client.get(third).json()[0]["value"] == 333
    assert client.delete(path + "/correction").is_success
    execute(client, db, b)
    assert client.get(second).json()[0]["value"] == 102
    assert len(calls) == 2


def test_age_refresh_mode_and_workspace(client, db, calls, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from test_workspaces import account

    from shared import memory

    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    wid, owner = account(db, "first")
    _, other = account(db, "second")
    client.headers.update(owner)
    a, _ = sheet(client, db)
    execute(client, db, a)

    class Future(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(days=31)

    with monkeypatch.context() as patch:
        patch.setattr(memory, "datetime", Future)
        b, _ = sheet(client, db)
        assert execute(client, db, b)["memory_hits"] == 0
    c, _ = sheet(client, db)
    assert (
        execute(client, db, c, refresh_before=datetime.now(UTC).isoformat())[
            "memory_hits"
        ]
        == 0
    )
    assert len(calls) == 3
    db.get(Workspace, wid).test_mode = True
    db.commit()
    d, _ = sheet(client, db)
    assert execute(client, db, d)["memory_hits"] == 0
    client.headers.update(other)
    e, _ = sheet(client, db)
    assert execute(client, db, e)["memory_hits"] == 0 and len(calls) == 4


def test_preview_uses_memory_without_changing_grid(client, db, calls):
    from test_scenarios import preview

    a, _ = sheet(client, db)
    execute(client, db, a)
    t, cell = sheet(client, db)
    assert client.post(
        f"/v1/tables/{t}/reasoning", json={"name": "fit", "formula": "employees>=1"}
    ).is_success
    p = preview(client, t, 100)
    assert p["summary"]["memory_hits"] == 1 and p["summary"]["after"] == 1
    assert p["summary"]["refresh_estimate"] == "0"
    assert not any(h["current"] for h in client.get(cell).json())
    assert client.post(f"/v1/scenarios/{p['id']}/apply", json={}).is_success
    assert execute(client, db, t)["skipped"] == 2 and len(calls) == 1


def test_changed_prompt_params_and_provider_do_not_reuse(client, db, calls):
    for opts in [
        {},
        {"prompt": "Employee count for engineering"},
        {"params": {"country": "UK"}},
    ]:
        t, _ = sheet(client, db, **opts)
        assert execute(client, db, t)["memory_hits"] == 0
    assert len(calls) == 3
    t, _ = sheet(client, db, prompt=" How   many employees? ")
    assert execute(client, db, t)["memory_hits"] == 1


def test_refresh_bypasses_and_replaces_memory(client, db, calls):
    from datetime import datetime, timedelta

    from worker.engine import work_one
    from worker.schedule import tick

    t, _ = sheet(client, db)
    execute(client, db, t)
    saved = client.put(
        f"/v1/tables/{t}/schedule",
        json={"frequency": "daily", "budget": "1", "cell_budget": "1"},
    )
    assert tick(
        db, datetime.fromisoformat(saved.json()["next_run"]) + timedelta(seconds=2)
    )
    assert work_one(db)
    db.commit()
    new, cell = sheet(client, db)
    assert execute(client, db, new)["memory_hits"] == 1
    assert client.get(cell).json()[0]["value"] == 102 and len(calls) == 2


def test_preview_rejects_external_correction_before_apply(client, db, calls):
    from test_scenarios import preview

    a, cell = sheet(client, db)
    execute(client, db, a)
    t, _ = sheet(client, db)
    assert client.post(
        f"/v1/tables/{t}/reasoning", json={"name": "fit", "formula": "employees>=1"}
    ).is_success
    p = preview(client, t, 100)
    assert client.put(cell + "/correction", json={"value": 50}).is_success
    assert client.post(f"/v1/scenarios/{p['id']}/apply", json={}).status_code == 409
    assert preview(client, t, 100)["summary"]["after"] == 0


@pytest.mark.usefixtures("calls")
def test_correcting_a_result_never_rewrites_the_fact_behind_it(client, db):
    table, _ = sheet(client, db)
    made = client.post(
        f"/v1/tables/{table}/calculated",
        json={"name": "score", "formula": "{{employees}} * 2", "value_type": "number"},
    )
    assert made.status_code == 201, made.text
    run(client, db, table)
    row = client.get(f"/v1/tables/{table}").json()["rows"][0]["id"]
    path = f"/v1/tables/{table}/cells/{row}/{made.json()['id']}/correction"
    assert client.put(path, json={"value": 7}).is_success
    assert not db.scalar(select(CompanyFact.id).filter_by(kind="corrected"))
    # Another table still gets the researched number, not the corrected score.
    other, _ = sheet(client, db)
    assert run(client, db, other)["memory_hits"] == 1
    values = client.get(f"/v1/tables/{other}").json()["rows"][0]["values"]
    assert 7 not in values.values()
