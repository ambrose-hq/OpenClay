from sqlalchemy import func, select
from test_research import run
from test_workspaces import account

from shared.models import Column, Run, Table, Workspace

PATH = "/v1/builder"
GOAL = "Find software companies with at least 250 employees hiring engineers and the head of sales"


def test_preview_build_and_run(client, db, monkeypatch):
    monkeypatch.delenv("OPENCLAY_PRICES", raising=False)
    db.get(Workspace, 1).test_mode = True
    db.commit()
    result = client.post(PATH + "/preview", json={"goal": GOAL})
    assert result.is_success, result.text
    proposal = result.json()
    assert not db.scalar(select(Table.id))
    assert not db.scalar(select(Run.id))
    columns = {c["name"]: c for c in proposal["columns"]}
    assert columns["fit"]["params"]["minimum"] == 250
    assert columns["contacts"]["role"].lower() == "head of sales"
    assert columns["hiring"]["checker"]
    assert columns["contacts"]["providers"] == ["hunter", "apollo"]
    assert columns["employees"]["source"] == "apollo"
    body = {
        "goal": GOAL,
        "preview_id": proposal["preview_id"],
        "name": "Targets",
        "domains": ["example.org", "www.example.org"],
    }
    assert client.post(PATH, json={**body, "goal": "different"}).status_code == 409
    assert not db.scalar(select(Table.id))
    created = client.post(PATH, json=body)
    assert created.status_code == 201, created.text
    t = created.json()["table_id"]
    assert db.scalar(select(func.count()).select_from(Column)) == len(columns)
    assert not db.scalar(select(Run.id))
    report = run(client, db, t)
    assert report["done"] == len(columns) and float(report["spent"]) == 0


def test_goal_fallback_and_workspace_binding(client, db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    _, alice = account(db, "alice")
    _, bob = account(db, "bob")
    client.headers.update(alice)
    assert client.post(PATH + "/preview", json={"goal": "  "}).status_code == 422
    for goal in [
        "Find companies with 10 to 50 employees",
        "Does this business offer custom solar panels?",
    ]:
        response = client.post(PATH + "/preview", json={"goal": goal})
        assert response.is_success, response.text
        proposal = response.json()
        if "solar" in goal:
            assert "solar panels" in proposal["columns"][0]["prompt"]
        else:
            assert proposal["columns"][-1]["params"] == {"minimum": 10, "maximum": 50}
        assert (
            client.post(
                PATH,
                headers=bob,
                json={"goal": goal, "preview_id": proposal["preview_id"]},
            ).status_code
            == 409
        )
    assert not db.scalar(select(Table.id))
