"""Independent columns share the existing run lock and receipt budget."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier

from sqlalchemy import select
from sqlalchemy.orm import Session
from test_reliability import private as private  # noqa: PLC0414
from test_runs import OPTIONS, sheet

from shared.models import Event, Job, Run
from shared.provider_runtime import Result
from shared.runs import start
from worker.engine import evaluate, process_job, work_one


def queued(db, run):
    return db.scalars(
        select(Job).filter_by(run_id=run.id, status="pending").order_by(Job.id)
    ).all()


def test_workers_overlap_columns_and_share_reservations(private):
    with Session(private) as db, db.begin():
        table = sheet(db, 1, {x: {"column": x} for x in "abc"})
        start(db, table, OPTIONS | {"budget": "2"})
    gate = Barrier(2, timeout=10)
    calls = []

    def execute(spec, params, fields, parents, meter):
        def charge(session):
            calls.append(spec["column"])
            gate.wait()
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
        assert run.status == "paused" and run.checkpoint["reason"] == "budget"
        assert run.checkpoint["done"] == 2 and Decimal(run.checkpoint["spent"]) == 2
        assert len(set(calls)) == len(calls) == 2 and len(queued(db, run)) == 1


def test_dependent_starts_without_waiting_for_unrelated_column(db):
    table = sheet(
        db,
        2,
        {
            "a": {"copy_input": "n"},
            "b": {"copy_input": "n", "label": "b"},
            "derived": {"depends_on": ["a"], "copy_column": "a"},
        },
    )
    run = start(db, table, OPTIONS)
    a, b, derived = [stage["id"] for stage in run.scope["stages"]]
    assert [j.column_id for j in queued(db, run)] == [a, b, a, b]
    for job in queued(db, run):
        if job.column_id == a:
            assert process_job(db, job, evaluate)
    assert [j.column_id for j in queued(db, run)] == [b, b, derived, derived]
    while work_one(db):
        pass
    assert run.status == "completed" and run.checkpoint["done"] == 6
    assert start(db, table, OPTIONS).checkpoint["skipped"] == 6


def test_failed_sample_never_queues_the_tail_before_resume(db, client):
    table = sheet(db, 6, {"good": {"copy_input": "n"}, "bad": {"unknown": True}})
    run = start(db, table, OPTIONS)
    good, bad = [stage["id"] for stage in run.scope["stages"]]
    assert [j.column_id for j in queued(db, run)] == [good, bad] * 3
    while work_one(db):
        pass
    assert run.status == "paused" and run.checkpoint["reason"] == "early stop"
    assert run.checkpoint["unsupported"] == 3 and run.checkpoint["done"] == 3
    assert [j.column_id for j in queued(db, run)] == [good] * 3
    assert client.post(f"/runs/{run.id}/resume").is_success
    assert len(queued(db, run)) == 6
    while work_one(db):
        pass
    assert run.status == "completed" and run.checkpoint["done"] == 6
    assert run.checkpoint["unsupported"] == 6
    assert db.scalars(select(Event.type).order_by(Event.id)).all() == [
        "run.paused",
        "run.finished",
    ]


def test_blocked_rows_do_not_block_independent_work(db):
    table = sheet(
        db,
        2,
        {
            "bad": {"unknown": True},
            "ok": {"copy_input": "n"},
            "derived": {"depends_on": ["bad"], "copy_column": "bad"},
        },
    )
    run = start(db, table, OPTIONS)
    while work_one(db):
        pass
    assert run.status == "completed" and run.checkpoint["done"] == 2
    assert run.checkpoint["unsupported"] == 4
    assert len(db.scalars(select(Job)).all()) == 6


def test_old_checkpoint_drains_before_adopting_new_queue(db, client):
    table = sheet(
        db,
        4,
        {"a": {"copy_input": "n"}, "b": {"depends_on": ["a"], "copy_column": "a"}},
    )
    run = start(db, table, OPTIONS)
    assert work_one(db)
    state = run.checkpoint.copy()
    state.pop("columns")
    run.checkpoint = {**state, "stage": 0, "offset": 3, "sampled": 1, "bad": 0}
    db.commit()
    path = f"/runs/{run.id}"
    assert client.post(path + "/stop").is_success
    assert not work_one(db)
    assert client.post(path + "/resume").is_success
    assert len(queued(db, run)) == 2
    while work_one(db):
        pass
    assert run.status == "completed" and run.checkpoint["done"] == 8
    assert "columns" in run.checkpoint and "stage" not in run.checkpoint
    assert len(db.scalars(select(Job)).all()) == 8
