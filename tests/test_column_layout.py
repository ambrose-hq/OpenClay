import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import DBAPIError
from test_memory import calls, sheet  # noqa: F401
from test_reasoning import setup
from test_research import run
from test_workspaces import account

from shared.models import (
    CellRun,
    CellRunEvidence,
    Column,
    CompanyFact,
    Evidence,
    RecipeVersion,
)


def test_layout_and_formula_rename(client, db):
    table, fact, fit, _ = setup(client)
    run(client, db, table)
    path = f"/v1/tables/{table}"
    column = path + f"/columns/{fact['id']}"
    assert client.patch(column, json={"name": "fit"}).status_code == 409
    assert client.patch(
        column, json={"name": "staff", "position": 1, "hidden": True}
    ).is_success
    cols = client.get(path).json()["columns"]
    assert [c["name"] for c in cols] == ["fit", "staff"] and cols[1]["hidden"]
    assert client.get(path + "/export").text.splitlines()[0].endswith("fit,staff")
    rule = db.get(Column, fit["id"])
    spec = db.scalar(
        select(RecipeVersion.spec).filter_by(content_hash=rule.recipe_version_hash)
    )
    assert spec["depends_on"] == ["staff"] and "staff" in spec["formula"]
    replay = run(client, db, table)
    assert replay["skipped"] == 1 and replay["done"] == 1
    assert client.patch(column, json={"hidden": False}).json()["hidden"] is False


def test_dependencies_and_delete(client, db):
    table, fact, fit, _ = setup(client)
    run(client, db, table)
    base = f"/v1/tables/{table}"
    column = base + f"/columns/{fact['id']}"
    result = base + f"/columns/{fit['id']}"
    assert client.get(column + "/dependencies").json()["columns"] == ["fit"]
    assert "fit" in client.delete(column + "?confirm=employees").json()["message"]
    view = client.post(
        base + "/views",
        json={"name": "Review", "query": {"sort": [{"column_id": fit["id"]}]}},
    ).json()
    assert client.get(result + "/dependencies").json()["views"] == ["Review"]
    assert client.delete(result + "?confirm=fit").status_code == 409
    assert client.delete(base + f"/views/{view['id']}").is_success
    assert client.delete(result + "?confirm=wrong").status_code == 409
    assert client.delete(result + "?confirm=fit").status_code == 204
    assert db.scalar(select(Evidence.id)) and db.scalar(
        select(CellRunEvidence.cell_run_id)
    )
    assert client.delete(column + "?confirm=employees").status_code == 204
    assert not db.scalar(select(Evidence.id)) and not db.scalar(select(CellRun.id))


@pytest.mark.usefixtures("calls")
def test_delete_keeps_memory_and_scopes_history(client, db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    _, alice = account(db, "alice")
    _, bob = account(db, "bob")
    client.headers.update(alice)
    t, path = sheet(client, db)
    run(client, db, t)
    other, _ = sheet(client, db)
    run(client, db, other)
    url = f"/v1/tables/{t}/columns/" + path.split("/")[-1]
    assert client.patch(url, headers=bob, json={"hidden": True}).status_code == 404
    assert client.delete(url + "?confirm=employees", headers=bob).status_code == 404
    assert client.delete(url + "?confirm=employees").status_code == 204
    assert db.scalar(select(CompanyFact.id))
    assert db.scalar(select(CellRun.id).filter_by(table_id=other))
    with pytest.raises(DBAPIError), db.begin_nested():
        db.execute(delete(CellRunEvidence))
    assert run(client, db, sheet(client, db)[0])["memory_hits"] == 1
