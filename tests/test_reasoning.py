import pytest
from sqlalchemy import select
from test_research import add, imported, run

from shared.models import CellRun, Row
from shared.provider_runtime import Result
from shared.providers import Providers


def setup(client):
    table = imported(client)
    a = add(client, table, source="input", input_field="count").json()
    b = {
        "name": "fit",
        "formula": "employees >= threshold",
        "params": {"threshold": 200},
    }
    res = client.post(f"/tables/{table}/reasoning", json=b)
    assert res.status_code == 201, res.text
    return table, a, res.json(), b


def test_incremental(client, db):
    table, a, b, body = setup(client)
    url = f"/tables/{table}"
    assert run(client, db, table)["done"] == 2
    assert run(client, db, table)["skipped"] == 2
    row = db.scalar(select(Row).filter_by(table_id=table))
    assert client.patch(
        f"{url}/rows/{row.id}", json={"inputs": {"count": "450"}}
    ).is_success
    assert run(client, db, table)["done"] == 2
    assert client.put(
        f"{url}/columns/{a['id']}",
        json={
            "name": "employees",
            "source": "input",
            "input_field": "count",
            "prompt": "Employee count",
        },
    ).is_success
    assert run(client, db, table)["done"] == 2
    body["params"] = {"threshold": 500}
    res = client.put(f"{url}/columns/{b['id']}", json=body).json()
    assert res["version"] == b["version"]
    assert run(client, db, table)["done"] == 1
    body["formula"] = "employees < threshold"
    assert client.put(f"{url}/columns/{b['id']}", json=body).is_success
    assert run(client, db, table)["done"] == 1


def test_replay(client, db, monkeypatch):
    table, _, _, _ = setup(client)
    monkeypatch.setenv(
        "OPENCLAY_PRICES", '{"openai/demo/input":1,"openai/demo/output":1}'
    )
    monkeypatch.setattr(Providers, "chat", lambda *_: Result({"json": {"value": True}}))
    client.post(
        f"/tables/{table}/reasoning",
        json={
            "name": "judge",
            "prompt": "Large?",
            "depends_on": ["employees"],
            "model": "demo",
        },
    )
    assert run(client, db, table)["done"] == 3
    assert db.scalar(
        select(CellRun).filter_by(table_id=table, mode="replay")
    ).evidence_ids


@pytest.mark.parametrize(
    "formula", ["employees.__class__", "sum(employees)", "absent > 1", "fit == True"]
)
def test_invalid(client, formula):
    table = imported(client)
    assert (
        client.post(
            f"/tables/{table}/reasoning", json={"name": "fit", "formula": formula}
        ).status_code
        == 422
    )
