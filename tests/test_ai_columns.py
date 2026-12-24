import json

import pytest
from sqlalchemy import func, select
from test_research import add, imported, run

from shared.models import Cell, CellRun, Row, Workspace
from shared.provider_runtime import Result
from shared.providers import Providers


@pytest.fixture
def model(monkeypatch):
    """Stands in for the AI model, and remembers what it was asked."""
    monkeypatch.setenv(
        "OPENCLAY_PRICES", '{"openai/demo/input":1,"openai/demo/output":1}'
    )

    class Model:
        reply = "Hello example.org"
        missing = []
        replies = None  # Answers to give in turn, instead of the same one.

    model = Model()
    model.asked = []

    def chat(self, provider, name, prompt):
        model.asked.append(json.loads(prompt[prompt.index("{") :]))
        reply = model.replies.pop(0) if model.replies else model.reply
        return Result({"json": {"missing": model.missing, "value": reply}})

    monkeypatch.setattr(Providers, "chat", chat)
    return model


def write(client, table, method="post", path="", **kw):
    body = {"name": "opener", "instruction": "Greet {{domain}}", "model": "demo"}
    return getattr(client, method)(f"/v1/tables/{table}/ai{path}", json={**body, **kw})


def value(client, table, column):
    row = client.get(f"/v1/tables/{table}").json()["rows"][0]
    return row["values"].get(str(column))


def test_writes_text_from_facts_and_keeps_their_sources(client, db, model):
    table = imported(client)
    add(client, table, source="input", input_field="count")
    made = write(client, table, instruction="Say {{employees}} staff at {{domain}}")
    assert made.status_code == 201, made.text
    assert run(client, db, table)["done"] == 2
    assert value(client, table, made.json()["id"]) == "Hello example.org"
    assert model.asked[0]["values"] == {"domain": "example.org", "employees": 430}
    cells = db.scalars(select(CellRun).order_by(CellRun.id)).all()
    assert cells[1].evidence_ids == cells[0].evidence_ids != []


@pytest.mark.parametrize(
    ("options", "reply", "kept"),
    [
        ({"choices": ["Good fit", "Poor fit"]}, "good FIT", "Good fit"),
        ({"choices": ["Good fit", "Poor fit"]}, "Maybe", None),
        ({"value_type": "number", "lowest": 0, "highest": 10}, 7, 7),
        ({"value_type": "number", "lowest": 0, "highest": 10}, 11, None),
        ({"value_type": "number"}, "7", None),
        ({"value_type": "bool"}, True, True),
        ({"value_type": "list"}, ["a", "b"], ["a", "b"]),
        ({}, "  Hi there ", "Hi there"),
        ({}, None, None),
        ({}, "Hi [First name], hello", None),
        ({}, "Hi {{name}}", None),
        ({}, "Tools [and more]", "Tools [and more]"),
        ({}, "Well done on raising $984 million", None),
        ({"value_type": "list"}, ["Raised 984"], None),
        ({"instruction": "Offer {{domain}} 15 minutes"}, "15 minutes?", "15 minutes?"),
        ({"value_type": "date"}, "2026-01-05", "2026-01-05"),
    ],
)
def test_keeps_only_answers_that_follow_the_rules(
    client, db, model, options, reply, kept
):
    table = imported(client)
    model.reply = reply
    column = write(client, table, **options).json()["id"]
    result = run(client, db, table)
    assert (result["done"], result["unsupported"]) == ((1, 0) if kept else (0, 1))
    assert value(client, table, column) == kept


def test_a_broken_rule_gets_one_more_try(client, db, model):
    table = imported(client)
    model.replies = ["Raised $984 million", "Hello there"]
    column = write(client, table).json()["id"]
    assert run(client, db, table)["done"] == 1
    assert value(client, table, column) == "Hello there"
    assert "984" in model.asked[1]["last_reply_was_refused"]


def test_a_missing_fact_leaves_the_row_blank(client, db, model):
    table = imported(client)
    model.missing = ["funding amount"]
    write(client, table)
    assert run(client, db, table)["unsupported"] == 1 and len(model.asked) == 1


def test_numbers_match_however_they_are_written(client, db, model):
    table = imported(client)
    row = db.scalar(select(Row).filter_by(table_id=table))
    client.patch(f"/v1/tables/{table}/rows/{row.id}", json={"inputs": {"count": "2500"}})
    model.reply = "All 2,500 of you."
    write(client, table, instruction="Greet {{count}} people")
    assert run(client, db, table)["done"] == 1


