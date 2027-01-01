"""Answers are marked out of date when their question changes, never for a new name."""

import pytest
from sqlalchemy import func, select
from test_ai_columns import model, write  # noqa: F401
from test_email import approve, connect, preview, server  # noqa: F401
from test_memory import calls  # noqa: F401
from test_reasoning import setup
from test_research import add, imported, run

from api.columns import contact_spec
from shared.models import CellRun, Row, Workspace


def row(client, table):
    return client.get(f"/v1/tables/{table}").json()["rows"][0]


def change(client, table, column, **body):
    result = client.patch(f"/v1/tables/{table}/columns/{column}", json=body)
    assert result.is_success, result.text


def ask(client, table, column, prompt, **options):
    body = {"name": "employees", "input_field": "domain", "source": "pdl", **options}
    result = client.put(
        f"/tables/{table}/columns/{column}", json={**body, "prompt": prompt}
    )
    assert result.is_success, result.text


def test_a_new_question_marks_the_old_answers(client, db, calls):  # noqa: F811
    table = imported(client)
    column = add(client, table, source="pdl").json()["id"]
    assert run(client, db, table)["done"] == 1
    assert row(client, table)["outdated"] == []
    ask(client, table, column, "Number of employees worldwide?")
    assert row(client, table)["outdated"] == [column]
    # The first question again, and its answer fits.
    ask(client, table, column, "How many employees?")
    assert row(client, table)["outdated"] == []
    ask(client, table, column, "Number of employees worldwide?")
    assert run(client, db, table)["done"] == 1
    assert row(client, table)["outdated"] == []


def test_a_new_question_marks_what_was_made_from_its_answers(client, db, calls):  # noqa: F811
    table = imported(client)
    column = add(client, table, source="pdl").json()["id"]
    rule = {"name": "fit", "formula": "employees > 5"}
    fit = client.post(f"/tables/{table}/reasoning", json=rule).json()["id"]
    run(client, db, table)
    ask(client, table, column, "Number of employees worldwide?")
    assert row(client, table)["outdated"] == [column, fit]


def test_a_new_limit_or_rule_marks_the_old_answers(client, db):
    table, _, fit, body = setup(client)
    run(client, db, table)
    path = f"/tables/{table}/columns/{fit['id']}"
    for new in ({"params": {"threshold": 500}}, {"formula": "employees < threshold"}):
        assert row(client, table)["outdated"] == []
        body.update(new)
        assert client.put(path, json=body).is_success
        assert row(client, table)["outdated"] == [fit["id"]]
        assert run(client, db, table)["done"] == 1


def test_test_mode_alone_marks_nothing(client, db, calls):  # noqa: F811
    table = imported(client)
    add(client, table, source="pdl")
    body = {"name": "fit", "formula": "employees > low", "params": {"low": 5}}
    fit = client.post(f"/tables/{table}/reasoning", json=body).json()
    run(client, db, table)
    for on in (True, False):
        db.scalar(select(Workspace)).test_mode = on
        db.commit()
        assert row(client, table)["outdated"] == []
    body["params"] = {"low": 500}
    assert client.put(f"/tables/{table}/columns/{fit['id']}", json=body).is_success
    assert row(client, table)["outdated"] == [fit["id"]]


def test_a_corrected_answer_is_never_marked(client, db, calls):  # noqa: F811
    table = imported(client)
    column = add(client, table, source="pdl").json()["id"]
    run(client, db, table)
    path = f"/v1/tables/{table}/cells/{row(client, table)['id']}/{column}/correction"
    assert client.put(path, json={"value": 9}).is_success
    ask(client, table, column, "Number of employees worldwide?")
    assert row(client, table)["outdated"] == []


def test_a_cell_that_no_longer_runs_is_not_marked(client, db, calls):  # noqa: F811
    """"Update them" would skip it, so the mark could never go away."""
    table = imported(client)
    column = add(client, table, source="pdl").json()["id"]
    run(client, db, table)
    change(client, table, column, run_if="{{count}} > 500")
    ask(client, table, column, "Number of employees worldwide?")
    assert row(client, table)["outdated"] == []
    change(client, table, column, run_if="{{count}} > 5")
    assert row(client, table)["outdated"] == [column]


