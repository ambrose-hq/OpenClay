"""One transaction per cell. Provider receipts survive a rollback of that transaction."""

import logging
import random
import time
from decimal import ROUND_UP, Decimal

from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from shared import lookups, reasons
from shared.calculation import answer
from shared.changes import explain
from shared.credentials import CredentialError
from shared.events import changed, end_run
from shared.models import CellRun, Column, Job, Receipt, Row, Run, UsageCharge
from shared.provider_runtime import Disallowed, LostResponse, ProviderError, Result
from shared.runs import (
    SegmentConflict,
    allowed,
    enqueue,
    inputs,
    latest,
    reserved,
    row_stage,
    stale,
)
from shared.sandbox import ProviderMode
from shared.similar import examples
from shared.usage import DailyLimit, MonthlyLimit, provider_for, reserve, settle
from shared.workspaces import recipe_spec, workspace_scope
from worker.ai import ai_cell
from worker.http import http_cell
from worker.reasoning import judge
from worker.research import Unsupported, company_domain, one_answer, research

log = logging.getLogger(__name__)


# FullEnrich asks for at least five minutes between checks on a search.
CHECK_AFTER = 300
GIVE_UP_AFTER = 3600


class Pause(Exception):
    pass


class Wait(Exception):
    """A provider is still working on this job. Leave it pending and do others."""


class Meter(ProviderMode):
    """Reserve before dispatch. Never silently repeat an ambiguous paid request."""

    start_cost = Decimal(0)  # Receipts from an earlier attempt belong to this cell too.

    def __init__(self, db, run, job):
        self.daily_required = None
        self.memory = None
        self.people = None
        self.refresh_before = run.scope.get("refresh_before")
        self.test_mode = run.scope.get("test_mode", False)
        self.bind = db.get_bind()
        self.workspace_id = job.workspace_id
        self.job_id = job.id
        self.run_id = run.id
        self.limit = Decimal(run.scope["cell_budget"])
        self.entries = {
            r.step: r for r in db.scalars(select(Receipt).filter_by(job_id=job.id))
        }

    @property
    def cost(self):
        return sum((r.cost for r in self.entries.values()), Decimal(0))

    def affords(self, step, ceiling):
        return step in self.entries or self.cost + ceiling <= self.limit

    def ledger(self):
        """A separate transaction, so receipts survive a rollback of the cell."""
        return Session(
            self.bind,
            info={
                "workspace_id": self.workspace_id,
                "refresh_before": self.refresh_before,
            },
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )

    def call(self, step, ceiling, action):
        if step in self.entries:
            item = self.entries[step]
            if item.result is None:
                raise Pause("unconfirmed provider charge")
            if item.result.get("_failed"):
                failed = Disallowed if item.result.get("_disallowed") else ProviderError
                # An outcome means that a person settled a reply that never arrived.
                why = item.result.get("_why") or (
                    f"no_answer:{provider_for(step, self.provider)}"
                    if "outcome" in item.result
                    else None
                )
                raise failed("Previously failed", item.cost, why)
            return Result(item.result, item.cost)
        if ceiling < 0:
            raise ValueError("Invalid cost ceiling")
        # The independent transaction records the provider result even if the worker
        # dies before writing the cell. The job lock excludes other consumers.
        with self.ledger() as ledger:
            ceiling = ceiling.quantize(Decimal("0.00000001"), rounding=ROUND_UP)
            receipt = Receipt(job_id=self.job_id, step=step, cost=ceiling)
            charge = None
            if ceiling:
                # Hold the run lock only while checking and committing a reservation.
                run = ledger.get(Run, self.run_id, with_for_update={"key_share": True})
                if run.status != "running":
                    raise Pause("stopped")
                outstanding = reserved(ledger, run.id)
                if self.cost + ceiling > self.limit:
                    raise Pause("cell budget")
                if (
                    Decimal(run.checkpoint["spent"]) + outstanding + ceiling
                    > run.budget
                ):
                    if run.scope.get("automatic"):
                        self.daily_required = ceiling
                        raise Pause("daily budget")
                    raise Pause("budget")
                try:
                    charge = reserve(
                        ledger,
                        self.column_name,
                        provider_for(step, self.provider),
                        ceiling,
                        self.job_id,
                        step,
                        run.table_id if run.scope.get("automatic") else None,
                    )
                except DailyLimit:
                    self.daily_required = ceiling
                    raise Pause("daily budget") from None
                except MonthlyLimit:
                    raise Pause("monthly cap") from None
                ledger.add(receipt)
                ledger.commit()
                self.entries[step] = receipt
            try:
                result = action(ledger)
            except CredentialError:
                if ceiling:
                    if charge is not None:
                        ledger.delete(charge)
                    ledger.delete(receipt)
                    ledger.commit()
                    self.entries.pop(step)
                raise
            except LostResponse:
                if ceiling:
                    raise Pause("unconfirmed provider charge") from None
                raise
            except ProviderError as error:
                settle(charge, error.cost)
                receipt.cost = error.cost
                receipt.result = {"_failed": True}
                if isinstance(error, Disallowed):
                    receipt.result["_disallowed"] = True
                if error.why:  # A code, never the message.
                    receipt.result["_why"] = error.why
                ledger.add(receipt)
                ledger.commit()
                self.entries[step] = receipt
                raise
            if not 0 <= result.cost <= ceiling:
                raise Pause("provider exceeded reservation")
            settle(charge, result.cost)
            receipt.result = result.data
            receipt.cost = result.cost
            ledger.add(receipt)
            ledger.commit()
            self.entries[step] = receipt
            return result

    def collect(self, step, action):
        """Finish work that `call` started, which the provider does in its own time.

        The receipt holds the provider's id and the full price, so a restart asks about
        the same work and never pays for it again. Between checks no worker is held.
        """
        with self.ledger() as ledger:
            receipt = ledger.get(Receipt, (self.job_id, step))
            state, now = receipt.result, time.time()
            give_up = state.get("_give_up_at", now + GIVE_UP_AFTER)
            result = None
            if "_check_at" in state:  # Otherwise the work has only just started.
                try:
                    result = action(ledger)
                except (ProviderError, CredentialError):
                    pass  # Not ready, or out of reach. Reading it again is free.
            if result is None and now < give_up:
                times = {"_check_at": now + CHECK_AFTER, "_give_up_at": give_up}
                receipt.result = {**state, **times}
                ledger.commit()
                raise Wait
            if result is None:  # Assume we were charged.
                receipt.result = {"_failed": True}
            else:
                receipt.result = result.data
                receipt.cost = min(receipt.cost, result.cost)
            settle(
                ledger.scalar(
                    select(UsageCharge).filter_by(job_id=self.job_id, step=step)
                ),
                receipt.cost,
            )
            ledger.commit()
            self.entries[step] = receipt
            if result is None:
                raise ProviderError("No result in time", receipt.cost)
            return Result(receipt.result, receipt.cost)