def test_blank_facts_cost_nothing(client, db, model):
    table = imported(client)
    write(client, table, instruction="Greet {{domain}} with {{count}}")
    row = db.scalar(select(Row).filter_by(table_id=table))
    client.patch(f"/v1/tables/{table}/rows/{row.id}", json={"inputs": {"count": " "}})
    assert run(client, db, table)["unsupported"] == 1 and not model.asked


def test_writes_again_only_when_something_changed(client, db, model):
    table = imported(client)
    column = write(client, table).json()["id"]
    run(client, db, table)
    assert run(client, db, table)["skipped"] == 1 and len(model.asked) == 1
    # A scheduled refresh looks for new facts. The same facts need no new text.
    refresh = {"budget": "1", "cell_budget": "1"}
    refresh["refresh_before"] = "2999-01-01T00:00:00Z"
    from worker.engine import work_one

    assert client.post(f"/v1/tables/{table}/runs", json=refresh).status_code == 201
    while work_one(db):
        pass
    assert len(model.asked) == 1
    changed = write(client, table, "put", f"/{column}", instruction="Thank {{domain}}")
    assert changed.status_code == 200, changed.text
    assert run(client, db, table)["done"] == 1 and len(model.asked) == 2


def test_other_columns_can_build_on_it(client, db, model):
    table = imported(client)
    model.reply = 80
    write(client, table, name="score", value_type="number")
    client.post(
        f"/v1/tables/{table}/reasoning", json={"name": "fit", "formula": "score >= 70"}
    )
    assert run(client, db, table)["done"] == 2
    assert True in [c.value for c in db.scalars(select(CellRun))]


def test_renaming_a_column_updates_the_instruction(client, db, model):
    table = imported(client)
    fact = add(client, table, source="input", input_field="count").json()["id"]
    column = write(client, table, instruction="Say {{employees}}").json()["id"]
    url = f"/v1/tables/{table}/columns/{fact}"
    assert client.patch(url, json={"name": "staff"}).status_code == 200
    assert run(client, db, table)["done"] == 2
    assert model.asked[0]["instruction"] == "Say {{staff}}"
    assert value(client, table, column)


def test_moves_between_tables_as_a_recipe(client, db, model):
    table = imported(client)
    write(client, table, choices=["A", "B"])
    text = client.get(f"/v1/tables/{table}/recipe").text
    other = imported(client)
    made = client.post(f"/v1/tables/{other}/recipe", json={"yaml_text": text})
    assert made.status_code in (200, 201), made.text
    assert client.get(f"/v1/tables/{other}/recipe").text == text


@pytest.mark.parametrize(
    "body",
    [
        {"instruction": "Greet everyone"},
        {"instruction": "Greet {{nobody}}"},
        {"instruction": "Use {{secret.acme}} on {{domain}}"},
        {"instruction": "  "},
        {"choices": ["Only one"]},
        {"choices": ["Same", "same"]},
        {"choices": ["A", "B"], "value_type": "number"},
        {"value_type": "number", "lowest": 5, "highest": 1},
        {"lowest": 5},
        {"name": "domain"},
    ],
)
def test_refuses_an_instruction_it_cannot_follow(client, model, body):
    assert write(client, imported(client), **body).status_code in (409, 422)


def test_try_shows_answers_without_saving_them(client, db, model):
    table = imported(client)
    row = db.scalar(select(Row).filter_by(table_id=table)).id
    body = {"instruction": "Greet {{domain}}", "model": "demo", "row_ids": [row]}
    url = f"/v1/tables/{table}/ai/try"
    reply = client.post(url, json=body)
    assert reply.json() == {
        "answers": [{"row_id": row, "value": "Hello example.org"}],
        "cost": "0",
        "test_mode": False,
    }
    assert client.post(url, json={**body, "row_ids": [row + 999]}).status_code == 404
    assert client.post(url, json={**body, "budget": "0.000001"}).status_code == 409
    assert not db.scalar(select(func.count()).select_from(Cell))


def test_test_mode_fills_every_kind_for_free(client, db):
    table = imported(client)
    db.scalar(select(Workspace)).test_mode = True
    db.flush()
    kinds = [
        {"value_type": "string"},
        {"value_type": "number", "lowest": 1, "highest": 5},
        {"value_type": "bool"},
        {"value_type": "date"},
        {"value_type": "list"},
        {"choices": ["A", "B"]},
    ]
    for i, kind in enumerate(kinds):
        assert write(client, table, name=f"c{i}", **kind).status_code == 201
    result = run(client, db, table)
    assert result["done"] == len(kinds) and float(result["spent"]) == 0
