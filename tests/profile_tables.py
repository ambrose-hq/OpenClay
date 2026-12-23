"""Opt-in local benchmark. Run pytest -s tests/profile_tables.py on a migrated test DB."""

import os
import time
from types import SimpleNamespace

import pytest
from sqlalchemy import event, insert, select, text
from test_reasoning import setup

from shared.models import CellRun, Row, Workspace
from shared.runs import inputs


def seed(db, t, fact, criterion, size):
    db.get(Workspace, 1).test_mode = True
    first = db.scalar(select(Row).filter_by(table_id=t))
    first.inputs = {"domain": "example.org", "count": "0"}
    db.flush()
    for offset in range(1, size, 2000):
        db.execute(
            insert(Row),
            [
                {
                    "table_id": t,
                    "row_key": f"c{i}.example",
                    "inputs": {"domain": f"c{i}.example", "count": str(i % 1000)},
                }
                for i in range(offset, min(offset + 2000, size))
            ],
        )
    pending = []
    for row in db.scalars(
        select(Row)
        .filter_by(table_id=t)
        .order_by(Row.id)
        .execution_options(yield_per=2000)
    ):
        n = int(row.inputs["count"])
        parent = SimpleNamespace(value=n, evidence_ids=[])
        for col, value, mode, deps in (
            (fact, n, "refresh", {}),
            (criterion, n >= 200, "formula", {"employees": fact["id"]}),
        ):
            stage = {
                "version": col["version"],
                "params": col["params"],
                "deps": deps,
                "test_mode": True,
            }
            pending.append(
                {
                    "table_id": t,
                    "row_id": row.id,
                    "column_id": col["id"],
                    "recipe_version_hash": col["version"],
                    "input_hash": inputs(row, stage, col["spec"], {fact["id"]: parent})[
                        0
                    ],
                    "mode": mode,
                    "cost": 0,
                    "value": value,
                }
            )
        if len(pending) >= 4000:
            db.execute(insert(CellRun), pending)
            pending.clear()
    if pending:
        db.execute(insert(CellRun), pending)
    # Populate planner statistics inside the fixture, before autovacuum can see the rows.
    if not os.getenv("PROFILE_SKIP_ANALYZE"):
        db.execute(text("ANALYZE rows, cells, cell_runs"))
    db.commit()


@pytest.mark.parametrize("size", [10000, 50000])
def test_table_profile(client, db, size):
    t, fact, criterion, _ = setup(client)
    seed(db, t, fact, criterion, size)
    base = f"/tables/{t}"
    queries = []

    def before(*args):
        queries.append(time.perf_counter())

    def after(*args):
        queries[-1] = time.perf_counter() - queries[-1]

    connection = db.get_bind()
    event.listen(connection, "before_cursor_execute", before)
    event.listen(connection, "after_cursor_execute", after)

    def measure(label, path, body=None):
        queries.clear()
        start = time.perf_counter()
        response = client.get(path) if body is None else client.post(path, json=body)
        elapsed = time.perf_counter() - start
        print(
            f"BENCH {size} {label} {elapsed:.3f}s {len(queries)} queries {sum(queries):.3f}s SQL {len(response.content)} bytes",
            flush=True,
        )
        assert response.is_success, response.text[:250]
        return response.json()

    try:
        assert len(measure("first_page", "/v1" + base)["rows"]) == 100
        assert len(measure("full_grid", base)["rows"]) == size
        result = measure(
            "cached_run", "/v1" + base + "/runs", {"budget": "0", "cell_budget": "0"}
        )
        assert result["skipped"] == 2 * size and result["status"] == "completed"
        summary = measure(
            "simulate",
            "/v1" + base + "/simulate",
            {
                "name": "500 employees",
                "criterion": {"name": "fit", "formula": "employees >= 500"},
            },
        )["summary"]
        assert summary["after"] == size // 2 and summary["before"] == size * 8 // 10
    finally:
        event.remove(connection, "before_cursor_execute", before)
        event.remove(connection, "after_cursor_execute", after)