def judge(client, table, method="post", path="", fact="employees"):
    body = {"name": "opener", "prompt": "Large?", "depends_on": [fact], "model": "demo"}
    return getattr(client, method)(f"/tables/{table}/reasoning{path}", json=body)


@pytest.mark.parametrize("kind", ["ai", "judge", "calculated"])
def test_a_new_name_runs_nothing_again(client, db, model, kind):  # noqa: F811
    model.reply = True
    table = imported(client)
    fact = add(client, table, source="input", input_field="count").json()["id"]

    def reader(name, column=None):
        verb, path = ("put", f"/{column}") if column else ("post", "")
        if kind == "judge":
            if column:
                body = {"name": "opener", "prompt": "Large?", "model": "demo"}
                return client.put(
                    f"/tables/{table}/columns/{column}",
                    json={**body, "depends_on": [name]},
                )
            return judge(client, table, fact=name)
        if kind == "ai":
            text = "Greet {{" + name + "}}"
            return write(
                client, table, verb, path, instruction=text, value_type="bool"
            )
        body = {"name": "opener", "formula": "{{" + name + "}} + 1"}
        return getattr(client, verb)(
            f"/v1/tables/{table}/calculated{path}", json=body
        )

    made = reader("employees")
    assert made.status_code == 201, made.text
    column = made.json()["id"]
    assert run(client, db, table)["done"] == 2
    asked = len(model.asked)
    saved = db.scalar(select(func.count()).select_from(CellRun))
    # A second name, then the first one again.
    for name in ("staff", "people", "employees"):
        change(client, table, fact, name=name)
        assert row(client, table)["outdated"] == []
        assert run(client, db, table)["skipped"] == 2
        # Saving the same question changes nothing either.
        assert reader(name, column).is_success
        assert row(client, table)["outdated"] == []
        assert run(client, db, table)["skipped"] == 2
    assert len(model.asked) == asked
    assert db.scalar(select(func.count()).select_from(CellRun)) == saved
    # It still follows its facts.
    change(client, table, fact, name="staff")
    rid = db.scalar(select(Row.id).filter_by(table_id=table))
    assert client.patch(
        f"/tables/{table}/rows/{rid}", json={"inputs": {"count": "7"}}
    ).is_success
    assert row(client, table)["outdated"] == [fact, column]
    assert run(client, db, table)["done"] == 2


def test_swapped_names_still_tell_the_facts_apart(client, db, model):  # noqa: F811
    table = imported(client)
    one = add(client, table, name="one", source="input", input_field="count").json()
    two = add(
        client,
        table,
        name="two",
        source="input",
        input_field="domain",
        value_type="string",
    ).json()
    made = write(client, table, instruction="Compare {{one}} with {{two}}")
    column = made.json()["id"]
    assert run(client, db, table)["done"] == 3
    for col, name in ((one, "spare"), (two, "one"), (one, "two")):
        change(client, table, col["id"], name=name)
    assert row(client, table)["outdated"] == []
    # The same words now ask about the facts the other way round.
    assert write(
        client, table, "put", f"/{column}", instruction="Compare {{one}} with {{two}}"
    ).is_success
    assert run(client, db, table)["done"] == 1 and len(model.asked) == 2


def test_a_copy_after_a_new_name_is_up_to_date(client, db, model):  # noqa: F811
    table = imported(client)
    fact = add(client, table, source="input", input_field="count").json()["id"]
    write(client, table, instruction="Greet {{employees}}")
    run(client, db, table)
    change(client, table, fact, name="staff")
    copy = client.post(
        f"/v1/tables/{table}/copy",
        json={"name": "Copy", "include_rows": True, "include_answers": True},
    )
    assert copy.is_success, copy.text
    other = copy.json()["table_id"]
    assert row(client, other)["outdated"] == []
    assert run(client, db, other)["skipped"] == 2 and len(model.asked) == 1


