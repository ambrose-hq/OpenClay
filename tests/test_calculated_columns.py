import json

import pytest
from sqlalchemy import func, select
from test_ai_columns import model, value  # noqa: F401
from test_research import add, imported, run

from shared.calculation import calculate, parse
from shared.models import Cell, CellRun, Row, Workspace

ROW = {
    "staff": 430,
    "raised": "$2,500,000",
    "share": "12.5%",
    "Head count": "1,200",
    "country": "United States",
    "email": "Ada.Lovelace@example.org",
    "tags": ["SaaS", "Fintech"],
    "founded": "2016-05-01",
    "remote": True,
    "gap": None,
    "empty": "  ",
}


@pytest.mark.parametrize(
    ("formula", "expected"),
    [
        ("{{staff}} * 2 + 1", 861),
        ("= {{raised}} / 1000000", 2.5),
        ("{{Head count}} - 200", 1000),
        ("0.1 + 0.2 + {{staff}} * 0", 0.3),
        ("{{staff}} / 0", None),
        ("-{{staff}}", -430),
        ("ROUND(2.5 + {{staff}} * 0)", 3),
        ("ROUND({{staff}} / 7, 2)", 61.43),
        ("ROUND({{staff}}, -2)", 400),
        ("SUM(1, {{staff}}, 2)", 433),
        ("MIN({{staff}}, 100)", 100),
        ("max({{staff}}, 100)", 430),
        # Points for a lead score, with a blank counted only when asked.
        ('IF({{staff}} > 100, 40, 0) + IF({{country}} == "united states", 30, 0)', 70),
        ("{{staff}} + {{gap}}", None),
        ("{{staff}} + FIRST({{gap}}, {{empty}}, 5)", 435),
        ("ISBLANK({{gap}}) and ISBLANK({{empty}})", True),
        ("IF({{gap}} > 5, 1, 2)", None),
        ("IF({{staff}} < 5, 1)", None),
        # A blank only matters if it could change the answer.
        ("{{gap}} > 5 or {{staff}} > 5", True),
        ("{{gap}} > 5 and {{staff}} < 5", False),
        ("{{gap}} > 5 or {{staff}} < 5", None),
        ("not {{remote}}", False),
        ('{{gap}} == ""', True),
        ('"" != {{staff}}', True),
        ('IF({{empty}} == "", 0, {{staff}})', 0),
        ("0 == \"\" or {{staff}} < 5", False),
        ("1 if {{staff}} > 5 else 2", 1),
        ("100 < {{staff}} <= 430", True),
        ('{{country}} in ["UNITED STATES", "UK"]', True),
        ('{{country}} not in ["UK"]', True),
        ('"saas" in {{tags}}', True),
        ('CONTAINS({{tags}}, "bank", "fintech")', True),
        ('CONTAINS({{country}}, "states")', True),
        ('{{founded}} >= "2015-01-01"', True),
        ('{{country}} > 5', None),
        ('{{country}} + 5', None),
        ('"Hi " & {{country}} & "!"', "Hi United States!"),
        ('"Hi {{country}}, {{staff}} people"', "Hi United States, 430 people"),
        ('"Hi {{gap}}"', None),
        ('JOIN({{tags}}, ": ", {{remote}})', "SaaS, Fintech: Yes"),
        ('SPLIT({{email}}, "@", -1)', "example.org"),
        ('SPLIT(SPLIT({{email}}, "@", 1), ".", 1)', "Ada"),
        ('SPLIT({{email}}, "@", 3)', None),
        ('LOWER({{country}}) & UPPER("x")', "united statesX"),
        ('REPLACE({{country}}, "United ", "")', "States"),
        ('REPLACE({{country}}, "", "x")', None),
        ("LEN({{tags}})", 2),
        ('IF({{staff}} >= 1000, "Large",\n  IF({{staff}} >= 100, "Medium", "Small"))', "Medium"),
        ("{{staff}} * 1e15 * 1e15 * " + "*".join(["1e15"] * 30), None),
    ],
)
def test_works_out_an_answer(formula, expected):
    found = calculate(formula, ROW)
    assert found == expected and type(found) is type(expected)


