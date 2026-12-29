"""Simulate, where some rows have no answer in a column that the rule reads."""

from decimal import Decimal

import pytest
from test_ai_columns import model, write  # noqa: F401
from test_linked_tables import lookup
from test_memory import calls  # noqa: F401
from test_research import add, imported, run

from shared.models import Row
from shared.provider_runtime import Result
from shared.providers import Providers


@pytest.fixture
def table(client, db):
    """example.org with a count of 430, and small.org with 20."""
    made = imported(client)
    small = {"domain": "small.org", "count": "20"}
    db.add(Row(table_id=made, row_key="small.org", inputs=small))
    db.commit()
    return made


def only_when(client, table, column, condition):
    path = f"/v1/tables/{table}/columns/{column}"
    result = client.patch(path, json={"run_if": condition})
    assert result.is_success, result.text


def rule(client, table, formula, method="post", path="reasoning"):
    body = {"name": "fit", "formula": formula}
    result = getattr(client, method)(f"/tables/{table}/{path}", json=body)
    assert result.is_success, result.text
    return result.json()["id"]


def simulate(client, table, formula):
    body = {"name": "new", "criterion": {"name": "fit", "formula": formula}}
    result = client.post(f"/tables/{table}/simulate", json=body)
    assert result.is_success, result.text
    return result.json()


def step(client, draft, action, **body):
    return client.post(f"/scenarios/{draft['id']}/{action}", json=body)


def told(result):
    """What each row says: how it changes, what to research, what has no answer."""
    return {
        r["key"]: (r["change"], r["missing"], r["unanswered"]) for r in result["rows"]
    }


def answers(client, table, column):
    rows = client.get(f"/v1/tables/{table}").json()["rows"]
    return {r["inputs"]["domain"]: r["values"].get(str(column)) for r in rows}


def test_research_skips_the_rows_that_a_run_skips(client, db, calls, table):  # noqa: F811
    fact = add(client, table, source="pdl").json()["id"]
    only_when(client, table, fact, "{{count}} >= 100")
    fit = rule(client, table, "employees > 5")
    draft = simulate(client, table, "employees > 50")
    assert told(draft) == {
        "example.org": ("refresh", ["employees"], []),
        "small.org": ("out", [], ["employees"]),
    }
    summary = draft["summary"]
    assert (summary["refresh"], summary["unanswered"]) == (1, 1)
    assert Decimal(summary["refresh_estimate"]) == Decimal("0.1")
    done = step(client, draft, "refresh", budget=1).json()
    assert calls == ["example.org"]
    assert Decimal(done["summary"]["refresh_cost"]) == Decimal("0.1")
    assert step(client, draft, "apply").is_success
    assert answers(client, table, fit) == {"example.org": True, "small.org": None}


def test_a_fact_that_settles_the_rule_needs_no_other(client, db, calls, table):  # noqa: F811
    fact = add(client, table, source="pdl").json()["id"]
    only_when(client, table, fact, "{{count}} >= 100")
    add(client, table, name="size", source="input", input_field="count")
    rule(client, table, "size > 5")
    run(client, db, table)
    draft = simulate(client, table, "size < 100 or employees > 5000")
    assert told(draft) == {
        "example.org": ("dropped", [], []),
        "small.org": ("kept", [], ["employees"]),
    }
    assert draft["summary"]["unanswered"] == 0


def test_limits_count_the_rows_without_an_answer(client, db, calls, table):  # noqa: F811
    fact = add(client, table, source="pdl").json()["id"]
    only_when(client, table, fact, "{{count}} > 1000")
    add(client, table, name="size", source="input", input_field="count")
    rule(client, table, "size > 5")
    run(client, db, table)
    body = {"name": "fit", "formula": "size > 100 or employees > 5"}
    draft = client.post(
        f"/tables/{table}/simulate",
        json={"name": "new", "criterion": body, "target_count": 2},
    ).json()
    size, _ = draft["summary"]["tipping_points"]
    # One row has 430 and the other 20, and nothing else is known of either.
    assert (size["minimum"], size["maximum"]) == (20, 429)
    assert size["decrease"] == {"first_change": 19, "gained": 1, "lost": 0}
    assert size["increase"] == {"first_change": 430, "gained": 0, "lost": 1}
    kinds = {o["kind"]: o for o in draft["summary"]["options"]}
    assert kinds["threshold"]["value"] == 19 and "research" not in kinds


