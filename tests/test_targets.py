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
    monkeypatch.delenv("OPENCLAY_PRICES")
    assert simulate(client, t, target=1)["options"][0]["cost"] is None
