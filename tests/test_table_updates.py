import pytest
from sqlalchemy import select
from test_ai_columns import model, write  # noqa: F401
from test_calculated_columns import work_out
from test_incoming import receive
from test_research import imported, run
from test_workspaces import account, hosted  # noqa: F401

from shared.models import Row


@pytest.mark.parametrize("incoming", [False, True])
def test_derived_values_follow_row_edits(client, db, model, hosted, incoming):  # noqa: F811
    _, owner = account(db, "editor")
    client.headers.update(owner)
    table = imported(client)
    base = f"/v1/tables/{table}"
    score = work_out(client, table, "{{count}} + 1").json()["id"]
    fallback = work_out(client, table, "FIRST({{count}}, 8)", name="fallback").json()[
        "id"
    ]
    text = write(client, table, instruction="Describe {{count}}").json()["id"]
    child = work_out(client, table, "{{score}} * 2", name="double").json()["id"]
    fixed = work_out(client, table, "LEN({{domain}})", name="fixed").json()["id"]

    def row():
        return client.get(base).json()["rows"][0]

    assert run(client, db, table)["done"] == 5
    assert row()["outdated"] == []
    rid = row()["id"]
    if incoming:
        url, headers = receive(client, table)
        assert (
            client.post(
                url, json={"site": "example.org", "size": None}, headers=headers
            ).status_code
            == 204
        )
    else:
        assert client.patch(
            f"{base}/rows/{rid}", json={"inputs": {"count": ""}}
        ).is_success
    assert set(row()["outdated"]) == {text, score, child, fallback}
    assert (
        float(client.post(base + "/runs/estimate", json={}).json()["estimated_cost"])
        == 0
    )
    result = run(client, db, table)
    assert result["unsupported"] == 3 and result["failed"] == 0
    assert row()["values"] == {str(fallback): 8, str(fixed): 11}
    assert row()["outdated"] == [] and len(model.asked) == 1
    for cid in (text, score, child):
        assert not client.get(f"{base}/cells/{rid}/{cid}").json()[0]["current"]


def test_preview_keeps_row_results_separate(client, db, monkeypatch):
    from api import scenarios

    t = imported(client)
    db.add(
        Row(
            table_id=t,
            row_key="small.org",
            inputs={"domain": "small.org", "count": "20"},
        )
    )
    db.commit()
    for name, formula in [
        ("base", "{{count}} + 1"),
        ("low", "{{base}} - 5"),
        ("high", "{{base}} + 5"),
    ]:
        assert work_out(client, t, formula, name=name).is_success
    rule = {"name": "fit", "formula": "low > 100 and high < 500"}
    assert client.post(f"/tables/{t}/reasoning", json=rule).is_success
    assert run(client, db, t)["done"] == 8
    seen = []
    check = scenarios.inputs

    def track(row, stage, spec, *args):
        if spec.get("fact_key") == "base":
            seen.append(row.id)
        return check(row, stage, spec, *args)

    monkeypatch.setattr(scenarios, "inputs", track)
    res = client.post(f"/tables/{t}/simulate", json={"name": "fit", "criterion": rule})
    assert res.is_success, res.text
    assert res.json()["summary"]["after"] == 1
    assert sorted(seen) == list(
        db.scalars(select(Row.id).filter_by(table_id=t).order_by(Row.id))
    )
