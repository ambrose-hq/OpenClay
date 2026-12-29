"""A tiny fictional snapshot from the same serializers as the launch file."""

import json

import pytest
from sqlalchemy import select
from test_memory import calls as calls  # noqa: PLC0414
from test_research import add, run
from test_scenarios import preview
from test_workspaces import account
from test_workspaces import hosted as hosted  # noqa: PLC0414

from api import sample
from api.versions import definition, parts
from shared.models import (
    CompanyFact,
    Evidence,
    Job,
    Membership,
    ProviderKey,
    RecipeVersion,
    Run,
    Table,
    UsageCharge,
    Workspace,
)
from shared.providers import Providers

PATH = "/v1/tables/sample"


@pytest.fixture
def snapshot(client, db, calls, hosted, tmp_path, monkeypatch):
    wid, author = account(db, "fixture")
    client.headers.update(author)
    t = client.post(
        "/tables/import",
        json={
            "name": "Fictional companies",
            "csv_text": "Site\npear.example.org\napple.example.org\n",
            "mapping": {"Site": "domain"},
            "row_key_field": "domain",
        },
    ).json()["table_id"]
    assert add(client, t, source="pdl").is_success
    assert client.post(
        f"/tables/{t}/reasoning", json={"name": "fit", "formula": "employees >= 102"}
    ).is_success
    assert run(client, db, t)["done"] == 4
    data = {
        "name": "Fictional companies",
        "researched_on": "2026-12-20",
        "recipes": [
            {"content_hash": v.content_hash, "spec": v.spec}
            for v in db.scalars(select(RecipeVersion).filter_by(workspace_id=wid))
        ],
        "definition": definition(db, db.get(Table, t)),
        "batches": list(parts(db, t)),
    }
    for proof in data["batches"][0]["proof"]:
        proof["source_url"] = "https://example.org/about"
        proof["quote"] = f"Our team has {proof['value']} people."
    db.commit()
    file = tmp_path / "researched-companies.json"
    file.write_text(json.dumps(data))
    monkeypatch.setattr(sample, "FILE", file)
    monkeypatch.setattr(
        Providers, "company", lambda *_: pytest.fail("unexpected research")
    )
    return file


def install(client):
    result = client.post(PATH)
    assert result.status_code == 200, result.text
    return result.json()["table_id"]


@pytest.mark.parametrize("mode", [True, False])
def test_current_proof_sort_filter_simulate_and_no_charges(client, db, snapshot, mode):
    wid, owner = account(db, "viewer")
    client.headers.update(owner)
    db.get(Workspace, wid).test_mode = mode
    db.commit()
    t = install(client)
    path = f"/v1/tables/{t}"
    assert install(client) == t
    for flag in (mode, not mode):
        db.get(Workspace, wid).test_mode = flag
        db.commit()
        grid = client.get(path).json()
        assert grid["sample_researched_on"] == "2026-12-20"
        assert grid["run"] is None and len(grid["rows"]) == 2
        assert all(not r["outdated"] for r in grid["rows"])
        fact, rule = [col["id"] for col in grid["columns"]]
        query = {"sort": [{"column_id": fact, "direction": "desc"}]}
        rows = client.get(path, params={"query": json.dumps(query)}).json()["rows"]
        assert [r["values"][str(fact)] for r in rows] == [102, 101]
        query["filters"] = [{"column_id": rule, "op": "eq", "value": True}]
        assert (
            client.get(path, params={"query": json.dumps(query)}).json()["rows"]
            == rows[:1]
        )
        cell = f"{path}/cells/{rows[0]['id']}/{fact}"
        for column in (fact, rule):
            history = client.get(f"{path}/cells/{rows[0]['id']}/{column}").json()
            [answer] = [item for item in history if item["current"]]
            assert float(answer["cost"]) == 0
            proof = answer["evidence"][0]
            assert proof["quote"] == "Our team has 102 people."
            assert proof["url"] == "https://example.org/about"
        summary = preview(client, t, 101)["summary"]
        assert summary["before"] == 1 and summary["after"] == 2
        assert summary["reused_pct"] == 100 and not summary["refresh"]
        assert float(summary["replay_cost"]) == float(summary["refresh_cost"]) == 0

    assert (
        client.post(path + "/runs", json={"budget": 10, "cell_budget": 1}).status_code
        == 422
    )
    assert client.put(cell + "/correction", json={"value": 105}).is_success
    for model in (CompanyFact, UsageCharge, Job, ProviderKey):
        assert db.scalar(select(model).filter_by(workspace_id=wid)) is None
    archive = db.scalars(select(Run).filter_by(table_id=t)).one()
    assert (
        archive.scope["archive"]
        and archive.status == "completed"
        and archive.budget == 0
    )
    for proof in db.scalars(select(Evidence).filter_by(table_id=t)):
        assert proof.company_fact_id is None and proof.cost == 0


def test_workspace_identity_and_delete(client, db, snapshot):
    wid, a = account(db, "a", role="member")
    _, b = account(db, "b")
    client.headers.update(a)
    first = install(client)
    client.headers.update(b)
    assert client.get(f"/v1/tables/{first}").status_code == 404
    second = install(client)
    assert second != first and install(client) == second
    client.headers.update(a)
    assert install(client) == first
    db.scalar(select(Membership).filter_by(workspace_id=wid)).role = "owner"
    db.flush()
    assert (
        client.delete(
            f"/v1/tables/{first}", params={"confirm": "Fictional companies"}
        ).status_code
        == 204
    )
    assert install(client) not in (first, second)
    assert client.get(f"/v1/tables/{second}").status_code == 404
    snapshot.unlink()
    client.headers.update(b)
    assert install(client) == second


def test_unavailable_or_corrupt_sample_is_atomic(client, db, snapshot):
    wid, viewer = account(db, "empty")
    client.headers.update(viewer)
    data = json.loads(snapshot.read_text())
    data["recipes"][-1]["content_hash"] = "bad"
    snapshot.write_text(json.dumps(data))
    assert client.post(PATH).status_code == 503
    snapshot.unlink()
    assert client.post(PATH).status_code == 503
    assert not client.get("/v1/tables").json()
    assert db.scalar(select(RecipeVersion).filter_by(workspace_id=wid)) is None


def test_published_sample_opens_with_accepted_proof(client, db, hosted):
    """The file we ship. A change to recipes or input hashes must not age it."""
    _, viewer = account(db, "reader")
    client.headers.update(viewer)
    t = install(client)
    grid = client.get(f"/v1/tables/{t}").json()
    shown = [c for c in grid["columns"] if not c["hidden"]]
    assert len(grid["rows"]) >= 10
    for row in grid["rows"]:
        assert not row["outdated"] and not row.get("weak")
        assert all(row["values"][str(c["id"])] is not None for c in shown)
    proof = db.scalars(select(Evidence).filter_by(table_id=t)).all()
    assert all(p.quote and p.source_url.startswith("https://") for p in proof)
    verdicts = {row["values"][str(shown[-1]["id"])] for row in grid["rows"]}
    assert verdicts == {True, False}
    rule = {"name": "good_fit", "formula": "employees >= 500"}
    result = client.post(
        f"/v1/tables/{t}/simulate", json={"name": "Smaller", "criterion": rule}
    )
    summary = result.json()["summary"]
    assert summary["after"] > summary["before"] > 0
    assert summary["reused_pct"] == 100 and float(summary["refresh_cost"]) == 0
