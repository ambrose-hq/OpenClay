import json

from sqlalchemy import select, text
from test_reasoning import setup
from test_research import add, imported, run
from test_workspaces import account

from shared.models import Job, Row, TableView, Workspace


def test_unbounded_view_over_postgres_parameter_limit(client, db):
    t, *_ = setup(client)
    db.execute(
        text("""
        INSERT INTO rows (table_id, row_key, inputs, segment_tags)
        SELECT :table_id, i::text,
            jsonb_build_object('domain', i::text || '.org', 'count', ' '), '[]'::jsonb
        FROM generate_series(1, 70000) AS i
    """),
        {"table_id": t},
    )
    db.commit()
    query = {"filters": [{"field": "domain", "op": "contains", "value": ".org"}]}
    item = client.post(
        f"/v1/tables/{t}/views", json={"name": "All", "query": query}
    ).json()
    response = client.get(f"/tables/{t}", params={"view_id": item["id"]})
    assert len(response.json()["rows"]) == 70001
    query = {"filters": [{"field": "count", "op": "ne", "value": "100"}]}
    assert (
        len(
            client.get(f"/tables/{t}", params={"query": json.dumps(query)}).json()[
                "rows"
            ]
        )
        == 1
    )


def test_view_order_precedes_paging(client, db):
    t, fact, fit, _ = setup(client)
    for n in ["8", "50", "100"]:
        db.add(Row(table_id=t, row_key=n, inputs={"domain": n + ".org", "count": n}))
    db.commit()
    run(client, db, t)
    path = f"/v1/tables/{t}"
    query = {
        "filters": [
            {"field": "domain", "op": "contains", "value": ".ORG"},
            {"column_id": fact["id"], "op": "gte", "value": 50},
        ],
        "sort": [{"column_id": fact["id"]}],
    }
    page = client.get(path, params={"query": json.dumps(query), "limit": 2})
    assert [r["inputs"]["count"] for r in page.json()["rows"]] == ["50", "100"]
    assert page.headers["X-Next-Offset"] == "2"
    item = client.post(path + "/views", json={"name": "Bigger", "query": query}).json()
    params = {"view_id": item["id"], "offset": 2}
    assert client.get(path, params=params).json()["rows"][0]["inputs"]["count"] == "430"
    assert client.get(path + "/views").json() == [item]
    new = {
        "name": "Small",
        "query": {
            "filters": [{"column_id": fit["id"], "op": "eq", "value": False}],
            "sort": [{"field": "count", "numeric": True, "direction": "desc"}],
        },
    }
    assert client.put(path + "/views/" + str(item["id"]), json=new).is_success
    assert [
        r["inputs"]["count"]
        for r in client.get(path, params={"view_id": item["id"]}).json()["rows"]
    ] == ["100", "50", "8"]
    assert client.delete(path + "/views/" + str(item["id"])).status_code == 204
    assert client.get(path, params=params).status_code == 404


def test_filter_states(client, db, monkeypatch):
    db.get(Workspace, 1).test_mode = True
    db.commit()
    monkeypatch.setattr(
        "worker.research.check_quote", lambda *a, **k: {"flagged": True}
    )
    t = imported(client)
    cid = add(client, t, checker=True).json()["id"]
    path = f"/v1/tables/{t}"

    def rows(op):
        query = {"filters": [{"column_id": cid, "op": op}]}
        return client.get(path, params={"query": json.dumps(query)}).json()["rows"]

    assert rows("blank") and not rows("filled") and not rows("proven")
    run(client, db, t)
    assert rows("weak") and rows("filled") and not rows("failed") and not rows("proven")
    db.scalar(select(Job).filter_by(column_id=cid)).status = "failed"
    db.commit()
    assert rows("failed")
    rid = rows("weak")[0]["id"]
    assert client.put(
        f"{path}/cells/{rid}/{cid}/correction", json={"value": 22}
    ).is_success
    assert not rows("weak") and not rows("failed") and rows("proven")


def test_view_scope_and_validation(client, db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    _, alice = account(db, "alice")
    _, bob = account(db, "bob")
    client.headers.update(alice)
    t, *_ = setup(client)
    other, fact, *_ = setup(client)
    path = f"/v1/tables/{t}/views"
    body = {"name": "Saved", "query": {}}
    vid = client.post(path, json=body).json()["id"]
    assert client.post(path, json=body).status_code == 409
    assert client.get(path, headers=bob).status_code == 404
    assert client.delete(f"{path}/{vid}", headers=bob).status_code == 404
    assert client.get(f"/v1/tables/{other}?view_id={vid}").status_code == 404
    for target in [{"column_id": fact["id"]}, {"field": "missing"}, {}]:
        assert (
            client.post(
                path, json={"name": "Bad", "query": {"sort": [target]}}
            ).status_code
            == 422
        )
    assert client.delete(
        f"/v1/tables/{t}", params={"confirm": "Imported table"}
    ).is_success
    assert not db.scalar(select(TableView))


def test_export_matches_grid(client, db):
    import csv

    t, fact, *_ = setup(client)
    for n in ["8", "100", "50"]:
        db.add(Row(table_id=t, row_key=n, inputs={"domain": n + ".org", "count": n}))
    db.commit()
    run(client, db, t)
    path = f"/v1/tables/{t}"
    query = {
        "filters": [{"column_id": fact["id"], "op": "gte", "value": 50}],
        "sort": [{"column_id": fact["id"]}],
    }
    saved = client.post(path + "/views", json={"name": "large", "query": query}).json()[
        "id"
    ]
    for params in [{"view_id": saved}, {"query": json.dumps(query)}]:
        exported = client.get(path + "/export", params=params)
        assert exported.is_success, exported.text
        assert [row["count"] for row in csv.DictReader(exported.text.splitlines())] == [
            "50",
            "100",
            "430",
        ]
    for params in [
        {"view_id": saved, "query": "{}"},
        {"view_id": 999999},
        {"query": "x"},
        {"query": json.dumps({"sort": [{"field": "unknown"}]})},
    ]:
        assert (
            client.get(path + "/export", params=params).status_code
            == client.get(path, params=params).status_code
            != 200
        )
