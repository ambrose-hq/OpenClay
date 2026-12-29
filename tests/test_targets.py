from test_reasoning import setup
from test_research import run

from shared.models import Row


def simulate(client, t, formula="employees >= minimum", params=None, target=2):
    body = {
        "name": "target",
        "criterion": {
            "name": "fit",
            "formula": formula,
            "params": {"minimum": 500} if params is None else params,
        },
        "target_count": target,
    }
    response = client.post(f"/v1/tables/{t}/simulate", json=body)
    assert response.is_success, response.text
    return response.json()["summary"]


def test_target_and_strict_threshold(client, db):
    t, *_ = setup(client)
    db.add_all(
        [
            Row(
                table_id=t,
                row_key=f"x{i}.org",
                inputs={"count": str(n), "domain": f"x{i}.org"},
            )
            for i, n in enumerate([600, 430, 150])
        ]
    )
    db.commit()
    run(client, db, t)
    summary = simulate(client, t)
    option, accept = summary["options"]
    assert (
        option["value"] == 430 and option["gained"] == 2 and len(option["row_ids"]) == 2
    )
    assert option["cost"] == "0" and accept["count"] == 1
    assert simulate(client, t, "employees > 500", {})["options"][0]["value"] == 429
    assert simulate(client, t, target=1)["options"] == []
    assert simulate(client, t, target=10)["options"] == [accept]


def test_missing_facts_price_table(client, db, monkeypatch):
    t, col, *_ = setup(client)
    assert client.put(
        f"/v1/tables/{t}/columns/{col['id']}",
        json={
            "name": "employees",
            "source": "pdl",
            "prompt": "Employee count",
            "input_field": "domain",
        },
    ).is_success
    monkeypatch.setenv("OPENCLAY_PRICES", '{"pdl":0.13}')
    option = simulate(client, t, target=1)["options"][0]
    assert (
        option["kind"] == "research"
        and option["rows"] == 1
        and option["cost"] == "0.13"
    )
    monkeypatch.setenv("OPENCLAY_PRICES", '{"pdl":null}')
    assert simulate(client, t, target=1)["options"][0]["cost"] is None


def test_tipping_points_use_only_rows_that_can_change(client, db):
    t, *_ = setup(client)
    for n in [150, 800, 1200]:
        db.add(Row(table_id=t, row_key=f"x{n}.org", inputs={"count": str(n)}))
    db.commit()
    run(client, db, t)
    s = simulate(client, t, "low <= employees < high", {"low": 200, "high": 700})
    points = {r["parameter"]: r for r in s["tipping_points"]}
    assert points["low"]["minimum"] == 151 and points["low"]["maximum"] == 430
    assert points["low"]["decrease"]["first_change"] == 150
    assert points["high"]["minimum"] == 431 and points["high"]["maximum"] == 800
    assert points["high"]["increase"]["gained"] == 1
    s = simulate(client, t, "employees >= 200 and employees < 500", {})
    assert len(s["tipping_points"]) == 2
    assert s["tipping_points"][1]["increase"]["first_change"] == 801
