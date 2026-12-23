from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier, Event
from uuid import uuid4

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session
from test_research import run as run_cells
from test_runs import OPTIONS, sheet

from shared.db import engine
from shared.models import Job, Receipt, Row, Run
from shared.provider_runtime import LostResponse, Result
from shared.providers import Providers
from shared.runs import start
from worker.engine import work_one


def test_invalid_json_cost(db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_OPENAI_BASE_URL", "http://localhost:9000")
    monkeypatch.setenv(
        "OPENCLAY_PRICES", '{"openai/test/input":10,"openai/test/output":20}'
    )

    def respond(request):
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "{"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        )

    def execute(*args):
        args[-1].call(
            "chat",
            Decimal(1),
            lambda s: Providers(s, transport=httpx.MockTransport(respond)).chat(
                "openai", "test", "query"
            ),
        )

    run = start(db, sheet(db, 1), OPTIONS)
    work_one(db, execute)
    assert run.status == "completed" and run.checkpoint["failed"] == 1
    assert Decimal(run.checkpoint["spent"]) == Decimal("0.0002")


@pytest.mark.parametrize("outcome,cost", [("charged", 1), ("not charged", 0)])
def test_resolution(client, db, outcome, cost):
    run = start(db, sheet(db, 1), OPTIONS)
    calls = []

    def fail(s):
        calls.append(1)
        raise LostResponse("timeout")

    def execute(*args):
        args[-1].call("chat", Decimal(1), fail)

    work_one(db, execute)
    url = f"/runs/{run.id}"
    receipt = client.get(url).json()["unconfirmed"][0]
    assert client.post(
        url + "/resolve", json={**receipt, "outcome": outcome}
    ).is_success
    assert client.post(url + "/resume").is_success
    work_one(db, execute)
    assert calls == [1] and run.status == "completed"
    assert Decimal(run.checkpoint["spent"]) == cost


@pytest.fixture
def private():
    """A database of its own, so receipts commit separately as they do in production."""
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
        yield private
    finally:
        private.dispose()
        with engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))


def test_two_workers(private):
    with Session(private) as db, db.begin():
        start(db, sheet(db, 3), OPTIONS | {"budget": "2"})
    barrier = Barrier(2, timeout=10)
    calls = []

    def execute(spec, params, fields, parents, meter):
        def charge(s):
            calls.append(fields["n"])
            barrier.wait()
            return Result({"value": 1}, Decimal(1))

        meter.call("paid", Decimal(1), charge)
        return 1, "refresh"

    def step(_):
        with Session(private) as db, db.begin():
            return work_one(db, execute)

    with ThreadPoolExecutor(2) as pool:
        assert all(pool.map(step, range(2)))
    assert step(3)
    with Session(private) as db:
        run = db.scalar(select(Run))
        assert run.status == "paused" and Decimal(run.checkpoint["spent"]) == 2
        assert (
            len(set(calls))
            == len(calls)
            == len(db.scalars(select(Receipt)).all())
            == 2
        )


@pytest.mark.parametrize(
    "kind,bad,outcome",
    [
        ("number", "1" + "0" * 400, "unsupported"),
        ("list", "[NaN]", "failed"),
        ("list", '["\\u0000"]', "failed"),
        ("list", "[" * 100_000, "failed"),
    ],
)
def test_a_bad_value_fails_only_its_own_cell(client, db, kind, bad, outcome):
    good = "[1]" if kind == "list" else "1"
    table = client.post(
        "/tables",
        json={"name": "t", "fields": ["k", "v"], "row_key_field": "k", "key_type": "text"},
    )
    assert table.is_success, table.text
    t = table.json()["table_id"]
    db.add_all(
        Row(table_id=t, row_key=str(i), inputs={"k": str(i), "v": v})
        for i, v in enumerate([bad, good])
    )
    db.flush()
    column = {"name": "n", "prompt": "n", "input_field": "v", "source": "input"}
    res = client.post(f"/tables/{t}/research", json={**column, "value_type": kind})
    assert res.is_success, res.text
    result = run_cells(client, db, t)
    assert (result["status"], result["done"], result[outcome]) == ("completed", 1, 1)


def test_unexpected_error_keeps_what_was_spent(private):
    with Session(private) as db, db.begin():
        start(db, sheet(db, 1), OPTIONS)

    def execute(*args):
        args[-1].call("chat", Decimal(1), lambda s: Result({}, Decimal("0.25")))
        raise RuntimeError("private detail")

    with Session(private) as db, db.begin():
        assert work_one(db, execute)
    with Session(private) as db:
        run = db.scalar(select(Run))
        assert run.status == "completed" and run.checkpoint["failed"] == 1
        assert Decimal(run.checkpoint["spent"]) == Decimal("0.25")
        assert db.scalar(select(Job)).reason == "Could not process this value"


def test_a_worker_thread_survives_any_error(monkeypatch):
    from worker import __main__ as worker

    calls = []

    def process(db):
        calls.append(1)
        if len(calls) == 2:
            worker.stop.set()
        raise RuntimeError

    monkeypatch.setattr(worker, "stop", Event())
    monkeypatch.setattr(worker.stop, "wait", lambda seconds: None)
    worker.consume(process)
    assert len(calls) == 2


def test_two_workers_same_company_one_charge(private, monkeypatch):
    from shared.models import (
        CompanyFact,
        Evidence,
        RecipeVersion,
        ResearchColumn,
        Table,
    )

    monkeypatch.setenv("OPENCLAY_PRICES", '{"pdl":0.1}')
    calls = []

    def company(self, domain):
        calls.append(domain)
        return Result({"match": True, "employee_count": 101}, Decimal("0.1"))

    monkeypatch.setattr(Providers, "company", company)
    with Session(private) as db, db.begin():
        recipe = RecipeVersion(
            {
                "type": "research",
                "source": "pdl",
                "inputs": ["domain"],
                "field": "employee_count",
                "prompt": "Employee count",
                "fact_key": "employees",
                "value_type": "number",
            }
        )
        db.add(recipe)
        db.flush()
        for name in ["First", "Second"]:
            t = Table(
                name=name,
                row_key_field="domain",
                key_type="domain",
                input_fields=["domain"],
            )
            db.add(t)
            db.flush()
            db.add(
                Row(
                    table_id=t.id,
                    row_key="company.example",
                    inputs={"domain": "company.example"},
                )
            )
            db.add(
                ResearchColumn(
                    table_id=t.id,
                    name="employees",
                    recipe_version_hash=recipe.content_hash,
                )
            )
            db.flush()
            start(db, t.id, OPTIONS)
    barrier = Barrier(2, timeout=10)

    def step(_):
        with Session(private) as db, db.begin():
            barrier.wait()
            return work_one(db)

    with ThreadPoolExecutor(2) as pool:
        assert all(pool.map(step, range(2)))
    with Session(private) as db:
        assert calls == ["company.example"]
        assert len(db.scalars(select(Receipt)).all()) == 1
        assert len(db.scalars(select(CompanyFact)).all()) == 1
        assert sorted(db.scalars(select(Evidence.from_memory))) == [False, True]
        assert sorted(r.checkpoint["memory_hits"] for r in db.scalars(select(Run))) == [
            0,
            1,
        ]
