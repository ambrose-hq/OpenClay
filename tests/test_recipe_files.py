import pytest
import yaml
from sqlalchemy import func, select
from test_research import imported, run
from test_scenarios import preview
from test_segment_rules import apply, seeded, values
from test_workspaces import account

from shared.models import Row, Run, Workspace


def path(t):
    return f"/v1/tables/{t}/recipe"


def test_starters_install_without_spending(client, db, monkeypatch):
    db.get(Workspace, 1).test_mode = True
    db.commit()
    monkeypatch.delenv("OPENCLAY_PRICES", raising=False)
    library = client.get("/v1/recipes")
    assert library.is_success and 5 <= len(library.json()) <= 10
    for item in library.json():
        t = imported(client)
        before = db.scalar(select(func.count()).select_from(Run))
        result = client.post(path(t), json={"yaml_text": item["yaml_text"]})
        assert result.status_code == 201, result.text
        assert db.scalar(select(func.count()).select_from(Run)) == before
        report = run(client, db, t)
        assert report["done"] == report["total"] and float(report["spent"]) == 0, item[
            "name"
        ]


def test_recipe_round_trip_keeps_segment_rules_without_rows(client, db):
    t, _, _ = seeded(client, db)
    apply(client, preview(client, t), "a")
    saved = client.get(path(t))
    assert "yaml" in saved.headers["content-type"] and "example.org" not in saved.text
    new = imported(client)
    db.scalar(select(Row).filter_by(table_id=new)).segment_tags = ["a"]
    db.flush()
    response = client.post(path(new), json={"yaml_text": saved.text})
    assert response.is_success, response.text
    assert yaml.safe_load(client.get(path(new)).text) == yaml.safe_load(saved.text)
    run(client, db, new)
    assert values(client, new, response.json()["columns"][1]["id"]) == [False]
    assert client.post(path(new), json={"yaml_text": saved.text}).status_code == 409


@pytest.mark.parametrize(
    "raw",
    [
        "!!python/object:unknown {}",
        "version: 1\nversion: 1\ncolumns: []",
        "a: &a [*a]",
        "version: 1\ncolumns: [{definition: {name: x, formula: y}}, {definition: {name: y, formula: x}}]",
    ],
)
def test_invalid_yaml_is_atomic(client, raw):
    t = imported(client)
    assert client.post(path(t), json={"yaml_text": raw}).status_code == 422
    assert client.get(f"/tables/{t}").json()["columns"] == []


def test_recipe_isolation(client, db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    _, a = account(db, "a")
    _, b = account(db, "b")
    client.headers.update(a)
    t = imported(client)
    assert client.get(path(t), headers=b).status_code == 404
    assert (
        client.post(path(t), headers=b, json={"yaml_text": "version: 1"}).status_code
        == 404
    )
