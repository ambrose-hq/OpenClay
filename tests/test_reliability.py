from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session
from test_runs import OPTIONS, sheet

from shared.db import engine
from shared.models import Receipt, Run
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


def test_two_workers():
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
    finally:
        private.dispose()
        with engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