def test_a_condition_can_read_a_fact_from_the_same_research(client, db, calls, table):  # noqa: F811
    first = add(client, table, name="a_fact", source="pdl").json()["id"]
    add(client, table, name="staff", source="input", input_field="count")
    only_when(client, table, first, "{{staff}} >= 100")
    rule(client, table, "a_fact > 5 and staff > 5")
    draft = simulate(client, table, "a_fact > 50 and staff > 5")
    assert draft["summary"]["refresh"] == 2 and draft["summary"]["unanswered"] == 0
    done = step(client, draft, "refresh", budget=1).json()
    assert calls == ["example.org"]
    assert told(done) == {
        "example.org": ("new", [], []),
        "small.org": ("out", [], ["a_fact"]),
    }


def test_a_condition_on_a_fact_nobody_looked_up_yet(client, db, calls, table):  # noqa: F811
    fact = add(client, table, source="pdl").json()["id"]
    add(client, table, name="staff", source="input", input_field="count")
    only_when(client, table, fact, "{{staff}} >= 100")
    rule(client, table, "employees > 5")
    draft = simulate(client, table, "employees > 50")
    assert draft["summary"]["refresh"] == 2
    refused = step(client, draft, "refresh", budget=1)
    assert refused.status_code == 409 and "Run staff in the table" in refused.text
    assert calls == []


def test_a_skipped_row_keeps_its_older_answer_as_in_a_run(client, db, calls, table):  # noqa: F811
    fact = add(client, table, source="pdl").json()["id"]
    fit = rule(client, table, "employees > 5")
    run(client, db, table)
    only_when(client, table, fact, "{{count}} >= 100")
    body = {"name": "employees", "input_field": "domain", "source": "pdl"}
    new = {**body, "prompt": "Number of employees worldwide?"}
    assert client.put(f"/tables/{table}/columns/{fact}", json=new).is_success
    draft = simulate(client, table, "employees > 50")
    assert told(draft)["small.org"] == ("kept", [], [])
    assert step(client, draft, "refresh", budget=1).is_success
    assert step(client, draft, "apply").is_success
    before = answers(client, table, fit)
    assert run(client, db, table)["done"] == 0
    assert answers(client, table, fit) == before


@pytest.mark.parametrize("why", ["skipped", "failed"])
def test_an_ai_column_without_an_answer_does_not_block(
    client,
    db,
    model,  # noqa: F811
    table,
    why,
):
    column = write(
        client, table, name="score", instruction="Rate {{count}}", value_type="number"
    ).json()["id"]
    fit = rule(client, table, "score > 5")
    if why == "skipped":
        only_when(client, table, column, "{{count}} >= 100")
        model.reply = 80
    else:
        model.replies = [80, "no number"]
    assert run(client, db, table)["done"] == 2
    draft = simulate(client, table, "score > 50")
    assert told(draft) == {
        "example.org": ("kept", [], []),
        "small.org": ("out", [], ["score"]),
    }
    assert step(client, draft, "apply").is_success
    assert answers(client, table, fit) == {"example.org": True, "small.org": None}
    # Trying it again still works, and the rule follows.
    only_when(client, table, column, None)
    model.reply, model.replies = 90, None
    run(client, db, table)
    assert answers(client, table, fit) == {"example.org": True, "small.org": True}


