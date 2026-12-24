import pytest
from sqlalchemy import func, select
from test_research import run
from test_workspaces import account

from api.builder import definitions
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


def plan(goal):
    columns = {c.definition.name: c.definition for c in definitions(goal).columns}
    fit = columns.get("fit")
    return columns, fit and fit.formula, fit and fit.params


@pytest.mark.parametrize(
    "goal,formula,params",
    [
        ("Sell to hospitals and are hiring salespeople", "hiring and matches", {}),
        ("Companies that are not hiring", "not hiring", {}),
        ("Companies that aren\u2019t currently hiring", "not hiring", {}),
        ("Companies with a hiring freeze in Texas", "not hiring and matches", {}),
        ("Not software but hiring", "hiring and matches", {}),
        ("Companies hiring engineers", "hiring", {}),
        ("Companies with 1,000+ employees", "employees >= minimum", {"minimum": 1000}),
        ("No more than 50 employees", "employees <= maximum", {"maximum": 50}),
        ("Not under 50 staff", "employees >= minimum", {"minimum": 50}),
        ("Companies with 50 employees", "matches", {}),
        ("Over 50 employees or hiring", "matches", {}),
        ("Banks with over 50 employees", "employees > minimum and matches", {"minimum": 50}),
        # Two limits in one goal.
        ("over 50 and under 200 employees", "minimum < employees < maximum", {"minimum": 50, "maximum": 200}),
        ("under 200 staff but at least 50", "minimum <= employees < maximum", {"minimum": 50, "maximum": 200}),
        ("over 50 employees and under 200 offices", "employees > minimum and matches", {"minimum": 50}),
        ("over 50 and at least 100 employees", "matches", {}),
        ("under 50 or over 200 employees", "matches", {}),
        # Ways to say a company is not hiring.
        ("Companies with no plans of hiring", "not hiring", {}),
        ("Companies that halted hiring", "not hiring", {}),
        ("Companies that aren't really hiring", "not hiring", {}),
        ("Companies whose hiring has been frozen", "not hiring", {}),
        # Too unclear for a rule, so the whole goal is judged.
        ("Companies with no hiring freeze", "matches", {}),
        ("Companies that haven't paused hiring", "matches", {}),
        ("Companies barely hiring", "matches", {}),
        ("Companies not in software hiring engineers", "matches", {}),
        # What follows the job is another condition.
        ("Companies hiring engineers using HubSpot", "hiring and matches", {}),
        ("Companies hiring engineers to replace Zendesk", "hiring and matches", {}),
        ("Companies hiring senior backend engineers", "hiring", {}),
    ],
)
def test_no_part_of_a_goal_is_dropped_or_reversed(goal, formula, params):
    columns, rule, values = plan(goal)
    assert (rule, values) == (formula, params)
    if "matches" in columns:
        assert goal in columns["matches"].prompt and columns["matches"].checker


def test_plain_lists_add_no_extra_question():
    assert "matches" not in plan("Find companies and their industry and location")[0]
    assert set(plan("Find companies with 10 to 50 employees")[0]) == {"employees", "fit"}


def test_a_judged_goal_ignores_only_what_the_rules_already_check():
    prompt = plan("Banks with over 50 employees")[0]["matches"].prompt
    assert "its employee count" in prompt and "its hiring" not in prompt
    prompt = plan("Companies barely hiring")[0]["matches"].prompt
    assert "its hiring" not in prompt


def test_company_facts_fall_back_to_the_web():
    columns, _, _ = plan("Find companies and their industry, location, headcount and funding")
    assert set(columns) == {"employees", "funding", "industry", "location"}
    assert all(c.waterfall[-1] == "web" for c in columns.values())
