from datetime import timedelta

import pytest
from sqlalchemy import func, select, update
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


def test_delete_one_version_is_scoped_and_removes_its_parts(client, db, hosted):  # noqa: F811
    _, owner = account(db, "alice")
    _, stranger = account(db, "bob")
    client.headers.update(owner)
    t, root, ids = make(client, db)
    for rid in ids[:2]:
        assert client.post(root + "/delete", json={"row_ids": [rid]}).is_success
    versions = client.get(base(t) + "/versions").json()
    vid = versions[0]["id"]
    url = base(t) + f"/versions/{vid}"
    assert client.delete(url, headers=stranger).status_code == 404
    assert client.delete(base(imported(client)) + f"/versions/{vid}").status_code == 404
    assert client.delete(url).status_code == 204
    assert client.delete(url).status_code == 404
    assert not db.scalar(select(VersionPart.version_id).filter_by(version_id=vid))
    assert client.post(url + "/restore", json={"name": "gone"}).status_code == 404
    assert client.get(base(t) + "/versions").json() == versions[1:]
    assert len(client.get(base(restore(client, t))).json()["rows"]) == 5
    assert len(client.get(base(t)).json()["rows"]) == 3


def test_permanent_deletion_removes_data_from_every_version(client, db):
    from test_research import add

    t, root, ids = make(client, db)
    add(client, t, source="input", input_field="count")
    assert run(client, db, t)["done"] == 5
    path = root + "/delete"
    for rid in [ids[4], ids[1]]:
        assert client.post(path, json={"row_ids": [rid]}).is_success
    versions = client.get(base(t) + "/versions").json()
    assert len(versions) == 2
    assert len(client.get(base(restore(client, t))).json()["rows"]) == 4
    # Erase a live row plus one already deleted with undo.
    erased = {ids[0], ids[1]}
    result = client.post(path, json={"row_ids": sorted(erased), "permanent": True})
    assert result.is_success, result.text
    assert client.get(base(t) + "/versions").json() == versions
    assert len(client.get(base(t)).json()["rows"]) == 2
    for payload in db.scalars(select(VersionPart.payload)):
        assert erased.isdisjoint(r["id"] for r in payload["rows"])
        for key in ("cells", "proof"):
            assert payload[key] and erased.isdisjoint(r["row_id"] for r in payload[key])
        assert "London" not in str(payload)
    for index, total in enumerate((2, 3)):
        other = restore(client, t, index)
        rows = client.get(base(other)).json()["rows"]
        assert len(rows) == total and all(
            r["inputs"]["id"] not in ("A", "B") for r in rows
        )
        assert run(client, db, other)["skipped"] == total


def test_permanent_removal_is_atomic_and_explicit(client, db, hosted):  # noqa: F811
    _, owner = account(db, "alice")
    _, other = account(db, "other")
    client.headers.update(owner)
    t, _, fit, _ = setup(client)
    rid = client.get(base(t)).json()["rows"][0]["id"]
    assert client.delete(
        base(t) + f"/columns/{fit['id']}", params={"confirm": "fit"}
    ).is_success
    url = base(t) + "/rows/delete"
    body = {"row_ids": [rid], "permanent": True}
    assert client.post(url, json=body, headers=other).status_code == 404
    assert client.post(url, json={**body, "permanent": "yes"}).status_code == 422
    assert (
        client.post(url, json={**body, "row_ids": [rid, rid + 999]}).status_code == 404
    )
    assert len(client.get(base(restore(client, t))).json()["rows"]) == 1
    assert client.post(url, json=body).is_success
    assert not db.scalar(select(VersionPart.version_id))
    assert client.get(base(restore(client, t))).json()["rows"] == []


def test_arriving_rows_never_push_out_what_people_can_undo(client, db, hosted):  # noqa: F811
    _, owner = account(db, "alice")
    client.headers.update(owner)
    t, root, ids = make(client, db)
    assert client.post(root + "/delete", json={"row_ids": ids[:1]}).is_success
    fields = client.get(base(t)).json()["fields"]
    key = client.get(base(t)).json()["key_field"]
    mapping = {"mapping": {field: field for field in fields}}
    link = client.put(base(t) + "/incoming", json=mapping, headers=owner).json()
    token = {"Authorization": "Bearer " + link["token"]}
    for post in range(KEEP + 2):
        data = [{key: f"{post}-{n}.example"} for n in range(100)]
        assert client.post(link["path"], json=data, headers=token).is_success
    # Only the state before the first of them is saved that day.
    versions = client.get(base(t) + "/versions").json()
    assert [v["reason"] for v in versions] == ["Received rows", "Deleted 1 rows"]
    assert len(client.get(base(restore(client, t))).json()["rows"]) == len(ids) - 1
    for _ in range(KEEP + 2):
        db.execute(
            update(TableVersion).values(
                created_at=TableVersion.created_at - timedelta(days=1)
            )
        )
        assert client.post(link["path"], json=data, headers=token).is_success
    reasons = [v["reason"] for v in client.get(base(t) + "/versions").json()]
    assert reasons == ["Received rows"] * KEEP + ["Deleted 1 rows"]


def test_only_an_owner_deletes_for_good(client, db, hosted):  # noqa: F811
    from shared.auth import issue_token
    from shared.models import Membership, User

    wid, owner = account(db, "alice")
    client.headers.update(owner)
    t, *_ = setup(client)
    rid = client.get(base(t)).json()["rows"][0]["id"]
    user = User(email="member@example.org")
    db.add(user)
    db.flush()
    db.add(Membership(workspace_id=wid, user_id=user.id, role="member"))
    db.flush()
    member = {"Authorization": "Bearer " + issue_token(db, wid, user.id, kind="session")}
    url = base(t) + "/rows/delete"
    for_good = {"row_ids": [rid], "permanent": True}
    assert client.post(url, json=for_good, headers=member).status_code == 403
    assert client.post(url, json={"row_ids": [rid]}, headers=member).is_success
    (version,) = client.get(base(t) + "/versions").json()
    url = base(t) + f"/versions/{version['id']}"
    assert client.delete(url, headers=member).status_code == 403
    assert client.delete(url).status_code == 204
    whole = f"/v1/tables/{t}?confirm=Imported table"
    assert client.delete(whole, headers=member).status_code == 403
    assert client.get(base(t), headers=member).is_success
    assert client.delete(whole).status_code == 204


def test_an_agent_never_deletes_for_good():
    from fastapi import HTTPException

    from api.auth import for_good

    for_good(None)  # Without sign-in, everyone is the owner.
    for_good(({"role": "owner"}, "access"))
    with pytest.raises(HTTPException):
        for_good(({"role": "owner"}, "mcp"))
