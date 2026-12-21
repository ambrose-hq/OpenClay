import pytest
from sqlalchemy import select
from test_reasoning import setup
from test_research import run
from test_scenarios import preview
from test_segment_rules import apply, seeded
from test_workspaces import account

from shared.models import CellRun, Row, Run
from shared.providers import Providers


def compare(client, t, column, before, after, **options):
    return client.post(
        f"/v1/tables/{t}/blame",
        json={
            "column_id": column,
            "before_run_id": before,
            "after_run_id": after,
            **options,
        },
    )


def test_minimize_confirms_interacting_changes():
    from shared.blame import minimize

    candidates = list("abcdefgh")
    assert set(minimize(candidates, lambda selected: {"b", "f"} <= set(selected))) == {
        "b",
        "f",
    }
    assert minimize(candidates, lambda _: True) == []
    with pytest.raises(ValueError):
        minimize(candidates, lambda _: False)


def test_snapshot_parameter_blame_survives_further_edits(client, db, monkeypatch):
    t, _, fit, recipe = setup(client)
    before = run(client, db, t)["id"]

    def change(n):
        result = client.put(
            f"/tables/{t}/columns/{fit['id']}",
            json={**recipe, "params": {"threshold": n, "irrelevant": 99}},
        )
        assert result.is_success
        return run(client, db, t)["id"]

    after = change(500)
    reverted = change(100)
    monkeypatch.setattr(Providers, "chat", lambda *_: pytest.fail("no paid replay"))
    query = select(CellRun.id).order_by(CellRun.id)
    original = db.scalars(query).all()
    result = compare(client, t, fit["id"], before, after)
    assert result.is_success, result.text
    report = result.json()
    assert (
        report["confirmed"] and report["delta"] == -1 and report["rows_compared"] == 1
    )
    (change,) = report["changes"]
    assert (
        change["field"] == "params.threshold"
        and change["before"] == 200
        and change["after"] == 500
    )
    identical = compare(client, t, fit["id"], before, reverted).json()
    assert identical["changes"] == [] and identical["delta"] == 0
    assert db.scalars(query).all() == original


def test_segment_blame_tracks_skipped_cells(client, db):
    t, row, col = seeded(client, db)
    before = run(client, db, t)["id"]
    apply(client, preview(client, t), "a")
    after = run(client, db, t)
    assert after["skipped"] == 4
    report = compare(client, t, col, before, after["id"]).json()
    assert report["rows_compared"] == 2 and report["delta"] == -1
    assert report["sample_row_ids"] == [row]
    assert all(change["segment"] == "a" for change in report["changes"])


def test_fill_rate_does_not_count_stale_results(client, db, monkeypatch):
    from shared.provider_runtime import Result

    t, source, *_ = setup(client)
    before = run(client, db, t)["id"]
    monkeypatch.setenv("OPENCLAY_PRICES", '{"pdl":0.1}')
    monkeypatch.setattr(Providers, "company", lambda *_: Result({"match": False}))
    assert client.put(
        f"/tables/{t}/columns/{source['id']}",
        json={
            "name": "employees",
            "source": "pdl",
            "input_field": "domain",
            "prompt": "Employee count",
        },
    ).is_success
    after = run(client, db, t)["id"]
    report = compare(client, t, source["id"], before, after, metric="filled").json()
    assert report["before"] == 1 and report["after"] == 0
    assert report["changes"][0]["kind"] == "observed"
    assert "source" in report["changes"][0]["fields"]


def test_blame_rejects_changed_inputs_legacy_and_other_workspaces(
    client, db, monkeypatch
):
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    _, alice = account(db, "alice")
    _, bob = account(db, "bob")
    client.headers.update(alice)
    t, _, col, _ = setup(client)
    before = run(client, db, t)["id"]
    row = db.scalar(select(Row).filter_by(table_id=t))
    row.inputs = {"count": "15"}
    db.flush()
    after = run(client, db, t)["id"]
    assert compare(client, t, col["id"], before, after).status_code == 409
    saved = db.get(Run, before)
    saved.scope = {k: v for k, v in saved.scope.items() if k != "snapshot"}
    db.commit()
    assert "snapshot" in compare(client, t, col["id"], before, after).text
    client.headers.update(bob)
    assert compare(client, t, col["id"], before, after).status_code == 404


def test_both_thresholds_required_even_when_total_is_unchanged(client, db):
    t, _, fit, recipe = setup(client)
    db.add(Row(table_id=t, row_key="second.org", inputs={"count": "730"}))
    db.flush()

    def measure(low, high):
        result = client.put(
            f"/tables/{t}/columns/{fit['id']}",
            json={
                **recipe,
                "formula": "low <= employees <= high",
                "params": {"low": low, "high": high},
            },
        )
        assert result.is_success
        return run(client, db, t)["id"]

    before = measure(200, 500)
    after = measure(600, 800)
    report = compare(client, t, fit["id"], before, after).json()
    assert report["delta"] == 0 and report["changed_rows"] == 2
    assert {change["field"] for change in report["changes"]} == {
        "params.low",
        "params.high",
    }


def test_two_thousand_rows_filter_edited_and_unrelated_changes(monkeypatch):
    from types import SimpleNamespace

    from shared import blame

    class Frame:
        def __init__(self, db, threshold, target):
            self.stages = {1: {"name": "employees"}, 2: {"name": "fit"}}
            self.columns = {1, 2}
            self.threshold = threshold.n
            self.rows = {str(i): [str(i), []] for i in range(2001)}
            self.rows["2000"][0] = str(self.threshold)
            self.values = {}
            self.reasons = {
                (str(i), 2): {"kind": "criteria_change", "previous_id": self.threshold}
                for i in range(2001)
            }
            for i in range(2001):
                self.values[str(i), 1] = i
                self.values[str(i), 2] = i >= self.threshold

        def rule(self, row, cid):
            if cid == 1:
                return blame.Rule({"source": "pdl"}, {}, {}, None)
            return blame.Rule(
                {"formula": "employees >= n"},
                {"n": self.threshold, "unused": self.threshold},
                {"employees": 1},
                None,
            )

    monkeypatch.setattr(blame, "Frame", Frame)
    report = blame.compare(
        None,
        SimpleNamespace(n=250, scope={}),
        SimpleNamespace(n=600, scope={}),
        2,
        "passed",
    )
    assert len(report["reasons"]) == 500 and report["reasons_total"] == 2000
    assert report["rows_compared"] == 2000 and report["excluded_rows"] == 1
    assert report["delta"] == -350 and len(report["sample_row_ids"]) == 20
    assert [change["field"] for change in report["changes"]] == ["params.n"]


def test_comparison_run_picker_lists_only_this_table(client, db):
    t, _, fit, _ = setup(client)
    first = run(client, db, t)["id"]
    next_id = run(client, db, t)["id"]
    other, *_ = setup(client)
    run(client, db, other)
    response = client.get(f"/v1/tables/{t}/runs?limit=1")
    assert response.is_success, response.text
    assert response.headers["x-next-offset"] == "1"
    (item,) = response.json()
    assert (
        item["id"] == next_id
        and fit["id"] in item["column_ids"]
        and item["has_snapshot"]
    )
    assert client.get(f"/v1/tables/{t}/runs?offset=1").json()[0]["id"] == first