def test_simulating_the_same_question_after_a_new_name_is_free(client, db, model):  # noqa: F811
    model.reply = True
    table = imported(client)
    fact = add(client, table, source="input", input_field="count").json()["id"]
    judge(client, table)
    run(client, db, table)
    change(client, table, fact, name="staff")
    body = {"name": "opener", "prompt": "Large?", "depends_on": ["staff"]}
    result = client.post(
        f"/tables/{table}/simulate",
        json={"name": "same", "criterion": {**body, "model": "demo"}, "budget": 0},
    )
    assert result.is_success, result.text
    assert result.json()["summary"]["kept"] == 1 and len(model.asked) == 1


def test_an_email_names_its_outdated_answers(client, db, server):  # noqa: F811
    connect(client)
    made = client.post(
        "/tables/import",
        json={
            "csv_text": "key,email,count\na,ann@example.org,5\nb,bob@example.org,6\n",
            "mapping": {k: k for k in ("key", "email", "count")},
            "row_key_field": "key",
        },
    )
    table = made.json()["table_id"]
    for name in ("size", "other"):
        assert add(client, table, name=name, source="input", input_field="count")
    run(client, db, table)
    draft = {"subject": "Hi", "body": "You have {{size}} people"}
    body, shown = preview(client, table, **draft)
    assert [e["outdated"] for e in shown["emails"]] == [[], []]
    rid = row(client, table)["id"]
    path = f"/tables/{table}/rows/{rid}"
    assert client.patch(path, json={"inputs": {"count": "9"}}).is_success
    # Only the answer that this email uses, and only for that row.
    _, late = preview(client, table, **draft)
    assert [e["outdated"] for e in late["emails"]] == [["size"], []]
    _, plain = preview(client, table, subject="Hi", body="Hello")
    assert [e["outdated"] for e in plain["emails"]] == [[], []]
    # What was approved before must be looked at again.
    refused = client.post(
        f"/v1/tables/{table}/emails", json={**body, "approval": shown["approval"]}
    )
    assert refused.status_code == 409
    run(client, db, table)
    _, fresh = preview(client, table, **draft)
    assert [e["outdated"] for e in fresh["emails"]] == [[], []]


@pytest.fixture
def rejects(client, db, monkeypatch):
    """The companies and questions whose proof the checker rejects."""
    db.get(Workspace, 1).test_mode = True
    db.commit()
    pairs = set()

    def check(spec, value, quote, meter, subject, *_, **__):
        return {"flagged": (subject, spec["prompt"]) in pairs}

    monkeypatch.setattr("worker.research.check_quote", check)
    return pairs


def two_companies(client):
    made = client.post(
        "/tables/import",
        json={
            "csv_text": "domain,email\na.org,ann@example.org\nb.org,bob@example.org\n",
            "mapping": {k: k for k in ("domain", "email")},
            "row_key_field": "domain",
        },
    )
    return made.json()["table_id"]


def warnings(shown, kind="weak"):
    return [e[kind] for e in shown["emails"]]


def test_an_email_names_its_answers_with_weak_proof(client, db, server, rejects):  # noqa: F811
    connect(client)
    table = two_companies(client)
    checked = {"source": "pdl", "checker": True}
    size, _ = (
        add(client, table, name=name, **checked).json()["id"]
        for name in ("size", "other")
    )
    run(client, db, table)
    draft = {"subject": "Hi", "body": "You have {{size}} people"}
    body, shown = preview(client, table, **draft)
    ann, bob = shown["emails"]
    assert ann["weak"] == bob["weak"] == []
    # The same answer, but now on rejected proof.
    rejects.add(("b.org", "Employees worldwide?"))
    ask(client, table, size, "Employees worldwide?", name="size", **checked)
    run(client, db, table)
    _, late = preview(client, table, **draft)
    assert late["emails"] == [ann, bob | {"weak": ["size"]}]
    marked = client.get(f"/v1/tables/{table}").json()["rows"]
    assert [r["weak"] for r in marked] == [[], [size]]
    _, plain = preview(client, table, subject="Hi", body="{{other}}")
    assert warnings(plain) == [[], []]
    # What was approved before must be looked at again.
    refused = client.post(
        f"/v1/tables/{table}/emails", json={**body, "approval": shown["approval"]}
    )
    assert refused.status_code == 409
    # An answer can be both. It is still up to the person who sends.
    ask(client, table, size, "Employees today?", name="size", **checked)
    _, both = preview(client, table, **draft)
    assert warnings(both) == [[], ["size"]]
    assert warnings(both, "outdated") == [["size"], ["size"]]
    assert approve(client, table, **draft).json() == {"queued": 0, "test_sent": 2}
    # Good proof takes the warning away.
    run(client, db, table)
    _, fresh = preview(client, table, subject="Again", body="{{size}}")
    assert warnings(fresh) == warnings(fresh, "outdated") == [[], []]


