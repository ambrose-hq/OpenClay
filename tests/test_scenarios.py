from decimal import Decimal

from sqlalchemy import String, func, insert, select
from test_reasoning import setup
from test_research import add, imported, run

from shared.models import Cell, CellRun, Evidence, Row
from shared.provider_runtime import Result
from shared.providers import Providers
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


def test_unchanged_judgement_reuses_live_result(client, db, monkeypatch):
    t, *_ = setup(client)
    monkeypatch.setenv(
        "OPENCLAY_PRICES", '{"openai/demo/input":1,"openai/demo/output":1}'
    )
    monkeypatch.setattr(Providers, "chat", lambda *_: Result({"json": {"value": True}}))
    criterion = {
        "name": "judge",
        "prompt": "Large?",
        "depends_on": ["employees"],
        "model": "demo",
    }
    assert client.post(f"/tables/{t}/reasoning", json=criterion).is_success
    assert run(client, db, t)["done"] == 3
    result = client.post(
        f"/tables/{t}/simulate",
        json={"name": "same", "criterion": criterion, "budget": 0},
    )
    assert result.is_success, result.text
    assert result.json()["summary"]["kept"] == 1
    assert result.json()["summary"]["replay_cost"] == "0"


def test_refresh_charges_each_source_once(client, db, monkeypatch):
    t, col, *_ = setup(client)
    monkeypatch.setenv("OPENCLAY_PRICES", '{"pdl":0.1}')
    monkeypatch.setattr(
        Providers,
        "company",
        lambda *_: Result({"match": True, "employee_count": 300}, Decimal("0.1")),
    )
    assert client.put(
        f"/tables/{t}/columns/{col['id']}",
        json={
            "name": "employees",
            "input_field": "domain",
            "source": "pdl",
            "prompt": "Employee count",
        },
    ).is_success
    db.add(Row(table_id=t, row_key="other.org", inputs={"domain": "other.org"}))
    db.flush()
    draft = preview(client, t)
    result = client.post(f"/scenarios/{draft['id']}/refresh", json={"budget": "0.2"})
    assert Decimal(result.json()["summary"]["refresh_cost"]) == Decimal("0.2")
    costs = db.scalars(select(Evidence.cost).filter_by(table_id=t)).all()
    assert costs == [Decimal("0.1"), Decimal("0.1")]


def test_refresh_run_status(client, db):
    t, *_ = setup(client)
    draft = preview(client, t)
    assert client.post(
        f"/scenarios/{draft['id']}/refresh", json={"budget": 0}
    ).is_success
    run_id = db.scalar(select(Evidence.research_run_id).filter_by(table_id=t))
    status = client.get(f"/runs/{run_id}").json()
    assert status["status"] == "completed" and status["cell_budget"] is None


def test_compare_requires_distinct_scenarios_from_same_snapshot(client, db):
    t, *_ = setup(client)
    first = preview(client, t)["id"]
    assert (
        client.get("/scenarios/compare", params={"ids": [first, first]}).status_code
        == 422
    )
    run(client, db, t)
    second = preview(client, t, 300)["id"]
    assert (
        client.get("/scenarios/compare", params={"ids": [first, second]}).status_code
        == 409
    )


def test_simulating_on_a_worked_out_column(client, db):
    t = imported(client)
    add(client, t, source="input", input_field="count")
    made = client.post(
        f"/v1/tables/{t}/calculated",
        json={"name": "score", "formula": "{{employees}} * 2", "value_type": "number"},
    )
    assert made.status_code == 201, made.text
    rule = {"name": "good", "formula": "score > 100"}
    assert client.post(f"/tables/{t}/reasoning", json=rule).status_code == 201
    draft = {
        "name": "Higher",
        "criterion": {"name": "good", "formula": "score > 900"},
        "budget": 0,
    }
    early = client.post(f"/tables/{t}/simulate", json=draft).json()
    assert early["summary"]["refresh"] == 1
    refused = client.post(f"/scenarios/{early['id']}/refresh", json={"budget": 0})
    assert refused.status_code == 409 and "Run score in the table" in refused.text
    run(client, db, t)
    # Its answer is current, so nothing has to be looked up again.
    result = client.post(f"/tables/{t}/simulate", json=draft).json()
    assert result["summary"]["refresh"] == 0
    assert result["rows"][0]["facts"] == {"score": 860}
    assert result["rows"][0]["after"] is False
    # A new number underneath makes the score out of date, even before the next run.
    row = db.scalar(select(Row).filter_by(table_id=t))
    assert client.patch(
        f"/tables/{t}/rows/{row.id}", json={"inputs": {"count": "900"}}
    ).is_success
    late = client.post(f"/tables/{t}/simulate", json=draft).json()
    assert late["summary"]["refresh"] == 1
