import json
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select
from test_research import add, imported, run

from shared.models import (
    CellRun,
    CompanyFact,
    Evidence,
    ProviderKey,
    ResponseCache,
    Row,
    Workspace,
)
from shared.provider_runtime import Result
from shared.providers import Providers
from worker.engine import work_one

ANSWERS = [
    {"name": "boss", "prompt": "Who is the chief executive?"},
    {"name": "founded", "prompt": "In which year did it start?", "value_type": "number"},
]
PAGE = "Ann Lee is our chief executive. We started in 2012 in Oslo."
BOSS = {"value": "Ann Lee", "source_url": "https://a.test/1", "quote": "Ann Lee is our chief"}
FOUNDED = {"value": 2012, "source_url": "https://a.test/1", "quote": "We started in 2012"}


@pytest.fixture
def web(monkeypatch):
    """Stands in for search, pages and the model, and remembers what each was asked."""
    monkeypatch.setenv(
        "OPENCLAY_PRICES",
        '{"serper":0.01,"openai/demo/input":1,"openai/demo/output":1}',
    )

    class Web:
        searches, asked, checked, prompts = [], [], [], []
        replies = [{"boss": BOSS, "founded": FOUNDED}]
        verdicts = {}

    web = Web()
    for name in ("searches", "asked", "checked", "prompts"):
        setattr(web, name, [])

    def search(self, query):
        web.searches.append(query)
        pages = [{"url": f"https://{c}.test/{i}"} for i in range(1, 3) for c in "abc"]
        return Result({"results": pages}, Decimal("0.01"))

    def chat(self, provider, model, prompt):
        web.prompts.append(prompt)
        context = json.loads(prompt[prompt.index("{") :])
        if "quote" in context:
            web.checked.append(context)
            good = web.verdicts.get(context["quote"], True)
            return Result({"json": {"supported": good, "reason": "read it"}})
        web.asked.append(context)
        reply = web.replies.pop(0) if len(web.replies) > 1 else web.replies[0]
        return Result({"json": reply})

    monkeypatch.setattr(Providers, "search", search)
    monkeypatch.setattr(Providers, "fetch", lambda *_: Result({"text": PAGE}))
    monkeypatch.setattr(Providers, "chat", chat)
    return web


def ask(client, table, **kw):
    return add(
        client,
        table,
        **{"name": "about", "prompt": "Company facts", "model": "demo", "answers": ANSWERS, **kw},
    )


def cells(client, table):
    """The first row's values by column name."""
    grid = client.get(f"/v1/tables/{table}").json()
    values = grid["rows"][0]["values"]
    return {c["name"]: values.get(str(c["id"])) for c in grid["columns"]}


def test_one_search_fills_several_columns_each_with_its_own_proof(client, db, web):
    table = imported(client)
    made = ask(client, table, checker=True)
    assert made.status_code == 201, made.text
    web.verdicts = {FOUNDED["quote"]: False}
    assert run(client, db, table)["done"] == 3
    assert cells(client, table) == {
        "about": ["boss: Ann Lee", "founded: 2012"],
        "boss": "Ann Lee",
        "founded": 2012,
    }
    assert len(web.searches) == len(web.asked) == 1 and len(web.checked) == 2
    assert [q["name"] for q in web.asked[0]["questions"]] == ["boss", "founded"]
    assert ANSWERS[1]["prompt"] in web.checked[1]["question"]
    facts = db.scalars(select(Evidence).order_by(Evidence.id)).all()
    assert [f.quote for f in facts] == [BOSS["quote"], FOUNDED["quote"]]
    assert [f.verification["flagged"] for f in facts] == [False, True]
    assert sum(f.cost for f in facts) == Decimal("0.01")
    # A weak proof marks only the answer it belongs to.
    shown = {
        c.value: c.evidence_ids
        for c in db.scalars(select(CellRun))
        if not isinstance(c.value, list)
    }
    assert shown == {"Ann Lee": [facts[0].id], 2012: [facts[1].id]}
    assert run(client, db, table)["skipped"] == 3 and len(web.searches) == 1


def test_only_missing_answers_are_looked_for_again(client, db, web):
    unproved = {**FOUNDED, "quote": "Founded in 2012"}
    wrong_type = {**FOUNDED, "value": "2012"}
    for second, found in [(FOUNDED, 2012), (unproved, None), (wrong_type, None)]:
        table = imported(client)
        ask(client, table)
        web.asked.clear()
        web.replies = [{"boss": BOSS, "founded": unproved}, {"founded": second}]
        run(client, db, table)
        assert [len(a["questions"]) for a in web.asked] == [2, 1]
        assert web.searches[-2:] == [
            "example.org Company facts",
            "example.org In which year did it start?",
        ]
        assert not {p["url"] for p in web.asked[0]["pages"]} & {
            p["url"] for p in web.asked[1]["pages"]
        }
        assert cells(client, table)["founded"] == found
        assert cells(client, table)["boss"] == "Ann Lee"