def test_an_ai_column_that_never_ran_still_has_to(client, db, model, table):  # noqa: F811
    write(client, table, name="score", instruction="Rate {{count}}")
    rule(client, table, "score > 5")
    draft = simulate(client, table, "score > 50")
    assert draft["summary"]["refresh"] == 2
    refused = step(client, draft, "refresh", budget=1)
    assert refused.status_code == 409 and "Run score in the table" in refused.text
    assert model.asked == []


def test_research_that_finds_nothing_is_paid_once(client, db, monkeypatch, table):
    monkeypatch.setenv("OPENCLAY_PRICES", '{"pdl":0.1}')
    asked = []

    def company(self, domain):
        asked.append(domain)
        found = {"match": domain == "example.org", "employee_count": 100}
        return Result(found, Decimal("0.1"))

    monkeypatch.setattr(Providers, "company", company)
    add(client, table, source="pdl")
    rule(client, table, "employees > 5")
    draft = simulate(client, table, "employees > 50")
    for _ in range(2):
        done = step(client, draft, "refresh", budget=1).json()
        assert told(done) == {
            "example.org": ("new", [], []),
            "small.org": ("out", [], ["employees"]),
        }
    assert asked == ["example.org", "small.org"]
    assert done["summary"]["refresh"] == 0
    assert step(client, draft, "apply").is_success


def test_applying_clears_an_answer_without_facts_and_undo_brings_it_back(
    client,
    db,
    model,  # noqa: F811
    table,
):
    add(client, table, name="size", source="input", input_field="count")
    column = write(
        client, table, name="score", instruction="Rate {{count}}", value_type="number"
    ).json()["id"]
    only_when(client, table, column, "{{count}} >= 100")
    fit = rule(client, table, "size > 5")
    model.reply = 80
    run(client, db, table)
    assert answers(client, table, fit) == {"example.org": True, "small.org": True}
    draft = simulate(client, table, "score > 50")
    assert told(draft)["small.org"] == ("dropped", [], ["score"])
    assert step(client, draft, "apply").is_success
    assert answers(client, table, fit) == {"example.org": True, "small.org": None}
    # A run agrees, so nothing changes afterwards.
    run(client, db, table)
    assert answers(client, table, fit) == {"example.org": True, "small.org": None}


def test_undo_restores_a_cleared_answer(client, db, model, table):  # noqa: F811
    add(client, table, name="size", source="input", input_field="count")
    column = write(client, table, name="score", instruction="Rate {{count}}").json()
    only_when(client, table, column["id"], "{{count}} >= 100")
    fit = rule(client, table, "size > 5")
    run(client, db, table)
    draft = simulate(client, table, 'score == "x"')
    assert step(client, draft, "apply").is_success
    assert answers(client, table, fit) == {"example.org": False, "small.org": None}
    assert step(client, draft, "undo").is_success
    assert answers(client, table, fit) == {"example.org": True, "small.org": True}


def test_a_looked_up_answer_can_be_simulated(client, db):
    source, table = imported(client), imported(client)
    add(client, source, source="input", input_field="count")
    run(client, db, source)
    assert lookup(client, table, source).status_code == 201
    rule(client, table, "staff > 5")
    run(client, db, table)
    draft = simulate(client, table, "staff > 500")
    assert told(draft) == {"example.org": ("dropped", [], [])}


def test_one_row_that_cannot_be_judged_does_not_stop_the_rest(client, db, model, table):  # noqa: F811
    add(client, table, name="size", source="input", input_field="count")
    question = {"name": "fit", "prompt": "Large?", "depends_on": ["size"]}
    question["model"] = "demo"
    assert client.post(f"/tables/{table}/reasoning", json=question).is_success
    model.replies = [True, None]
    draft = client.post(
        f"/tables/{table}/simulate", json={"name": "new", "criterion": question}
    ).json()
    done = step(client, draft, "refresh", budget=1).json()
    assert [r["after"] for r in done["rows"]] == [True, None]
    assert done["summary"]["unanswered"] == 1 and done["summary"]["refresh"] == 0
    assert step(client, draft, "apply").is_success
