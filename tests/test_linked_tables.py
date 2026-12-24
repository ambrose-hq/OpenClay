from decimal import Decimal

from sqlalchemy import select
from test_contacts import add as contacts
from test_research import add, imported, run
from test_workspaces import account, hosted  # noqa: F401

from shared.models import CellRun, Row


def lookup(client, table, source, **kw):
    return client.post(
        f"/v1/tables/{table}/lookups",
        json={
            "name": "staff",
            "local_field": "domain",
            "source_table_id": source,
            "match_field": "domain",
            "value_field": "employees",
            **kw,
        },
    )


def test_lookup_keeps_proof_and_recomputes(client, db):
    source, table = imported(client), imported(client)
    add(client, source, source="input", input_field="count")
    run(client, db, source)
    proof = db.scalar(select(CellRun)).evidence_ids
    result = lookup(client, table, source)
    assert result.status_code == 201, result.text
    col = result.json()["id"]
    assert lookup(client, source, table, value_field="staff").status_code == 422
    assert lookup(client, table, table, value_field="staff").status_code == 422
    assert (
        client.post(f"/tables/{table}/runs/estimate", json={}).json()["estimated_cost"]
        == "0"
    )
    state = run(client, db, table)
    assert state["done"] == 1 and Decimal(state["spent"]) == 0, state
    cell = db.scalar(select(CellRun).filter_by(table_id=table))
    assert cell.value == 430 and cell.change["lookup"]["source_evidence_ids"] == proof
    assert cell.evidence_ids and cell.evidence_ids != proof
    assert run(client, db, table)["skipped"] == 1

    def row():
        return client.get(f"/tables/{table}").json()["rows"][0]

    assert row()["outdated"] == []
    rid = db.scalar(select(Row.id).filter_by(table_id=source))
    assert client.patch(
        f"/tables/{source}/rows/{rid}", json={"inputs": {"count": "100"}}
    ).is_success
    run(client, db, source)
    assert row()["outdated"] == [col]
    run(client, db, table)
    assert row()["values"][str(col)] == 100
    name = client.get(f"/tables/{source}").json()["name"]
    assert client.delete(f"/tables/{source}", params={"confirm": name}).is_success
    assert row()["outdated"] == [col]
    run(client, db, table)
    assert row()["values"].get(str(col)) is None


def test_send_contacts_count_and_first(client, db):
    source = imported(client)
    col = contacts(client, source, providers=["hunter"]).json()
    rid = db.scalar(select(Row.id).filter_by(table_id=source))
    db.add(
        CellRun(
            table_id=source,
            column_id=col["id"],
            row_id=rid,
            input_hash="a" * 64,
            recipe_version_hash=col["version"],
            mode="refresh",
            cost=0,
            value=[
                {"email": "b@example.org"},
                {"email": "a@example.org"},
                {"email": "a@example.org"},
                {},
            ],
        )
    )
    db.commit()
    path = f"/v1/tables/{source}/send"
    opts = {
        "column_id": col["id"],
        "item_fields": {"email": "email"},
        "parent_fields": {"domain": "company"},
    }
    sent = client.post(
        path, json={**opts, "new_table_name": "People", "row_key_field": "email"}
    )
    assert sent.is_success, sent.text
    people = sent.json()["table_id"]
    assert sent.json() == {
        "table_id": people,
        "inserted": 2,
        "duplicates": 1,
        "invalid": 1,
    }
    assert (
        client.post(path, json={**opts, "target_table_id": people}).json()["duplicates"]
        == 3
    )
    for mode in ("count", "first"):
        result = lookup(
            client,
            source,
            people,
            name="contacts_" + mode,
            mode=mode,
            match_field="company",
            value_field="email" if mode == "first" else None,
        )
        assert result.is_success, result.text
    from test_memory import execute

    ids = client.get(f"/tables/{source}").json()["columns"]
    assert (
        execute(
            client,
            db,
            source,
            column_ids=[c["id"] for c in ids if c["name"] != "sales"],
        )["done"]
        == 2
    )
    vals = client.get(f"/tables/{source}").json()["rows"][0]["values"].values()
    assert 2 in vals and "b@example.org" in vals
    name = client.get(f"/tables/{source}").json()["name"]
    assert client.delete(f"/tables/{source}", params={"confirm": name}).is_success
    assert len(client.get(f"/tables/{people}").json()["rows"]) == 2


def test_cannot_link_another_workspace(client, db, hosted):  # noqa: F811
    _, alice = account(db, "alice")
    _, bob = account(db, "bob")
    client.headers.update(alice)
    source = imported(client)
    col = contacts(client, source, providers=["hunter"]).json()
    client.headers.update(bob)
    target = imported(client)
    assert lookup(client, target, source, value_field="count").status_code == 404
    client.headers.update(alice)
    assert (
        client.post(
            f"/v1/tables/{source}/send",
            json={
                "column_id": col["id"],
                "item_fields": {"email": "domain"},
                "target_table_id": target,
            },
        ).status_code
        == 404
    )


def test_match_on_an_answer_and_read_an_input(client, db):
    source, target = imported(client), imported(client)
    for t in (source, target):
        add(client, t, source="input", input_field="count")
        run(client, db, t)
    result = lookup(
        client,
        target,
        source,
        local_field="employees",
        match_field="employees",
        value_field="domain",
    )
    assert result.is_success, result.text
    assert run(client, db, target)["done"] == 1
    answer = db.scalar(select(CellRun).filter_by(column_id=result.json()["id"]))
    assert answer.value == "example.org" and len(answer.evidence_ids) == 2
    assert run(client, db, target)["skipped"] == 2


def test_match_and_value_columns_cannot_be_deleted_until_lookups_are_removed(client):
    source, target = imported(client), imported(client)
    fact = add(client, source, source="input", input_field="count").json()
    value = lookup(client, target, source).json()
    match = lookup(
        client,
        target,
        source,
        name="matches",
        local_field="count",
        match_field="employees",
        mode="count",
        value_field=None,
    ).json()
    path = f"/v1/tables/{source}/columns/{fact['id']}"
    other = f"/v1/tables/{target}/columns"
    # Use the stable ID even after a rename.
    assert client.patch(path, json={"name": "staff_count"}).is_success
    for remaining in [[value, match], [match]]:
        refs = client.get(path + "/dependencies").json()["lookups"]
        assert refs == [
            {
                "table_id": target,
                "table_name": "Imported table",
                "column_id": c["id"],
                "column_name": c["name"],
            }
            for c in remaining
        ]
        response = client.delete(path, params={"confirm": "staff_count"})
        assert response.status_code == 409
        current = remaining[0]
        assert f"Imported table.{current['name']}" in response.json()["message"]
        assert client.delete(
            f"{other}/{current['id']}", params={"confirm": current["name"]}
        ).is_success
    assert client.delete(path, params={"confirm": "staff_count"}).status_code == 204