@pytest.mark.parametrize(
    "formula",
    [
        "IF({{staff}} = 5, 1, 0)",
        "{{staff}} +",
        "{{staff}} ** 99999",
        "{{staff}}.real",
        "open('/etc/passwd')",
        "__import__('os')",
        "(lambda: {{staff}})()",
        "[x for x in {{tags}}]",
        "{{tags}}[0]",
        "f'{ {{staff}} }'",
        "b'x'",
        "None",
        "SUM(*{{tags}})",
        "IF({{staff}} > 5)",
        "{{staff}} > large",
        "{{secret.acme}}",
        "SUM",
        "{{staff}} + 99999999999999999999",
        "+".join(["{{staff}}"] * 400),
        "(" * 500 + "{{staff}}" + ")" * 500,
    ],
)
def test_refuses_anything_else(formula):
    with pytest.raises(ValueError):
        parse(formula)


def test_the_examples_shown_to_the_model_can_be_read():
    from api.calculated_columns import EXAMPLES

    for formula in EXAMPLES.values():
        parse(formula)


def test_text_cannot_grow_without_limit():
    grow = '"aaaaaaaaaa"'
    for _ in range(12):
        grow = f'REPLACE({grow}, "a", "aaaaaaaaaa")'
    assert calculate(grow + " & {{staff}}", ROW) is None


def work_out(client, table, formula, method="post", path="", **kw):
    body = {"name": "score", "formula": formula, **kw}
    return getattr(client, method)(f"/v1/tables/{table}/calculated{path}", json=body)


def test_runs_for_free_and_keeps_the_sources(client, db):
    table = imported(client)
    fact = add(client, table, source="input", input_field="count").json()["id"]
    made = work_out(client, table, "{{employees}} * 2 + {{count}}")
    assert made.status_code == 201, made.text
    column = made.json()["id"]
    result = run(client, db, table)
    assert result["done"] == 2 and float(result["spent"]) == 0
    assert value(client, table, column) == 1290
    runs = db.scalars(select(CellRun).order_by(CellRun.id)).all()
    assert runs[1].evidence_ids == runs[0].evidence_ids != []
    # Renaming a column it uses changes the formula too.
    url = f"/v1/tables/{table}/columns/{fact}"
    assert client.patch(url, json={"name": "staff"}).status_code == 200
    made = work_out(client, table, "{{staff}} + 1", "put", f"/{column}")
    assert made.status_code == 200, made.text
    run(client, db, table)
    assert value(client, table, column) == 431
    other = client.get(f"/v1/tables/{table}").json()["columns"]
    assert "reasoning" not in {c["name"] for c in other}


def test_a_fallback_works_when_another_column_is_blank(client, db):
    table = imported(client)
    row = db.scalar(select(Row).filter_by(table_id=table))
    client.patch(f"/v1/tables/{table}/rows/{row.id}", json={"inputs": {"count": ""}})
    add(client, table, source="input", input_field="count")
    column = work_out(client, table, "FIRST({{employees}}, 7)").json()["id"]
    strict = work_out(client, table, "{{employees}} + 1", name="strict").json()["id"]
    result = run(client, db, table)
    assert (result["done"], result["unsupported"]) == (1, 2)
    assert value(client, table, column) == 7
    assert value(client, table, strict) is None


def test_rules_and_scores_build_on_each_other(client, db):
    table = imported(client)
    work_out(client, table, "{{count}} / 10")
    made = client.post(
        f"/v1/tables/{table}/reasoning",
        json={"name": "good", "formula": "score >= 40", "depends_on": ["score"]},
    )
    assert made.status_code == 201, made.text
    tier = work_out(
        client, table, 'IF({{good}}, "A", "B")', name="tier", value_type="string"
    ).json()["id"]
    run(client, db, table)
    assert value(client, table, tier) == "A"
    again = run(client, db, table)
    assert again["done"] == 0
    assert db.scalar(select(func.count()).select_from(CellRun)) == 3


