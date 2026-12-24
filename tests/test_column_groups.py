from sqlalchemy import select
from test_contacts import add as contacts
from test_reasoning import setup
from test_research import add, imported, run
from test_scenarios import preview
from test_segment_rules import apply, seeded, values
from test_workspaces import account

from shared.models import ColumnGroup, Row

ROOT = "/v1/column-groups"


def groups(table):
    return f"/v1/tables/{table}/column-groups"


def test_snapshot_with_dependencies_remaps_inputs_and_preserves_segments(client, db):
    source, _, fit = seeded(client, db)
    apply(client, preview(client, source), "a")
    add(client, source, name="exclude", source="input", input_field="count")
    saved = client.post(groups(source), json={"name": "Fit score", "column_ids": [fit]})
    assert saved.status_code == 201, saved.text
    group = saved.json()
    assert group == {
        "id": group["id"],
        "name": "Fit score",
        "fields": ["count"],
        "columns": ["employees", "fit"],
    }
    assert "example.org" not in str(db.get(ColumnGroup, group["id"]).recipe)
    target = client.post(
        "/tables/import",
        json={
            "csv_text": "Site,Size\nnew.org,430\nlarger.org,430\n",
            "mapping": {"Site": "domain", "Size": "staff"},
            "row_key_field": "domain",
        },
    ).json()["table_id"]
    db.scalar(
        select(Row).filter_by(table_id=target, row_key="new.org")
    ).segment_tags = ["a"]
    db.flush()
    path = groups(target) + "/" + str(group["id"])
    for bad in ({}, {"count": "missing"}, {"extra": "staff", "count": "staff"}):
        assert client.post(path, json={"mapping": bad}).status_code == 422
    body = {"mapping": {"count": "staff"}}
    installed = client.post(path, json=body)
    assert installed.status_code == 201, installed.text
    assert client.post(path, json=body).status_code == 409
    assert client.get(ROOT).json() == [group]
    assert client.delete(ROOT + "/" + str(group["id"])).status_code == 204
    assert client.get(ROOT).json() == []
    assert run(client, db, target)["done"] == 4
    assert values(client, target, installed.json()["columns"][1]["id"]) == [False, True]


def test_groups_are_scoped_and_names_unique(client, db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    _, owner = account(db, "owner")
    _, other = account(db, "other")
    client.headers.update(owner)
    t, a, *_ = setup(client)
    body = {"name": "Size", "column_ids": [a["id"]]}
    saved = client.post(groups(t), json=body).json()
    assert client.post(groups(t), json=body).status_code == 409
    client.headers.update(other)
    new, col, *_ = setup(client)
    assert client.post(groups(t), json=body).status_code == 404
    assert client.post(groups(new), json=body).status_code == 422
    assert client.get(ROOT).json() == []
    suffix = "/" + str(saved["id"])
    assert client.post(groups(new) + suffix, json={}).status_code == 404
    assert client.delete(ROOT + suffix).status_code == 404
    assert (
        client.post(groups(new), json={**body, "column_ids": [col["id"]]}).status_code
        == 201
    )


def test_contacts_and_default_mapping(client):
    source = imported(client)
    col = contacts(client, source, providers=["hunter"]).json()
    saved = client.post(
        groups(source), json={"name": "People", "column_ids": [col["id"]]}
    )
    assert saved.status_code == 201, saved.text
    target = imported(client)
    path = groups(target) + "/" + str(saved.json()["id"])
    assert client.post(path, json={}).status_code == 201
    assert (
        client.get(f"/v1/tables/{target}/recipe").text
        == client.get(f"/v1/tables/{source}/recipe").text
    )


def test_group_rejects_http_even_as_dependency(client):
    from test_http_column import add as http

    source = imported(client)
    assert http(client, source).status_code == 201
    formula = client.post(
        f"/v1/tables/{source}/reasoning",
        json={"name": "large", "formula": "staff > 100"},
    ).json()
    result = client.post(
        groups(source), json={"name": "External", "column_ids": [formula["id"]]}
    )
    assert result.status_code == 422
    assert client.get(ROOT).json() == []