@pytest.mark.parametrize("reply", [{}, {"boss": None, "founded": "2012"}])
def test_nothing_found_leaves_every_answer_blank(client, db, web, reply):
    table = imported(client)
    ask(client, table)
    web.replies = [reply]
    assert run(client, db, table)["unsupported"] == 3
    assert set(cells(client, table).values()) == {None}


def test_a_question_can_name_fields_and_columns(client, db, web):
    table = imported(client)
    add(client, table, name="staff", source="input", input_field="count")
    web.replies = [BOSS]
    made = add(
        client,
        table,
        name="lead",
        prompt="Who leads the {{staff}} people, or {{count}}?",
        model="demo",
        checker=True,
    )
    assert made.status_code == 201, made.text
    assert made.json()["spec"]["inputs"] == ["domain", "count"]
    assert made.json()["spec"]["depends_on"] == ["staff"]
    assert run(client, db, table)["done"] == 2
    assert web.searches == ["example.org Who leads the 430 people, or 430?"]
    for context in (web.asked[0], web.checked[0]):
        assert context["values"] == {"staff": 430, "count": "430"}
        assert "{{staff}}" in context["question"]
    # What is known about the row is not true for the company in every table.
    assert not db.scalars(select(CompanyFact)).all()
    # The proof of a fact it was built on stays with it.
    assert len(db.scalars(select(CellRun).order_by(CellRun.id)).all()[-1].evidence_ids) == 2


def test_a_blank_value_costs_nothing(client, db, web):
    table = imported(client)
    add(client, table, prompt="Who runs {{count}}?", model="demo")
    db.scalar(select(Row)).inputs = {"domain": "example.org", "count": " "}
    db.flush()
    assert run(client, db, table)["unsupported"] == 1
    assert not web.searches and not web.asked


def test_other_questions_are_asked_as_before(client, db, web):
    table = imported(client)
    web.replies = [BOSS]
    add(client, table, prompt="Who leads it?", model="demo", checker=True)
    run(client, db, table)
    assert "curly" not in "".join(web.prompts)
    assert "values" not in web.asked[0] and "values" not in web.checked[0]


def test_what_cannot_be_asked(client):
    table = imported(client)
    same = [ANSWERS[0], ANSWERS[0]]
    for body, why in [
        ({"source": "input"}, "web question only"),
        ({"answers": None, "source": "input", "prompt": "{{count}}"}, "web question only"),
        ({"answers": None, "prompt": "Who runs {{team}}?"}, "Unknown column team"),
        ({"answers": None, "prompt": "Use {{secret.key}}"}, "Keys cannot"),
        ({"answers": same}, "its own name"),
        ({"answers": [ANSWERS[0], {**ANSWERS[1], "name": "about"}]}, "its own name"),
        ({"answers": [ANSWERS[0], {**ANSWERS[1], "name": "domain"}]}, "already in use"),
        ({"answers": ANSWERS[:1]}, ""),
    ]:
        refused = ask(client, table, **body)
        assert refused.status_code in (409, 422) and why in refused.text, refused.text


def test_changing_the_answers(client, db, web):
    table = imported(client)
    made = ask(client, table).json()
    path = f"/tables/{table}/columns/{made['id']}"
    base = f"/v1/tables/{table}/columns"
    listed = {c["name"]: c for c in client.get(base).json()}
    assert listed["boss"]["definition"] == {
        "name": "boss",
        "column": "about",
        "answer": "boss",
    }
    # The list can be sent back as it is, and renaming does not lose the answers.
    assert client.put(path, json=listed["about"]["definition"]).is_success
    rename = client.patch(f"{base}/{made['id']}", json={"name": "facts"})
    assert rename.is_success, rename.text
    body = {**listed["about"]["definition"], "name": "facts"}
    city = {"name": "city", "prompt": "Where is it?", "value_type": "list"}
    assert client.put(path, json={**body, "answers": [*ANSWERS, city]}).is_success
    web.replies = [
        {
            "boss": BOSS,
            "founded": FOUNDED,
            "city": {**BOSS, "value": ["Oslo", "Bergen"], "quote": "in Oslo"},
        }
    ]
    assert run(client, db, table)["done"] == 4
    assert cells(client, table)["city"] == ["Oslo", "Bergen"]
    assert cells(client, table)["facts"][-1] == "city: Oslo, Bergen"
    refused = client.put(path, json={**body, "answers": [ANSWERS[1], city]})
    assert refused.status_code == 409 and "Delete the column boss" in refused.text
    gone = client.delete(f"{base}/{listed['boss']['id']}?confirm=boss")
    assert gone.status_code == 204, gone.text
    assert client.put(path, json={**body, "answers": [ANSWERS[1], city]}).is_success
    blocked = client.delete(f"{base}/{made['id']}?confirm=facts")
    assert blocked.status_code == 409 and "city, founded" in blocked.text


