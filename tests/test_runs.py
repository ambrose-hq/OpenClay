import os
import subprocess
import sys
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from api.main import app
from shared.db import engine, get_session
from shared.models import CellRun, Job, ReasoningColumn, RecipeVersion, Row, Run, Table
from shared.provider_runtime import Result
from shared.runs import PlanError, start
from worker.engine import Unsupported, work_one

OPTIONS = {
    "column_ids": [],
    "row_ids": [],
    "sample_size": 3,
    "failure_threshold": 0.5,
    "budget": "10",
    "cell_budget": "1",
}


def sheet(db, count=3, specs=None):
    table = Table(name="accounts", row_key_field="domain")
    db.add(table)
    db.flush()
    for n in range(count):
        db.add(Row(table_id=table.id, row_key=str(n), inputs={"n": n}))
    for name, spec in (specs or {"Number": {"copy_input": "n"}}).items():
        recipe = RecipeVersion(spec)
        db.add(recipe)
        db.flush()
        db.add(
            ReasoningColumn(
                name=name, table_id=table.id, recipe_version_hash=recipe.content_hash
            )
        )
    db.flush()
    return table.id


def test_batches_and_skip(db):
    table_id = sheet(
        db,
        251,
        {
            "Copy": {"depends_on": ["Number"], "copy_column": "Number"},
            "Number": {"copy_input": "n"},
        },
    )
    run = start(db, table_id, OPTIONS | {"sample_size": 300})
    assert run.scope["stages"][0]["deps"] == {}
    assert (
        db.scalar(select(func.count()).select_from(Job).filter_by(run_id=run.id)) == 250
    )
    # Use two rows for the rest of the stage transition test.
    run.status = "stopped"
    db.flush()
    options = OPTIONS | {
        "row_ids": list(
            db.scalars(select(Row.id).filter_by(table_id=table_id).limit(2))
        )
    }
    run = start(db, table_id, options)
    for _ in range(4):
        assert work_one(db)
    assert run.status == "completed" and run.checkpoint["done"] == 4
    next_run = start(db, table_id, options)
    assert next_run.status == "completed" and next_run.checkpoint["skipped"] == 4


def test_cached_prefix_keeps_pending_work_bounded(db, monkeypatch):
    monkeypatch.setattr("shared.runs.BATCH", 2)
    table = sheet(db, 7)
    ids = list(db.scalars(select(Row.id).filter_by(table_id=table).order_by(Row.id)))
    start(db, table, OPTIONS | {"row_ids": ids[:2]})
    assert work_one(db) and work_one(db)
    run = start(db, table, OPTIONS)
    assert (
        run.checkpoint["skipped"] == 2
        and next(iter(run.checkpoint["columns"].values()))["offset"] == 4
    )
    assert (
        db.scalar(select(func.count()).select_from(Job).filter_by(run_id=run.id)) == 2
    )
    for _ in range(5):
        assert work_one(db)
    assert run.status == "completed" and run.checkpoint["done"] == 5
    assert start(db, table, OPTIONS).checkpoint["skipped"] == 7


def test_cycle(db):
    table_id = sheet(db, 1, {"A": {"depends_on": ["B"]}, "B": {"depends_on": ["A"]}})
    with pytest.raises(PlanError):
        start(db, table_id, OPTIONS)


def test_early_stop(db):
    run = start(db, sheet(db, 4, {"Missing": {"unknown": "type"}}), OPTIONS)
    for _ in range(3):
        work_one(db)
    assert run.status == "paused" and run.checkpoint["unsupported"] == 3
    assert run.checkpoint["reason"] == "early stop"


@pytest.mark.parametrize(
    "spec, status",
    [
        ({"type": "research", "source": "input"}, "completed"),
        ({"type": "research", "source": "calculated"}, "completed"),
        ({"type": "research", "waterfall": ["input"]}, "completed"),
        ({"type": "reasoning", "formula": "n > 1"}, "completed"),
        ({"type": "research", "source": "web"}, "paused"),
        ({"type": "research", "source": "input", "checker": True}, "paused"),
        ({"type": "research", "waterfall": ["input", "pdl"]}, "paused"),
        ({"type": "reasoning", "prompt": "Is it B2B?"}, "paused"),
    ],
)
def test_only_columns_that_can_cost_money_stop_early(db, monkeypatch, spec, status):
    def blank(*_, **__):
        raise Unsupported

    for name in ("research", "answer", "one_answer", "ai_cell"):
        monkeypatch.setattr("worker.engine." + name, blank)
    run = start(db, sheet(db, 5, {"Blank": spec}), OPTIONS)
    while work_one(db, blank):
        pass
    assert run.status == status
    # A judged column has no key here, so its cells fail instead of coming back blank.
    blanks = run.checkpoint["unsupported"] + run.checkpoint["failed"]
    assert blanks == (5 if status == "completed" else 3)
    assert run.checkpoint.get("reason") == (
        None if status == "completed" else "early stop"
    )


