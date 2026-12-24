import pytest
from sqlalchemy import select
from test_memory import calls, sheet  # noqa: F401
from test_research import add, run
from test_workspaces import account

from shared.models import CellRun, CompanyFact, Evidence, Row, Run


def make(client, db):
    t = client.post(
        "/tables/import",
        json={
            "csv_text": "Id,Site,Count,Place\nA,https://www.acme.org/,7,\nB,ACME.ORG,9,London\nC,other.org,4,Paris\nD,,5,\nE,,6,\n",
            "mapping": {
                "Id": "id",
                "Site": "domain",
                "Count": "count",
                "Place": "location",
            },
            "row_key_field": "id",
        },
    ).json()["table_id"]
    ids = list(db.scalars(select(Row.id).filter_by(table_id=t).order_by(Row.id)))
    return t, f"/v1/tables/{t}/rows", ids


def test_preview_merge_and_stale_inputs(client, db):
    t, root, ids = make(client, db)
    assert add(client, t, source="input", input_field="count").is_success
    assert run(client, db, t)["done"] == 5
    assert client.patch(root + f"/{ids[1]}", json={"tags": ["East"]}).is_success
    common = {"field": "domain", "match": "domain"}
    assert client.get(root + "/duplicates", params=common).json() == [
        {"key": "acme.org", "row_ids": ids[:2]}
    ]
    body = {**common, "keep_id": ids[0], "row_ids": ids[:2]}

    def preview():
        res = client.post(root + "/merge/preview", json=body)
        assert res.is_success, res.text
        return res.json()

    p = preview()
    assert p["conflicts"]["count"] == [{"row_id": ids[1], "value": "9"}]
    assert len(p["discarded_cells"]) == 1
    assert p["inputs"]["location"] == "London" and p["inputs"]["id"] == "A"
    assert db.get(Row, ids[1])
    assert client.patch(
        root + f"/{ids[1]}", json={"inputs": {"location": "Rome"}}
    ).is_success
    assert (
        client.post(
            root + "/merge", json={**body, "approval": p["approval"]}
        ).status_code
        == 409
    )
    approved = preview()["approval"]
    assert client.post(root + "/merge", json={**body, "approval": approved}).json() == {
        "keep_id": ids[0],
        "deleted": 1,
    }
    rows = client.get(f"/v1/tables/{t}").json()["rows"]
    assert (
        len(rows) == 4
        and rows[0]["inputs"]["location"] == "Rome"
        and rows[0]["tags"] == ["East"]
    )
    assert rows[0]["inputs"]["count"] == "7"
    assert not db.scalar(select(CellRun.id).filter_by(row_id=ids[1]))
    assert db.scalar(select(CellRun.id).filter_by(row_id=ids[0]))
    assert not db.scalar(select(Evidence.id).filter_by(row_id=ids[1]))
    assert client.get(root + "/duplicates", params=common).json() == []


def test_merge_validation_and_keys(client, db):
    _, root, ids = make(client, db)
    path = root + f"/{ids[0]}"
    assert client.patch(path, json={"inputs": {"id": "B"}}).status_code == 409
    assert client.patch(path, json={"inputs": {"id": "X"}}).is_success
    assert db.get(Row, ids[0]).row_key == "X"
    for subset in [ids[3:], ids[1:3]]:
        body = {"field": "domain", "row_ids": subset, "keep_id": subset[0]}
        assert client.post(root + "/merge/preview", json=body).status_code == 409
    assert client.patch(path, json={"inputs": {"location": "  PaRis "}}).is_success
    assert client.get(root + "/duplicates?field=location").json() == [
        {"key": "paris", "row_ids": [ids[0], ids[2]]}
    ]
    assert (
        client.post(root + "/delete", json={"row_ids": [ids[0], ids[0]]}).status_code
        == 422
    )


@pytest.mark.usefixtures("calls")
def test_delete_rows_scope_and_memory(client, db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    _, alice = account(db, "alice")
    _, bob = account(db, "bob")
    client.headers.update(alice)
    t, _ = sheet(client, db)
    run(client, db, t)
    other, _, ids = make(client, db)
    rid = db.scalar(select(Row.id).filter_by(table_id=t))
    root = f"/v1/tables/{t}/rows"
    assert client.get(root + "/duplicates?field=domain", headers=bob).status_code == 404
    assert (
        client.post(root + "/delete", headers=bob, json={"row_ids": [rid]}).status_code
        == 404
    )
    assert (
        client.post(root + "/delete", json={"row_ids": [rid, ids[0]]}).status_code
        == 404
    )
    assert db.get(Row, rid) and db.get(Row, ids[0])
    assert client.post(root + "/delete", json={"row_ids": [rid]}).json() == {
        "deleted": 1
    }
    assert db.scalar(select(CompanyFact.id))
    assert db.get(Row, ids[0]).table_id == other
    assert run(client, db, sheet(client, db)[0])["memory_hits"] == 1


def test_stop_before_delete(client, db):
    t, root, ids = make(client, db)
    assert add(client, t, source="input", input_field="count").is_success
    run_id = client.post(
        f"/tables/{t}/runs", json={"budget": 0, "cell_budget": 0}
    ).json()["id"]
    request = {"row_ids": ids[:2]}
    assert client.post(root + "/delete", json=request).status_code == 409
    assert client.post(f"/runs/{run_id}/stop").is_success
    assert client.post(root + "/delete", json=request).json() == {"deleted": 2}
    assert db.get(Run, run_id).status == "invalidated"
    assert client.post(f"/runs/{run_id}/resume").status_code == 409