def evaluate(spec, params, fields, parents, meter):
    """Minimal built-ins for the queue. Research and reasoning extend this function."""
    if "copy_input" in spec:
        return fields[spec["copy_input"]], "formula"
    if "copy_column" in spec:
        return parents[spec["copy_column"]].value, "formula"
    if "company_field" in spec:
        domain = company_domain(fields.get(spec["domain_input"]))
        result = meter.call(
            "company", meter.price("pdl"), lambda s: meter.providers(s).company(domain)
        )
        value = result.data.get(spec["company_field"])
        if not result.data.get("match") or value is None:
            raise Unsupported
        return value, "refresh"
    raise Unsupported


def work_one(db: Session, execute=evaluate):
    waiting = select(Receipt.job_id).where(
        Receipt.job_id == Job.id,
        Receipt.result["_check_at"].as_float() > time.time(),
    )
    running = db.execute(
        select(Run.workspace_id, Run.id).where(Run.status == "running").order_by(Run.id)
    ).all()
    # Pick a workspace at random, so one customer's long run cannot hold up the others.
    turn = {workspace: random.random() for workspace, _ in running}
    for _, run_id in sorted(running, key=lambda run: turn[run[0]]):
        # NO KEY UPDATE permits FK checks by the independent receipt writer.
        job = db.scalar(
            select(Job)
            .join(Run)
            .where(
                Job.run_id == run_id,
                Run.status == "running",
                Job.status == "pending",
                ~waiting.exists(),
            )
            .order_by(Job.id)
            .with_for_update(of=Job, skip_locked=True, key_share=True)
            .limit(1)
        )
        if job:
            break
    else:
        return False
    with workspace_scope(db, job.workspace_id):
        try:
            with db.begin_nested():
                return process_job(db, job, execute)
        except OperationalError:
            raise  # The database is unavailable or busy. Leave the job for a retry.
        except Exception as error:
            # One bad value must fail its own cell, never the worker or the queue.
            # Log only the type: the message can hold customer data.
            log.error("Job %s failed: %s", job.id, type(error).__name__)
            run = db.get(Run, job.run_id)
            job.status = "failed"
            job.reason = "Could not process this value"
            return finish(db, run, job, Meter(db, run, job).cost)


