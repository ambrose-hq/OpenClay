"""One transaction per cell. Provider receipts survive a rollback of that transaction."""

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from shared.credentials import CredentialError
from shared.models import CellRun, Column, Job, Receipt, RecipeVersion, Row, Run
from shared.provider_runtime import ProviderError, Result, price
from shared.providers import Providers
from shared.runs import enqueue, inputs, latest
from worker.reasoning import judge
from worker.research import Unsupported, research


class Pause(Exception):
    pass


class Meter:
    """Reserve before dispatch. Never silently repeat an ambiguous paid request."""

    def __init__(self, db, run, job):
        self.bind = db.get_bind()
        self.job_id = job.id
        self.limit = min(
            Decimal(run.scope["cell_budget"]),
            Decimal(run.budget) - Decimal(run.checkpoint["spent"]),
        )
        self.entries = {
            r.step: r for r in db.scalars(select(Receipt).filter_by(job_id=job.id))
        }

    @property
    def cost(self):
        return sum((r.cost for r in self.entries.values()), Decimal(0))

    def call(self, step, ceiling, action):
        if step in self.entries:
            item = self.entries[step]
            if item.result is None:
                raise Pause("unconfirmed provider charge")
            return Result(item.result, item.cost)
        if ceiling < 0:
            raise ValueError("Invalid cost ceiling")
        # The independent transaction records the provider result even if the worker
        # dies before writing the cell. The job lock excludes other consumers.
        with Session(
            self.bind, expire_on_commit=False, join_transaction_mode="create_savepoint"
        ) as ledger:
            receipt = Receipt(job_id=self.job_id, step=step, cost=ceiling)
            if ceiling:
                if self.cost + ceiling > self.limit:
                    raise Pause("budget")
                ledger.add(receipt)
                ledger.commit()
                self.entries[step] = receipt
            try:
                result = action(ledger)
            except CredentialError:
                if ceiling:
                    ledger.delete(receipt)
                    ledger.commit()
                    self.entries.pop(step)
                raise
            except ProviderError:
                if ceiling:
                    raise Pause("unconfirmed provider charge") from None
                raise
            if not 0 <= result.cost <= ceiling:
                raise Pause("provider exceeded reservation")
            receipt.result = result.data
            receipt.cost = result.cost
            ledger.add(receipt)
            ledger.commit()
            self.entries[step] = receipt
            return result


def evaluate(spec, params, fields, parents, meter):
    """Minimal built-ins for the queue. Research and reasoning extend this function."""
    if "copy_input" in spec:
        return fields[spec["copy_input"]], "formula"
    if "copy_column" in spec:
        return parents[spec["copy_column"]].value, "formula"
    if "company_field" in spec:
        domain = fields[spec["domain_input"]]
        result = meter.call(
            "company", price("pdl"), lambda s: Providers(s).company(domain)
        )
        value = result.data.get(spec["company_field"])
        if not result.data.get("match") or value is None:
            raise Unsupported
        return value, "refresh"
    raise Unsupported


def work_one(db: Session, execute=evaluate):
    # Serialize budgets within a run. Other workers can claim other runs.
    run = db.scalar(
        select(Run)
        .filter_by(status="running")
        .order_by(Run.id)
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if run is None:
        return False
    job = db.scalar(
        select(Job)
        .filter_by(run_id=run.id, status="pending")
        .order_by(Job.id)
        .with_for_update(skip_locked=True, key_share=True)
        .limit(1)
    )
    if job is None:
        enqueue(db, run)
        return True
    state = run.checkpoint.copy()
    stage = run.scope["stages"][state["stage"]]
    spec = db.get(RecipeVersion, stage["version"]).spec
    row = db.get(Row, job.row_id)
    column = db.get(Column, job.column_id)
    history = latest(db, [row.id], [column.id, *stage["deps"].values()]).get(row.id, {})
    digest, fields, parents = inputs(row, stage, spec, history)
    meter = Meter(db, run, job)
    try:
        if (
            digest != job.input_hash
            or column.recipe_version_hash != stage["version"]
            or column.params != stage["params"]
        ):
            raise Pause("inputs changed; start a new run")
        if column.id in history and history[column.id].input_hash == digest:
            job.status = "skipped"
        else:
            citations = []
            if spec.get("type") == "research":
                value, citations = research(
                    db, run, row, spec, fields, meter, stage["params"]
                )
                mode = "refresh"
            elif spec.get("type") == "reasoning":
                citations = sorted(
                    {i for parent in parents.values() for i in parent.evidence_ids}
                )
                value, mode = judge(
                    spec,
                    stage["params"],
                    {k: p.value for k, p in parents.items()},
                    meter,
                )
            else:
                value, mode = execute(spec, stage["params"], fields, parents, meter)
            db.add(
                CellRun(
                    table_id=row.table_id,
                    row_id=row.id,
                    column_id=column.id,
                    input_hash=digest,
                    recipe_version_hash=stage["version"],
                    value=value,
                    mode=mode,
                    model=spec.get("model"),
                    evidence_ids=citations,
                    cost=meter.cost,
                )
            )
            job.status = "done"
    except Pause as exc:
        run.status = "paused"
        run.checkpoint = {**state, "reason": str(exc), "reserved": str(meter.cost)}
        return True
    except Unsupported:
        job.status = "unsupported"
    except (ProviderError, CredentialError, KeyError, TypeError, ValueError):
        job.status = "failed"

    state[job.status] += 1
    state.update(spent=str(Decimal(state["spent"]) + meter.cost), reserved="0")
    if state["sampled"] < run.scope["sample_size"]:
        state["sampled"] += 1
        state["bad"] += int(job.status in ("failed", "unsupported"))
        if (
            state["sampled"] == run.scope["sample_size"]
            and state["bad"] / state["sampled"] > run.scope["failure_threshold"]
        ):
            run.status = "paused"
            state["reason"] = "early stop"
    run.checkpoint = state
    db.flush()
    if run.status == "running" and not db.scalar(
        select(Job.id).filter_by(run_id=run.id, status="pending").limit(1)
    ):
        enqueue(db, run)
    return True
