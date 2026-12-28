"""Fill one cell from a customer's own web API."""

from datetime import UTC, datetime
from decimal import Decimal
from urllib.parse import urlsplit

from shared.http_column import Blank, call, convert, pick, shown
from shared.models import Evidence
from shared.provider_runtime import Result
from shared.sandbox import Synthetic
from worker.research import Unsupported, typed


def http_cell(db, run, row, spec, fields, parents, meter):
    values = {**fields, **{name: p.value for name, p in parents.items()}}
    request, path, kind = spec["request"], spec["path"], spec["value_type"]
    cost = Decimal(0) if meter.test_mode else Decimal(spec["cost"])
    try:
        url = shown(request, values)["url"]  # Blank values stop here, before any cost.
        if meter.test_mode:
            raw = Synthetic().http(url, kind)
        else:

            def ask(session):
                result = call(session, request, values, cost)
                return Result({"value": pick(result.data["reply"], path)}, result.cost)

            raw = meter.call("http", cost, ask).data["value"]
    except Blank:
        raise Unsupported from None
    value = typed(kind, convert(raw, kind))
    quote = f"{path}: {convert(value, 'string')}" if path else convert(value, "string")
    fact = Evidence(
        table_id=row.table_id,
        row_id=row.id,
        fact_key=spec["fact_key"],
        value_type=kind,
        value=value,
        # Proof can be shared, and the rest of an address can hold a secret.
        source_url="https://" + urlsplit(url).hostname,
        quote=quote[:2000],
        provider="test" if meter.test_mode else "http",
        fetched_at=datetime.now(UTC),
        cost=meter.cost,
        research_run_id=run.id,
    )
    db.add(fact)
    db.flush()
    parents_used = {i for p in parents.values() for i in p.evidence_ids}
    return value, sorted({fact.id, *parents_used})