def process_job(db, job, execute):
    run = db.get(Run, job.run_id)
    planned = next(
        stage for stage in run.scope["stages"] if stage["id"] == job.column_id
    )
    row = db.get(Row, job.row_id)
    column = db.get(Column, job.column_id)
    meter = Meter(db, run, job)
    pause = None
    try:
        if (
            column.recipe_version_hash != planned["version"]
            or column.run_if != planned.get("run_if")
            or column.params != planned["params"]
            or column.segment_rules != planned.get("segment_rules", [])
        ):
            raise Pause("inputs changed; start a new run")
        stage = row_stage(planned, row)
        spec = recipe_spec(db, stage["version"])
        meter.column_name = column.name
        meter.provider = spec.get("provider")
        history = latest(
            db,
            [row.id],
            [
                column.id,
                *stage["deps"].values(),
                *planned.get("condition_deps", {}).values(),
            ],
        ).get(row.id, {})
        if planned.get("run_if"):
            blocked_conditions = set(
                db.execute(
                    select(Job.row_id, Job.column_id).where(
                        Job.run_id == run.id,
                        Job.row_id == row.id,
                        Job.column_id.in_(planned["condition_deps"].values()),
                        Job.status.in_(["failed", "unsupported"]),
                    )
                )
            )
            if not allowed(planned, row, history, blocked_conditions):
                job.status = "skipped"
                return finish(db, run, job, meter.cost)
        provenance = {}
        if spec.get("source") == "lookup":
            found = lookups.matches(
                db, spec, [row], {row.id: history}, stage["deps"]
            ).get(row.id)
            stage = lookups.bind(stage, found)
        digest, fields, parents = inputs(row, stage, spec, history)
        if digest != job.input_hash and ("formula" in spec or "calculation" in spec):
            # A failed refresh can leave an earlier result in the grid.
            # Exclude exactly the same blocked observations as the planner.
            blocked = set(
                db.execute(
                    select(Job.row_id, Job.column_id).where(
                        Job.run_id == run.id,
                        Job.row_id == row.id,
                        Job.column_id.in_(stage["deps"].values()),
                        Job.status.in_(["failed", "unsupported"]),
                    )
                )
            )
            digest, fields, parents = inputs(row, stage, spec, history, blocked)
        if digest != job.input_hash:
            raise Pause("inputs changed; start a new run")
        if column.id in history and (
            history[column.id].corrected
            or (
                "selected_rows" not in planned
                and spec.get("type") != "research"
                and history[column.id].input_hash == digest
                and not stale(run, history[column.id])
            )
            # Writing it again from the same facts would only cost money.
            or (
                "selected_rows" not in planned
                and spec.get("source") in ("ai", "answer", "calculated")
                and history[column.id].input_hash == digest
            )
        ):
            job.status = "skipped"
        else:
            citations = []
            if spec.get("source") == "lookup":
                mode = "formula"
                value = (
                    found["value"]
                    if found
                    else (0 if spec["mode"] == "count" else None)
                )
                proof = lookups.copy_proof(db, run, row, found) if found else []
                citations = sorted(
                    {*proof, *(i for p in parents.values() for i in p.evidence_ids)}
                )
                provenance = {
                    "lookup": {
                        "table_id": spec["source_table_id"],
                        "row_ids": found["rows"] if found else [],
                        "source_evidence_ids": found["proof"] if found else [],
                    }
                }
            elif spec.get("source") == "http":
                value, citations = http_cell(db, run, row, spec, fields, parents, meter)
                mode = "refresh"
            elif "calculation" in spec:
                facts = {**fields, **{k: p.value for k, p in parents.items()}}
                value, mode = answer(spec, facts), "formula"
                if value is None:
                    raise Unsupported
                citations = sorted(
                    {i for p in parents.values() for i in p.evidence_ids}
                )
            elif spec.get("source") == "answer":
                value, citations = one_answer(db, spec, parents)
                mode = "formula"
            elif spec.get("source") == "ai":
                value, citations = ai_cell(spec, fields, parents, meter)
                mode = "replay"
            elif spec.get("type") == "research":
                known = {**fields, **{k: p.value for k, p in parents.items()}}
                value, citations = research(
                    db, run, row, spec, known, meter, stage["params"]
                )
                used = {i for p in parents.values() for i in p.evidence_ids}
                citations = sorted({*citations, *used})
                mode = "refresh"
            elif spec.get("type") == "reasoning":
                citations = sorted(
                    {i for parent in parents.values() for i in parent.evidence_ids}
                )
                facts = {k: p.value for k, p in parents.items()}
                value, mode = judge(
                    spec,
                    stage["params"],
                    facts,
                    meter,
                    examples(db, row, column.name, facts, spec, stage["version"]),
                )
            else:
                value, mode = execute(spec, stage["params"], fields, parents, meter)
            result = CellRun(
                change={
                    **explain(
                        db,
                        history.get(column.id),
                        citations,
                        bool(meter.refresh_before),
                    ),
                    **provenance,
                    **({"memory": meter.memory} if meter.memory else {}),
                    # Who was seen in a role, to notice someone new.
                    **({"people": meter.people} if meter.people is not None else {}),
                },
                table_id=row.table_id,
                row_id=row.id,
                column_id=column.id,
                input_hash=digest,
                recipe_version_hash=stage["version"],
                segment=stage.get("segment"),
                value=value,
                mode=mode,
                model=spec.get("model"),
                evidence_ids=citations,
                cost=meter.cost,
            )
            db.add(result)
            if meter.refresh_before:
                db.flush()
                changed(db, run, history.get(column.id), result)
            job.status = "done"
    except Wait:
        return True
    except Pause as exc:
        pause = str(exc)
    except SegmentConflict as exc:
        job.status = "failed"
        job.reason = str(exc)
    except Unsupported as exc:
        job.status = "unsupported"
        job.reason = exc.why
    except (ProviderError, CredentialError, KeyError, TypeError, ValueError) as exc:
        job.status = "failed"
        job.reason = getattr(exc, "why", None) or reasons.OTHER
    return finish(
        db, run, job, meter.cost, pause, meter.memory is not None, meter.daily_required
    )


