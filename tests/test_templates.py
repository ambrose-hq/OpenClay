from sqlalchemy import func, select
from test_research import imported, run
from test_workspaces import account

from shared.models import Run, Workspace

LIST = "/v1/templates"


def add(client, table, template, **body):
    return client.post(f"/v1/tables/{table}/templates/{template}", json=body)


def columns(client, table):
    return client.get(f"/v1/tables/{table}/columns").json()


def test_every_template_says_what_it_adds_and_runs(client, db, monkeypatch):
    db.get(Workspace, 1).test_mode = True
    db.commit()
    monkeypatch.delenv("OPENCLAY_PRICES", raising=False)
    found = client.get(LIST).json()
    assert len(found) >= 20
    names = [c["name"] for t in found for c in t["columns"]]
    assert len(set(names)) == len(names), "two templates must fit in one table"
    groups = [t["group"] for t in found]
    assert groups == sorted(groups, key=groups.index), "a group stays together"
    for t in found:
        assert t["title"] and t["about"] and t["fields"] == ["domain"], t["id"]
        # A template needs only keys that people can add on the Keys page.
        for column in t["columns"]:
            used = column["definition"].get("waterfall", [column["source"]])
            assert not {"apollo", "hunter", "contacts"} & set(used), t["id"]
        table = imported(client)
        runs = db.scalar(select(func.count()).select_from(Run))
        added = add(client, table, t["id"])
        assert added.status_code == 201, added.text
        shown = columns(client, table)
        assert [(c["name"], c["source"]) for c in shown] == [
            (c["name"], c["source"]) for c in t["columns"]
        ]
        assert db.scalar(select(func.count()).select_from(Run)) == runs
        report = run(client, db, table)
        assert report["done"] == report["total"], t["id"]


def test_a_template_reads_the_field_that_is_chosen(client):
    table = client.post(
        "/tables/import",
        json={
            "csv_text": "Site,Size\nnew.org,430\n",
            "mapping": {"Site": "website", "Size": "staff"},
            "row_key_field": "website",
        },
    ).json()["table_id"]
    for wrong in ({}, {"domain": "missing"}, {"domain": "website", "more": "staff"}):
        assert add(client, table, "crm", mapping=wrong).status_code == 422
    assert columns(client, table) == []
    body = {"mapping": {"domain": "website"}}
    assert add(client, table, "crm", **body).status_code == 201
    [column] = columns(client, table)
    assert column["definition"]["input_field"] == "website"
    assert add(client, table, "crm", **body).status_code == 409


def test_the_ai_instruction_can_be_reworded_first(client):
    table = imported(client)
    text = "We sell shoes. Score this company: {{company_summary}}"
    for wrong in (
        {"fit_score": " "},
        {"fit_score": "Score {{nothing}}"},
        {"good_fit": text},
        {"unknown": text},
    ):
        assert add(client, table, "fit-score", instructions=wrong).status_code == 422
    assert add(client, table, "fit-score", instructions={"fit_score": text}).is_success
    shown = columns(client, table)
    assert shown[1]["definition"]["instruction"] == text
    # The next person still gets the words in the file.
    [saved] = [t for t in client.get(LIST).json() if t["id"] == "fit-score"]
    assert "shoes" not in str(saved)
    other = imported(client)
    add(client, other, "fit-score")
    assert "shoes" not in str(columns(client, other))


def test_templates_stay_inside_the_workspace(client, db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    _, a = account(db, "a")
    _, b = account(db, "b")
    table = client.post(
        "/tables/import",
        headers=a,
        json={
            "csv_text": "domain\nnew.org\n",
            "mapping": {"domain": "domain"},
            "row_key_field": "domain",
        },
    ).json()["table_id"]
    path = f"/v1/tables/{table}/templates/"
    assert client.get(LIST).status_code == 401
    assert client.post(path + "crm", headers=b, json={}).status_code == 404
    assert client.post(path + "missing", headers=a, json={}).status_code == 404
    assert client.post(path + "crm", headers=a, json={}).status_code == 201


def test_the_leaders_template_shows_each_answer_once(client):
    table = imported(client)
    assert add(client, table, "founders").is_success
    shown = {c["name"]: c["hidden"] for c in columns(client, table)}
    assert shown == {"company_leaders": True, "founders": False, "chief_executive": False}
    # A saved file keeps it, so the same columns look the same in another table.
    text = client.get(f"/v1/tables/{table}/recipe").text
    other = imported(client)
    res = client.post(f"/v1/tables/{other}/recipe", json={"yaml_text": text})
    assert res.is_success, res.text
    assert {c["name"]: c["hidden"] for c in columns(client, other)} == shown
