from sqlalchemy import String, func, insert, select
from test_reasoning import setup
from test_research import run

from shared.models import Cell, CellRun, Row
from shared.runs import inputs


def preview(client, t, n=500):
    result = client.post(
        f"/tables/{t}/simulate",
        json={
            "name": str(n),
            "criterion": {"name": "fit", "formula": f"employees >= {n}"},
        },
    )
    assert result.is_success, result.text
    return result.json()


def test_threshold_5000(client, db):
    t, a, b, _ = setup(client)
    first = db.scalar(select(Row).filter_by(table_id=t))
    first.inputs = {"count": "0"}
    db.execute(
        insert(Row),
        [
            {"table_id": t, "row_key": str(i), "inputs": {"count": str(i % 1000)}}
            for i in range(1, 5000)
        ],
    )
    data = []
    for row in db.scalars(select(Row).filter_by(table_id=t)):
        n = int(row.inputs["count"])
        for c, value, mode in [(a, n, "refresh"), (b, n >= 200, "formula")]:
            data.append(
                {
                    "table_id": t,
                    "row_id": row.id,
                    "column_id": c["id"],
                    "recipe_version_hash": c["version"],
                    "input_hash": inputs(
                        row,
                        {"version": c["version"], "params": c["params"], "deps": {}},
                        c["spec"],
                        {},
                    )[0],
                    "mode": mode,
                    "cost": 0,
                    "value": value,
                }
            )
    db.execute(insert(CellRun), data)

    def count():
        return db.scalar(
            select(func.count())
            .select_from(Cell)
            .join(CellRun, Cell.latest_run_id == CellRun.id)
            .where(Cell.column_id == b["id"], CellRun.value.cast(String) == "true")
        )

    result = preview(client, t)
    s = result["summary"]
    assert [
        s[k] for k in ("before", "after", "kept", "new", "dropped", "reused_pct")
    ] == [4000, 2500, 2500, 0, 1500, 100]
    assert s["formula_cost"] == s["refresh_cost"] == s["replay_cost"] == "0"
    assert count() == 4000
    url = "/scenarios/" + str(result["id"])
    assert client.post(url + "/apply", json={}).json()["rows"] == 5000
    assert count() == 2500
    assert client.post(url + "/undo").is_success
    assert count() == 4000


def test_refresh_and_compare(client, db):
    t, *_ = setup(client)
    row = db.scalar(select(Row).filter_by(table_id=t))
    row.segment_tags = ["customers"]
    db.flush()
    one = preview(client, t)
    two = preview(client, t, 300)
    assert one["summary"]["refresh"] == 1
    assert (
        len(
            client.get(
                "/scenarios/compare", params={"ids": [one["id"], two["id"]]}
            ).json()
        )
        == 2
    )
    url = "/scenarios/" + str(one["id"])
    assert client.post(url + "/apply", json={}).status_code == 409
    result = client.post(url + "/refresh", json={"budget": 0})
    assert result.json()["rows"][0]["facts"] == {"employees": 430}
    assert client.post(url + "/apply", json={"segment": "customers"}).is_success
    assert client.post(url + "/undo").is_success


def test_stale_facts(client, db):
    t, *_ = setup(client)
    run(client, db, t)
    p = client.post(
        f"/tables/{t}/propose", json={"column": "fit", "text": "at least 500 employees"}
    )
    assert p.json()["formula"] == "employees >= 500"
    draft = preview(client, t)
    row = db.scalar(select(Row).filter_by(table_id=t))
    row.inputs = {"count": "650"}
    db.flush()
    assert client.post(f"/scenarios/{draft['id']}/apply", json={}).status_code == 409
    assert preview(client, t)["summary"]["refresh"] == 1
