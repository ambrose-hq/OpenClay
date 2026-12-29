from sqlalchemy import select
from test_reasoning import setup
from test_research import run
from test_scenarios import preview

from shared.models import Row


def seeded(client, db, tags=("a",)):
    table, _, fit, _ = setup(client)
    row = db.scalar(select(Row).filter_by(table_id=table))
    row.segment_tags = list(tags)
    db.add(Row(table_id=table, row_key="other.org", inputs={"count": "430"}))
    db.flush()
    assert run(client, db, table)["done"] == 4
    return table, row.id, fit["id"]


def apply(client, draft, segment=None):
    url = f"/scenarios/{draft['id']}"
    result = client.post(url + "/apply", json={"segment": segment})
    assert result.is_success, result.text
    return url


def values(client, table, col):
    rows = client.get(f"/tables/{table}").json()["rows"]
    return [row["values"][str(col)] for row in rows]


def test_segment_survives_run_and_undo(client, db):
    t, row, col = seeded(client, db)
    url = apply(client, preview(client, t), "a")
    assert values(client, t, col) == [False, True]
    assert run(client, db, t)["skipped"] == 4
    assert values(client, t, col) == [False, True]
    history = client.get(f"/tables/{t}/cells/{row}/{col}").json()
    assert next(r for r in history if r["current"])["rule"] == "segment a"
    assert client.post(url + "/undo").is_success
    assert run(client, db, t)["skipped"] == 4
    assert values(client, t, col) == [True, True]


def test_recompute_and_replace_segment_rule(client, db):
    t, row, col = seeded(client, db)
    apply(client, preview(client, t), "a")
    assert client.patch(
        f"/tables/{t}/rows/{row}", json={"inputs": {"count": "450"}}
    ).is_success
    assert run(client, db, t)["done"] == 2
    assert values(client, t, col) == [False, True]
    history = client.get(f"/tables/{t}/cells/{row}/{col}").json()
    assert history[0]["rule"] == "segment a"
    url = apply(client, preview(client, t, 400), "a")
    assert values(client, t, col) == [True, True]
    assert client.post(url + "/undo").is_success
    run(client, db, t)
    assert values(client, t, col) == [False, True]


def test_conflicting_apply_names_rows_and_identical_rules_work(client, db):
    t, _, col = seeded(client, db, ("a", "b"))
    apply(client, preview(client, t), "a")
    draft = preview(client, t, 300)
    res = client.post(f"/scenarios/{draft['id']}/apply", json={"segment": "b"})
    assert res.status_code == 409 and "example.org" in res.text
    apply(client, preview(client, t), "b")
    assert run(client, db, t)["failed"] == 0
    assert values(client, t, col) == [False, True]


def test_later_tag_conflict_fails_only_affected_cell(client, db):
    t, row, col = seeded(client, db)
    other = db.scalar(select(Row).filter_by(table_id=t, row_key="other.org"))
    other.segment_tags = ["b"]
    db.flush()
    apply(client, preview(client, t), "a")
    apply(client, preview(client, t, 300), "b")
    assert client.patch(f"/tables/{t}/rows/{row}", json={"tags": ["a", "b"]}).is_success
    result = run(client, db, t)
    assert result["failed"] == 1 and result["skipped"] == 3
    assert result["conflicts"] == [
        {"row_id": row, "column_id": col, "reason": "conflicting segment rules"}
    ]
    assert result["failures"] == {"conflicting segment rules": 1}


def test_apply_all_discloses_and_removes_rules_and_undo_restores(client, db):
    t, _, col = seeded(client, db)
    apply(client, preview(client, t), "a")
    draft = preview(client, t, 300)
    assert draft["summary"]["before"] == 1
    assert draft["summary"]["replaced_segments"] == [{"segment": "a", "rows": 1}]
    url = apply(client, draft)
    assert preview(client, t)["summary"]["replaced_segments"] == []
    run(client, db, t)
    assert values(client, t, col) == [True, True]
    assert client.post(url + "/undo").is_success
    run(client, db, t)
    assert values(client, t, col) == [False, True]


def test_override_with_different_dependencies_and_parameters(client, db):
    t, row, col = seeded(client, db)
    path = f"/tables/{t}"
    assert client.post(
        path + "/research",
        json={
            "name": "size",
            "source": "input",
            "input_field": "count",
            "prompt": "Employee count",
        },
    ).is_success
    run(client, db, t)
    draft = client.post(
        path + "/simulate",
        json={
            "name": "alternate",
            "criterion": {
                "name": "fit",
                "formula": "size >= threshold",
                "params": {"threshold": 500},
            },
        },
    ).json()
    apply(client, draft, "a")
    assert run(client, db, t)["skipped"] == 6
    assert client.patch(
        f"{path}/rows/{row}", json={"inputs": {"count": "475"}}
    ).is_success
    assert run(client, db, t)["done"] == 3
    assert values(client, t, col) == [False, True]
    assert client.patch(f"{path}/rows/{row}", json={"tags": []}).is_success
    assert preview(client, t)["summary"]["before"] == 2
    assert run(client, db, t)["done"] == 1
    assert values(client, t, col) == [True, True]
