"""Read live answers in a second workspace-scoped table. No provider access."""

from sqlalchemy import any_, func, literal_column, select
from sqlalchemy.orm import aliased

from shared.hashing import content_hash
from shared.models import Cell, CellRun, Evidence, Row


def matches(db, spec, rows, history, deps):
    """Fetch the relevant source keys once for each batch of destination rows."""
    if spec.get("source") != "lookup":
        return {}
    keys = {}
    for row in rows:
        key = None
        if spec.get("depends_on"):
            cell = history.get(row.id, {}).get(deps[spec["depends_on"][0]])
            key = cell.value if cell else None
        else:
            key = row.inputs.get(spec["inputs"][0])
        if key is not None and str(key).strip():
            keys[row.id] = str(key).strip().lower()
    if not keys:
        return {}
    stmt = select(Row.id).where(Row.table_id == spec["source_table_id"])

    def field(role):
        nonlocal stmt
        name = spec[role + "_field"]
        column = spec.get(role + "_column_id")
        if not column:
            return Row.inputs[name].astext
        pointer, answer = aliased(Cell), aliased(CellRun)
        stmt = (
            stmt.outerjoin(
                pointer, (pointer.row_id == Row.id) & (pointer.column_id == column)
            )
            .outerjoin(answer, answer.id == pointer.latest_run_id)
            .add_columns(answer.evidence_ids.label(role + "_proof"))
        )
        return answer.value

    key = field("match")
    if spec.get("match_column_id"):
        key = key.op("#>>")(literal_column("'{}'::text[]"))
    key = func.lower(func.btrim(key))
    count = spec["mode"] == "count"
    if not count:
        value = field("value")
        stmt = stmt.add_columns(value.label("answer_value"))
    stmt = (
        stmt.where(key == any_(list(set(keys.values()))))
        .add_columns(key.label("matched"))
        .order_by(Row.id)
    )
    found = {}
    for record in db.execute(stmt):
        k = record.matched
        if k in found and not count:
            continue
        result = found.setdefault(k, {"value": 0, "rows": [], "proof": []})
        result["value"] = result["value"] + 1 if count else record.answer_value
        result["rows"].append(record.id)
        for role in ("match", "value"):
            result["proof"].extend(getattr(record, role + "_proof", None) or [])
    return {rid: found[k] for rid, k in keys.items() if k in found}


def bind(stage, result):
    return {**stage, "lookup_hash": content_hash(result)}


def copy_proof(db, run, row, result):
    # Immutable evidence links are row-local. Preserve the original IDs in
    # change.lookup, and snapshot the proof so deleting the source is safe.
    originals = set(result["proof"])
    copies = []
    for e in (
        db.scalars(
            select(Evidence)
            .where(Evidence.id == any_(list(originals)))
            .order_by(Evidence.id)
        )
        if originals
        else ()
    ):
        copy = Evidence(
            table_id=row.table_id,
            row_id=row.id,
            research_run_id=run.id,
            fact_key=e.fact_key,
            value=e.value,
            value_type=e.value_type,
            source_url=e.source_url,
            provider=e.provider,
            quote=e.quote,
            verification=e.verification,
            fetched_at=e.fetched_at,
            cost=0,
        )
        db.add(copy)
        copies.append(copy)
    if len(copies) != len(originals):
        raise ValueError("Source changed during lookup")
    db.flush()
    return [e.id for e in copies]
