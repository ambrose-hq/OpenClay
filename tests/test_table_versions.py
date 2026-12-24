from sqlalchemy import func, select
from test_incoming import receive
from test_linked_tables import lookup
from test_reasoning import setup
from test_research import imported, run
from test_rows import make
from test_schedule import OPTIONS
from test_web_answers import ask, cells, web  # noqa: F401
from test_workspaces import account, hosted  # noqa: F401

from api.versions import KEEP
from shared.models import (
    Evidence,
    Job,
    Run,
    Schedule,
    SheetLink,
    Table,
    TableVersion,
    VersionPart,
)


def base(t):
    return f"/v1/tables/{t}"


def copy(client, t, **kw):
    response = client.post(base(t) + "/copy", json={"name": "Copy", **kw})
    assert response.status_code == 201, response.text
    return response.json()["table_id"]


def restore(client, t, index=0):
    versions = base(t) + "/versions"
    v = client.get(versions).json()[index]
    response = client.post(f"{versions}/{v['id']}/restore", json={"name": "Restored"})
    assert response.status_code == 201, response.text
    return response.json()["table_id"]


def test_copies_never_queue_or_share_private_settings(client, db, hosted):  # noqa: F811
    _, owner = account(db, "owner")
    client.headers.update(owner)
    t, fact, _, _ = setup(client)
    run(client, db, t)
    receive(client, t)
    assert client.post(base(t) + "/sheet-link").is_success
    assert client.put(base(t) + "/schedule", json=OPTIONS).is_success
    assert client.put(
        base(t) + "/auto-run",
        json={"column_ids": [fact["id"]], "cell_budget": 1, "daily_budget": 2},
    ).is_success
    jobs = db.scalar(select(func.count()).select_from(Job))
    empty = copy(client, t)
    assert client.get(base(empty)).json()["rows"] == []
    basic = copy(client, t, include_rows=True)
    assert client.get(base(basic)).json()["rows"][0]["values"] == {}
    complete = copy(client, t, include_rows=True, include_answers=True)
    result = client.get(base(complete)).json()
    assert set(result["rows"][0]["values"].values()) == {430, True}
    assert result["run"] is None
    assert db.scalar(select(func.count()).select_from(Job)) == jobs
    for tid in (empty, basic, complete):
        table = db.get(Table, tid)
        assert table.auto_settings is table.incoming_hash is None
        assert not db.get(Schedule, tid) and not db.get(SheetLink, tid)
        assert not db.scalar(select(Run).filter_by(table_id=tid, status="running"))
    assert run(client, db, complete)["skipped"] == 2


def test_restore_deleted_column_with_proof_and_workspace_boundary(client, db, hosted):  # noqa: F811
    _, owner = account(db, "alice")
    _, bob = account(db, "bob")
    client.headers.update(owner)
    t, fact, fit, _ = setup(client)
    run(client, db, t)
    for col in (fit, fact):
        assert client.delete(
            base(t) + f"/columns/{col['id']}", params={"confirm": col["name"]}
        ).is_success
    versions = client.get(base(t) + "/versions").json()
    assert len(versions) == 2 and versions[0]["actor"] == "alice@example.org"
    assert "employees" in versions[0]["reason"] and versions[0]["created_at"]
    assert not db.scalar(select(Evidence.id).filter_by(table_id=t))
    for suffix in ("/copy", f"/versions/{versions[0]['id']}/restore"):
        assert (
            client.post(base(t) + suffix, json={"name": "No"}, headers=bob).status_code
            == 404
        )
    assert client.get(base(t) + "/versions", headers=bob).status_code == 404
    restored = restore(client, t, 1)
    assert not client.get(base(t)).json()["columns"]
    grid = client.get(base(restored)).json()
    assert grid["run"] is None and len(grid["columns"]) == 2
    rid = grid["rows"][0]["id"]
    for c in grid["columns"]:
        h = client.get(base(restored) + f"/cells/{rid}/{c['id']}").json()[0]
        assert h["evidence"][0]["quote"] == "430" and not float(h["cost"])
    assert client.delete(base(t), params={"confirm": "Imported table"}).is_success
    assert not db.scalar(select(TableVersion.id)) and not db.scalar(
        select(VersionPart.version_id)
    )
    assert run(client, db, restored)["skipped"] == 2


def test_recipe_capture_before_edit_and_retention(client, db):
    t, _, fit, body = setup(client)
    run(client, db, t)
    url = base(t) + f"/columns/{fit['id']}"
    for i in range(KEEP + 2):
        assert client.put(
            url, json={**body, "params": {"threshold": 500 + i}}
        ).is_success
        if not i:
            other = restore(client, t)
            assert run(client, db, other)["skipped"] == 2
    assert len(client.get(base(t) + "/versions").json()) == KEEP
    assert db.scalar(select(func.count()).select_from(VersionPart)) == KEEP


def test_merge_row_delete_and_large_import(client, db):
    t, path, ids = make(client, db)
    body = {"field": "domain", "match": "domain", "keep_id": ids[0], "row_ids": ids[:2]}
    preview = client.post(path + "/merge/preview", json=body).json()
    assert client.post(
        path + "/merge", json={**body, "approval": preview["approval"]}
    ).is_success
    restored = restore(client, t)
    rows = client.get(base(restored)).json()["rows"]
    assert len(rows) == 5 and not rows[0]["inputs"]["location"]
    assert client.post(path + "/delete", json={"row_ids": ids[2:]}).is_success
    assert len(client.get(base(restore(client, t))).json()["rows"]) == 4
    other = imported(client)
    res = client.post(
        base(other) + "/import",
        json={
            "csv_text": "site,count\n" + "".join(f"{i}.org,{i}\n" for i in range(110)),
            "mapping": {"site": "domain", "count": "count"},
            "row_key_field": "domain",
        },
    )
    assert res.is_success, res.text
    assert len(client.get(base(restore(client, other))).json()["rows"]) == 1


def test_copied_web_answers_keep_separate_proof(client, db, web):  # noqa: F811
    t = imported(client)
    assert ask(client, t).is_success
    assert run(client, db, t)["done"] == 3
    other = copy(client, t, include_rows=True, include_answers=True)
    assert cells(client, other) == cells(client, t)
    assert run(client, db, other)["skipped"] == 3
    assert len(web.searches) == 1
    grid = client.get(base(other)).json()
    for c in grid["columns"]:
        history = client.get(
            base(other) + f"/cells/{grid['rows'][0]['id']}/{c['id']}"
        ).json()
        assert len(history[0]["evidence"]) == (2 if c["name"] == "about" else 1)


def test_copy_preserves_lookup_and_saved_condition(client, db):
    source, _, _, _ = setup(client)
    target, _, _, _ = setup(client)
    run(client, db, source)
    item = lookup(
        client,
        target,
        source,
        local_field="employees",
        match_field="employees",
        value_field="domain",
    )
    assert item.is_success, item.text
    assert client.patch(
        base(target) + f"/columns/{item.json()['id']}", json={"run_if": "{{fit}}"}
    ).is_success
    assert run(client, db, target)["done"] == 3
    other = copy(client, target, include_rows=True, include_answers=True)
    assert client.get(base(other) + "/columns").json()[-1]["run_if"] == "{{fit}}"
    assert not client.get(base(other)).json()["rows"][0]["outdated"]
    assert run(client, db, other)["skipped"] == 3