def test_stop_resume_api(db):
    app.dependency_overrides[get_session] = lambda: db
    try:
        table_id = sheet(db, 1)
        with TestClient(app) as client:
            created = client.post(f"/tables/{table_id}/runs", json=OPTIONS)
            assert created.status_code == 201
            path = "/runs/" + str(created.json()["id"])
            assert client.post(path + "/stop").json()["status"] == "stopped"
            assert not work_one(db)
            assert client.post(path + "/resume").json()["status"] == "running"
            assert work_one(db)
            assert client.get(path).json()["status"] == "completed"
    finally:
        app.dependency_overrides.pop(get_session)


@pytest.mark.parametrize("limit", ["budget", "cell_budget"])
def test_reserve_before_dispatch(db, limit):
    run = start(db, sheet(db, 1), OPTIONS | {limit: "0.75"})
    calls = []

    def execute(spec, params, fields, parents, meter):
        def charge(session):
            calls.append(1)
            return Result({"n": 1}, Decimal("0.5"))

        for name in ("a", "b"):
            meter.call(name, Decimal("0.5"), charge)
        return 2, "refresh"

    work_one(db, execute)
    assert (
        calls == [1]
        and run.status == "paused"
        and run.checkpoint["reason"] == limit.replace("_", " ")
    )
    run.budget = Decimal(1)
    run.scope = run.scope | {"cell_budget": "1"}
    run.status = "running"
    work_one(db, execute)
    assert calls == [1, 1] and run.status == "completed"
    assert Decimal(run.checkpoint["spent"]) == 1


@pytest.mark.parametrize("after_receipt", [True, False])
def test_worker_process_dies(db, after_receipt):
    # A private schema isolates committed setup and the child's independent connection.
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine

    schema = "test_" + uuid4().hex
    private = create_engine(
        engine.url, connect_args={"options": f"-csearch_path={schema}"}
    )
    with engine.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    try:
        with private.begin() as conn:
            cfg = Config("alembic.ini")
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "head")
        with Session(private) as session, session.begin():
            start(session, sheet(session, 1), OPTIONS)
        script = """
import os
from sqlalchemy.orm import Session
from decimal import Decimal
from shared.db import engine
from shared.provider_runtime import Result
from worker.engine import work_one

def execute(spec,params,fields,parents,meter):
    def charge(session):
        if os.environ["SAVED"]=="0":
            os._exit(43)
        return Result({"value":42},Decimal(1))
    meter.call("paid", Decimal(1), charge)
    os._exit(42)

with Session(engine) as db, db.begin():
    assert db.connection().exec_driver_sql("select current_schema()").scalar() == os.environ["TEST_SCHEMA"]
    work_one(db, execute)
"""
        proc = subprocess.run(
            [sys.executable, "-c", script],
            check=False,
            timeout=60,
            env={
                **os.environ,
                "TEST_SCHEMA": schema,
                "PGOPTIONS": f"-csearch_path={schema}",
                "SAVED": str(int(after_receipt)),
            },
        )
        assert proc.returncode == (42 if after_receipt else 43)

        def resume(spec, params, fields, parents, meter):
            result = meter.call(
                "paid", Decimal(1), lambda _: pytest.fail("duplicate charge")
            )
            return result.data["value"], "refresh"

        with Session(private) as session, session.begin():
            assert work_one(session, resume)
            run = session.scalar(select(Run))
            if after_receipt:
                assert session.scalar(select(CellRun.value)) == 42
                assert (
                    run.status == "completed" and Decimal(run.checkpoint["spent"]) == 1
                )
            else:
                assert (
                    run.status == "paused"
                    and run.checkpoint["reason"] == "unconfirmed provider charge"
                )
    finally:
        private.dispose()
        with engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))


def test_reverting_input_reuses_older_result(db):
    from shared.models import Cell

    table_id = sheet(db, 1)
    row = db.scalar(select(Row).filter_by(table_id=table_id))
    for value in (0, 42):
        row.inputs = {"n": value}
        start(db, table_id, OPTIONS)
        assert work_one(db)
    row.inputs = {"n": 0}
    replay = start(db, table_id, OPTIONS)
    assert replay.status == "completed" and replay.checkpoint["skipped"] == 1
    assert (
        db.scalar(
            select(CellRun.value)
            .join(Cell, Cell.latest_run_id == CellRun.id)
            .where(CellRun.row_id == row.id)
        )
        == 0
    )
    assert len(db.scalars(select(CellRun).filter_by(row_id=row.id)).all()) == 2


def test_failed_parent_blocks_stale_value(db):
    table_id = sheet(
        db,
        1,
        {"A": {"copy_input": "n"}, "B": {"copy_column": "A", "depends_on": ["A"]}},
    )
    start(db, table_id, OPTIONS)
    assert work_one(db) and work_one(db)
    db.scalar(select(Row).filter_by(table_id=table_id)).inputs = {}
    run = start(db, table_id, OPTIONS)
    assert work_one(db)
    assert run.status == "completed" and run.checkpoint["failed"] == 1
    assert run.checkpoint["unsupported"] == 1