def free(spec):
    """Whether the column only reads what the table already holds."""
    sources = spec.get("waterfall", [spec.get("source")])
    return "formula" in spec or (
        set(sources) <= {"input", "answer", "calculated", "lookup"}
        and not spec.get("checker")
    )


def finish(db, run, job, cost, pause=None, memory_hit=False, daily_required=None):
    """Count one finished job towards its run, or pause the run."""
    db.flush()
    db.refresh(run, with_for_update={"key_share": True})
    state = run.checkpoint.copy()
    state["reserved"] = str(reserved(db, run.id))
    if pause:
        if daily_required and run.status == "running":
            state["daily_required"] = str(daily_required)
        end_run(db, run, state, pause_reason=pause)
        run.checkpoint = state
        return True
    if memory_hit and job.status == "done":
        state["memory_hits"] = state.get("memory_hits", 0) + 1
    state[job.status] += 1
    if job.status == "failed":
        reasons.count(state, job.reason)
    state.update(spent=str(Decimal(state["spent"]) + cost))
    if "columns" in state:
        key = str(job.column_id)
        cursor = state["columns"][key].copy()
        state["columns"] = {**state["columns"], key: cursor}
        cursor["pending"] -= 1
        drained = cursor["pending"] == 0
    else:
        # In-flight jobs created before per-column checkpoints.
        cursor = state
        drained = not db.scalar(
            select(Job.id).filter_by(run_id=run.id, status="pending").limit(1)
        )
    if cursor["sampled"] < run.scope["sample_size"]:
        cursor["sampled"] += 1
        cursor["bad"] += int(job.status in ("failed", "unsupported"))
        if (
            cursor["sampled"] == run.scope["sample_size"]
            and cursor["bad"] / cursor["sampled"] > run.scope["failure_threshold"]
            # Blanks in a free column waste no money, so there is nothing to stop.
            and not free(
                recipe_spec(db, db.get(Column, job.column_id).recipe_version_hash)
            )
        ):
            end_run(db, run, state, pause_reason="early stop")
    run.checkpoint = state
    if run.status == "running" and drained:
        enqueue(db, run)
    db.flush()
    return True
