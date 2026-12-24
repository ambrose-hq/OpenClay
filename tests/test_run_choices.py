from decimal import Decimal

from sqlalchemy import select
from test_memory import calls, execute, sheet  # noqa: F401
from test_reasoning import setup

from shared.models import Job, Row, Run


def estimate(client, table, **options):
    res = client.post(f"/v1/tables/{table}/runs/estimate", json=options)
    assert res.is_success, res.text
    return res.json()


def test_first_ten_and_only_blanks(client, db):
    t, fact, fit, _ = setup(client)
    for i in range(11):
        db.add(
            Row(
                table_id=t,
                row_key=str(i),
                inputs={"count": str(i), "domain": f"c{i}.org"},
            )
        )
    db.commit()
    options = {"first": 10, "column_ids": [fact["id"]]}
    preview = estimate(client, t, **options)
    assert preview["rows"] == preview["cells"] == 10
    assert execute(client, db, t, **options)["done"] == 10
    options = {"only": "blank", "column_ids": [fit["id"]]}
    preview = estimate(client, t, **options)
    assert (preview["rows"], preview["cells"], preview["estimated_cost"]) == (
        12,
        14,
        "0",
    )
    result = execute(client, db, t, **options)
    assert result["total"] == result["done"] == 14
    assert estimate(client, t, **options)["rows"] == 0
    empty = execute(client, db, t, **options)
    assert empty["total"] == 0 and empty["status"] == "completed"


def test_condition_on_other_column_and_selected_rows(client, db):
    t, fact, fit, _ = setup(client)
    db.add(Row(table_id=t, row_key="b", inputs={"domain": "b.org", "count": "12"}))
    db.commit()
    execute(client, db, t, column_ids=[fact["id"]])
    ids = list(db.scalars(select(Row.id).filter_by(table_id=t).order_by(Row.id)))
    selection = {
        "run_if": [{"column_id": fact["id"], "op": "gte", "value": 200}],
        "row_ids": ids,
        "column_ids": [fit["id"]],
    }
    assert estimate(client, t, **selection)["rows"] == 1
    result = execute(client, db, t, **selection)
    assert db.get(Run, result["id"]).scope["row_ids"] == ids[:1]
    selection["row_ids"] = ids[1:]
    assert execute(client, db, t, **selection)["total"] == 0
    selection["run_if"] = [{"field": "unknown", "op": "blank"}]
    for suffix in ["", "/estimate"]:
        response = client.post(
            f"/v1/tables/{t}/runs{suffix}",
            json={"budget": 1, "cell_budget": 1, **selection},
        )
        assert response.status_code == 422


def test_failed_retry_is_cell_specific_and_ignores_pending(client, db):
    t, _, fit, _ = setup(client)
    execute(client, db, t)
    job = db.scalar(select(Job).filter_by(column_id=fit["id"]))
    job.status = "failed"
    db.commit()
    preview = estimate(client, t, only="failed")
    assert preview["cells"] == preview["rows"] == 1
    result = execute(client, db, t, only="failed")
    assert result["done"] == result["total"] == 1
    latest = db.scalar(select(Job).filter_by(run_id=result["id"]))
    assert latest.column_id == fit["id"]
    assert estimate(client, t, only="failed")["cells"] == 0
    latest.status = "pending"
    db.commit()
    assert estimate(client, t, only="failed")["cells"] == 0


def test_filtered_cost_excludes_nonmatching_companies(client, db, calls):  # noqa: F811
    t, _ = sheet(client, db)
    db.add(
        Row(
            table_id=t,
            row_key="other.org",
            inputs={"domain": "other.org", "count": "3"},
        )
    )
    db.commit()
    options = {
        "run_if": [{"field": "domain", "op": "eq", "value": "example.org"}],
        "only": "blank",
    }
    preview = estimate(client, t, **options)
    assert preview["rows"] == 1 and Decimal(preview["estimated_cost"]) == Decimal("0.1")
    assert calls == []
    result = execute(client, db, t, **options)
    assert Decimal(result["spent"]) == Decimal("0.1") and calls == ["example.org"]