def test_weak_proof_counts_wherever_an_email_uses_it(
    client,
    db,
    server,  # noqa: F811
    rejects,
    monkeypatch,
):
    connect(client, imap_host="imap.example.org")
    table = two_companies(client)
    checker = {"checker": True, "provider": "openai", "model": "demo"}
    monkeypatch.setattr(
        "api.columns.contact_spec", lambda *args: contact_spec(*args) | checker
    )
    sales = client.post(
        f"/v1/tables/{table}/contacts",
        json={"name": "sales", "input_field": "domain", "role": "Sales"},
    ).json()["id"]
    checked = {"source": "pdl", "checker": True}
    size, _ = (
        add(client, table, name=name, **checked).json()["id"]
        for name in ("size", "other")
    )
    rejects |= {("a.org", "Sales"), ("a.org", "How many employees?")}
    run(client, db, table)

    def weak(**draft):
        _, shown = preview(client, table, **{"subject": "Hi", "body": "Hello"} | draft)
        return warnings(shown)

    assert weak() == [[], []]
    later = [{"wait_days": 2, "body": "{{size}}"}]
    assert weak(follow_ups=later) == [["size"], []]
    contact = {"recipient_field": None, "recipient_column_id": sales}
    assert weak(**contact) == [["sales"], []]
    # Always in the same order, or an approval would be refused for no reason.
    rejects.add(("a.org", "Employees now?"))
    ask(client, table, size, "Employees now?", name="size", **checked)
    # Each person gets one of two versions. Only the one that uses the answer counts.
    named = {"weak": [], "outdated": []}
    plain = {"subject": "Hi", "body": "Hello"}
    for one, two in (
        (plain, plain | {"body": "{{ size }}"}),
        (plain | {"subject": "{{size}} people"}, plain),
    ):
        _, shown = preview(client, table, **one, second=two)
        for kind, found in named.items():
            found.append(warnings(shown, kind))
    assert sorted(named["weak"]) == [[[], []], [["size"], []]]
    assert sorted(named["outdated"]) == [[[], ["size"]], [["size"], []]]
    run(client, db, table)
    names = ["sales", "size", "other"]
    assert weak(**contact, body="{{other}} {{size}}") == [names, []]


def test_one_rejected_proof_is_enough(client, db, server, rejects):  # noqa: F811
    connect(client)
    table = two_companies(client)
    checked = {"source": "pdl", "checker": True}
    size = add(client, table, name="size", **checked).json()["id"]
    add(client, table, name="other", prompt="Employees worldwide?", **checked)
    rule = {"name": "fit", "formula": "size >= 0 and other >= 0"}
    made = client.post(f"/tables/{table}/reasoning", json=rule)
    assert made.is_success, made.text
    rejects.add(("a.org", "How many employees?"))
    run(client, db, table)
    draft = {"subject": "Hi", "body": "{{size}} {{other}} {{fit}}"}
    _, shown = preview(client, table, **draft)
    assert warnings(shown) == [["size", "fit"], []]
    # A person's own answer has no proof to reject.
    path = f"/v1/tables/{table}/cells/{row(client, table)['id']}/{size}/correction"
    assert client.put(path, json={"value": 10}).is_success
    run(client, db, table)
    _, shown = preview(client, table, **draft)
    assert warnings(shown) == [[], []]