def test_corrections_belong_to_one_answer(client, db, web):
    table = imported(client)
    made = ask(client, table).json()
    run(client, db, table)
    row = db.scalar(select(Row.id))
    ids = {c["name"]: c["id"] for c in client.get(f"/v1/tables/{table}").json()["columns"]}
    path = f"/v1/tables/{table}/cells/{row}/%s/correction"
    refused = client.put(path % made["id"], json={"value": ["boss: Bo"]})
    assert refused.status_code == 422 and "its own column" in refused.text
    assert client.put(path % ids["boss"], json={"value": "Bo"}).is_success
    run(client, db, table)
    assert cells(client, table)["boss"] == "Bo"


def test_moves_to_another_table_as_a_recipe(client, db, web):
    first = imported(client)
    add(client, first, name="staff", source="input", input_field="count")
    ask(client, first, prompt="Facts, knowing {{staff}} work there")
    text = client.get(f"/v1/tables/{first}/recipe").text
    second = imported(client)
    moved = client.post(f"/v1/tables/{second}/recipe", json={"yaml_text": text})
    assert moved.status_code == 201, moved.text
    run(client, db, second)
    assert cells(client, second)["founded"] == 2012
    alone = "version: 1\ncolumns:\n- definition: {name: x, column: staff, answer: boss}\n"
    refused = client.post(f"/v1/tables/{second}/recipe", json={"yaml_text": alone})
    assert refused.status_code == 422


def test_works_with_sample_answers(client, db):
    db.scalar(select(Workspace)).test_mode = True
    db.flush()
    table = imported(client)
    ask(client, table, checker=True)
    estimate = client.post(f"/tables/{table}/runs/estimate", json={})
    assert estimate.json()["estimated_cost"] == "0", estimate.text
    assert run(client, db, table)["done"] == 3
    assert isinstance(cells(client, table)["founded"], int)


def test_the_estimate_counts_one_search_and_a_check_for_each_answer(client, db, web):
    table = imported(client)
    ask(client, table, checker=True)
    db.add(ProviderKey(provider="serper", ciphertext=b"x"))
    # What one call of this model has cost on average.
    db.add(
        ResponseCache(
            model="demo",
            provider="openai",
            request_hash="h",
            response=b"",
            cost=Decimal("0.002"),
            ttl_seconds=60,
            fetched_at=datetime.now(UTC),
        )
    )
    db.flush()
    estimate = client.post(f"/tables/{table}/runs/estimate", json={}).json()
    assert Decimal(estimate["estimated_cost"]) == Decimal("0.016"), estimate


def test_alerts_need_a_question_with_one_answer_of_its_own(client, db, web):
    table = imported(client)
    plain = {
        "name": "news",
        "prompt": "What is new?",
        "input_field": "domain",
        "model": "demo",
    }
    made = add(client, table, **plain).json()
    ask(client, table, prompt="Facts, knowing {{news}}")
    offered = {
        c["name"]: c["signals"]
        for c in client.get(f"/v1/tables/{table}").json()["columns"]
    }
    assert offered["news"] and not offered["about"] and not offered["boss"]
    watch = {"column_id": made["id"], "kind": "news"}
    plan = {"frequency": "weekly", "budget": "1", "cell_budget": "1", "signals": [watch]}
    saved = client.put(f"/v1/tables/{table}/schedule", json=plan)
    assert saved.is_success, saved.text
    path = f"/tables/{table}/columns/{made['id']}"
    refused = client.put(path, json={**plain, "answers": ANSWERS})
    assert refused.status_code == 409 and "alert" in refused.text
    assert client.put(path, json={**plain, "prompt": "Any news?"}).is_success


def test_a_second_search_must_fit_the_budget_of_the_row(client, db, web):
    table = imported(client)
    ask(client, table)
    web.replies = [{"boss": BOSS}]
    limits = {"budget": "2", "cell_budget": "0.04"}
    started = client.post(f"/tables/{table}/runs", json=limits).json()
    while work_one(db):
        pass
    done = client.get(f"/runs/{started['id']}").json()
    assert done["status"] == "completed" and len(web.searches) == 1
    assert cells(client, table)["boss"] == "Ann Lee"