def test_moves_between_tables_as_a_recipe(client, db):
    table = imported(client)
    work_out(client, table, 'JOIN({{domain}}, "!")', value_type="string")
    text = client.get(f"/v1/tables/{table}/recipe").text
    other = imported(client)
    made = client.post(f"/v1/tables/{other}/recipe", json={"yaml_text": text})
    assert made.status_code in (200, 201), made.text
    assert client.get(f"/v1/tables/{other}/recipe").text == text


def test_a_recipe_with_only_a_formula_is_still_a_rule():
    from api.columns import Reasoning
    from api.recipe_files import Entry

    entry = Entry(definition={"name": "big", "formula": "staff > 5"})
    assert isinstance(entry.definition, Reasoning)


@pytest.mark.parametrize("formula", ["1 + 1", "{{nobody}} + 1", "{{score}} + 1", "x"])
def test_refuses_a_formula_it_cannot_use(client, formula):
    assert work_out(client, imported(client), formula).status_code in (409, 422)


def test_try_shows_answers_without_saving(client, db):
    table = imported(client)
    row = db.scalar(select(Row.id).filter_by(table_id=table))
    url = f"/v1/tables/{table}/calculated/try"
    body = {"formula": "{{count}} + 1", "row_ids": [row]}
    assert client.post(url, json=body).json() == {"answers": [{"row_id": row, "value": 431}]}
    assert client.post(url, json={**body, "row_ids": [row + 999]}).status_code == 404
    assert not db.scalar(select(func.count()).select_from(Cell))


def test_a_model_can_write_the_formula(client, db, monkeypatch, model):  # noqa: F811
    from shared.provider_runtime import Result
    from shared.providers import Providers

    table = imported(client)
    row = db.scalar(select(Row.id).filter_by(table_id=table))
    replies = [{"formula": "{{staff}} * 2", "value_type": "number"}]
    asked = []

    def chat(self, provider, name, prompt):
        asked.append(json.loads(prompt[prompt.index('{"task"') :]))
        return Result({"json": replies.pop(0)})

    monkeypatch.setattr(Providers, "chat", chat)
    url = f"/v1/tables/{table}/calculated/suggest"
    body = {"request": "Double the count", "model": "demo", "row_ids": [row]}
    good = {"formula": "{{count}} * 2", "value_type": "number"}
    replies.append(good)
    made = client.post(url, json=body)
    assert made.status_code == 200, made.text
    assert {k: made.json()[k] for k in good} == good
    # The unknown column was sent back once, and no more.
    assert asked[1]["last_reply_was_refused"] == "Unknown column staff"
    assert asked[0]["samples"] == [{"domain": "example.org", "count": "430"}]
    # A formula that is blank for every sample is questioned once, then kept.
    blank = {"formula": "SPLIT({{domain}}, \".\", 9)", "value_type": "string"}
    replies[:] = [blank, blank]
    assert client.post(url, json=body).json()["formula"] == blank["formula"]
    assert "blank" in asked[-1]["last_reply_was_refused"] and not replies
    replies[:] = [{"formula": None}]
    assert client.post(url, json=body).status_code == 422
    replies[:] = [{"formula": 5, "value_type": "x"}] * 2
    assert client.post(url, json=body).status_code == 422


def test_test_mode_suggests_a_formula_for_free(client, db):
    table = imported(client)
    db.scalar(select(Workspace)).test_mode = True
    db.flush()
    url = f"/v1/tables/{table}/calculated/suggest"
    made = client.post(url, json={"request": "Join them"}).json()
    assert made["test_mode"] and float(made["cost"]) == 0
    assert work_out(client, table, made["formula"], value_type="string").is_success
