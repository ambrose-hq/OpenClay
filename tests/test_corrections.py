from sqlalchemy import select
from test_blame import compare
from test_reasoning import setup
from test_research import run
from test_scenarios import preview
from test_workspaces import account

from shared.models import Row


def test_correct_preview_blame_remove(client, db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    _, owner = account(db, "agency")
    _, other = account(db, "other")
    client.headers.update(owner)
    t, a, b, _ = setup(client)
    first = run(client, db, t)
    row = db.scalar(select(Row.id).filter_by(table_id=t))
    root = f"/v1/tables/{t}"
    cell = f"{root}/cells/{row}/{a['id']}"
    path = cell + "/correction"
    body = {"value": 150, "reason": "Verified by phone"}
    assert client.put(path, headers=other, json=body).status_code == 404
    assert client.put(path, json={"value": False}).status_code == 422
    assert client.put(path, json=body).is_success
    history = client.get(cell).json()
    assert history[0]["change"]["user_id"] and history[0]["change"]["original"] == 430
    assert (
        history[0]["value"] == 150 and history[0]["change"]["reason"] == body["reason"]
    )
    assert preview(client, t, 200)["summary"]["after"] == 0
    second = run(client, db, t)
    assert second["skipped"] == 1
    result = compare(client, t, b["id"], first["id"], second["id"]).json()
    assert result["delta"] == -1 and any(
        c["kind"] == "user_correction" for c in result["reasons"]
    )
    assert client.get(root + "/accuracy").json()[0]["corrected"] == 1
    assert client.put(path, json={"value": 125}).is_success
    assert client.delete(path).is_success
    assert client.get(cell).json()[0]["value"] == 430
    assert client.delete(path).status_code == 409


def test_corrected_formula_survives_apply_and_rerun(client, db):
    t, _, b, _ = setup(client)
    before = run(client, db, t)
    row = db.scalar(select(Row.id).filter_by(table_id=t))
    url = f"/v1/tables/{t}/cells/{row}/{b['id']}"
    assert client.put(url + "/correction", json={"value": False}).is_success
    p = preview(client, t, 1)
    assert p["summary"]["after"] == 0
    assert client.post(f"/v1/scenarios/{p['id']}/apply", json={}).is_success
    after = run(client, db, t)
    assert after["skipped"] == 2
    assert client.get(url).json()[0]["value"] is False
    assert compare(client, t, b["id"], before["id"], after["id"]).json()["delta"] == -1


def test_correcting_a_fact_flags_the_answers_built_on_it(client, db):
    t, a, b, _ = setup(client)
    chained = client.post(
        f"/tables/{t}/reasoning", json={"name": "call", "formula": "fit == True"}
    )
    assert chained.is_success, chained.text
    c = chained.json()
    run(client, db, t)
    root = f"/v1/tables/{t}"

    def flagged():
        return client.get(root).json()["rows"][0]["outdated"]

    assert flagged() == []
    row = db.scalar(select(Row.id).filter_by(table_id=t))
    fact = f"{root}/cells/{row}/{a['id']}/correction"
    judgment = f"{root}/cells/{row}/{b['id']}/correction"
    assert client.put(fact, json={"value": 150}).is_success
    assert flagged() == [b["id"], c["id"]]

    # A person's own answer is never out of date.
    assert client.put(judgment, json={"value": True}).is_success
    assert b["id"] not in flagged()
    assert client.delete(judgment).is_success
    assert b["id"] in flagged()

    assert run(client, db, t)["failed"] == 0
    assert flagged() == []
    assert client.get(root).json()["rows"][0]["values"][str(b["id"])] is False
    assert client.delete(fact).is_success
    assert flagged() == [b["id"], c["id"]]
    # The run brings back earlier results, which must not look out of date.
    run(client, db, t)
    assert flagged() == []
    assert client.get(root).json()["rows"][0]["values"][str(b["id"])] is True


def test_user_supplied_first_answer(client, db):
    t, a, _b, _ = setup(client)
    row = db.scalar(select(Row.id).filter_by(table_id=t))
    cell = f"/v1/tables/{t}/cells/{row}/{a['id']}"
    path = cell + "/correction"
    assert client.put(path, json={"value": 150}).json()["change"]["original"] is None
    assert client.put(path, json={"value": 155}).json()["change"]["original"] is None
    assert preview(client, t, 100)["summary"]["after"] == 1
    assert client.delete(path).json()["value"] is None
    assert not any(r["current"] for r in client.get(cell).json())
    assert run(client, db, t)["done"] == 2
    assert client.get(cell).json()[0]["value"] == 430
