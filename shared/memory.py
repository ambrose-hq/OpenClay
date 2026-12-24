"""Company observations live independently of tables, jobs and response caching."""

from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from sqlalchemy import delete, func, select

from shared.domains import normalize_domain
from shared.hashing import content_hash, input_hash
from shared.models import CompanyFact, Evidence
from shared.sandbox import enabled
from shared.workspaces import recipe_spec, workspace_id

# Their answers depend on more than the company, so other tables cannot reuse them.
NOT_SHARED = {
    "ai",
    "answer",
    "calculated",
    "contacts",
    "http",
    "input",
    "lookup",
    "reoon",
}


def shared(spec):
    return (
        spec.get("type") == "research"
        and spec.get("source") not in NOT_SHARED
        and not spec.get("answers")
        and not spec.get("depends_on")
        and len(spec["inputs"]) == 1
    )


def question_hash(spec, params):
    return content_hash(
        {
            "prompt": " ".join(spec.get("prompt", "").split()),
            "field": spec.get("field"),
            "value_type": spec["value_type"],
            "sources": spec.get("waterfall", [spec["source"]]),
            "provider": spec.get("provider"),
            "model": spec.get("model"),
            "checker": spec.get("checker", False),
            "params": params,
            **{k: spec[k] for k in ("checker_provider", "checker_model") if k in spec},
        }
    )


def domain_for(spec, fields):
    if not shared(spec):
        return None
    target = fields.get(spec["inputs"][0])
    if isinstance(target, str):
        try:
            target = target.strip()
            parts = urlsplit(target if "://" in target else "//" + target)
            if parts.path not in ("", "/") or "?" in target or "#" in target:
                return None
            return normalize_domain(target)
        except ValueError:
            return None
    return None


def remember(db, spec, params, fields, evidence, test_mode):
    domain = domain_for(spec, fields)
    if not domain:
        return
    record = CompanyFact(
        domain=domain,
        question_hash=question_hash(spec, params),
        fact_key=evidence.fact_key,
        value_type=evidence.value_type,
        value=evidence.value,
        source_url=evidence.source_url,
        quote=evidence.quote,
        provider=evidence.provider,
        model=spec.get("model"),
        verification=evidence.verification,
        fetched_at=evidence.fetched_at,
        cost=evidence.cost,
        test_mode=test_mode,
        kind="researched",
    )
    db.add(record)
    db.flush()
    evidence.company_fact_id = record.id


def recover_question(spec, original, column, row):
    """Only reconstruct forgotten observations with a matching historical digest."""
    domain = domain_for(spec, row.inputs)
    if not domain or spec.get("depends_on"):
        return None
    version = original.recipe_version_hash
    fields = {name: row.inputs.get(name) for name in spec["inputs"]}
    candidates = [column.params]
    candidates.extend(
        rule["params"]
        for rule in column.segment_rules
        if rule["recipe_version_hash"] == version
    )
    for params in candidates:
        for test in (False, True):
            recipe = content_hash(["test", version]) if test else version
            digest = input_hash(recipe, fields, {}, spec.get("model"), params)
            if digest == original.input_hash:
                return domain, question_hash(spec, params), test
    return None


def correction(db, original, current, item, column, row):
    if column.kind != "research":
        return
    if current and current.corrected:
        db.execute(
            delete(CompanyFact).where(
                CompanyFact.workspace_id == workspace_id(db),
                CompanyFact.correction_id == current.id,
            )
        )
    if not item.corrected:
        return
    spec = recipe_spec(db, item.recipe_version_hash)
    # They cite the facts they were made from. Those facts were not corrected.
    if not shared(spec):
        return
    if original:
        source = db.scalar(
            select(CompanyFact)
            .join(Evidence, Evidence.company_fact_id == CompanyFact.id)
            .where(
                Evidence.id.in_(original.evidence_ids),
                CompanyFact.workspace_id == workspace_id(db),
            )
        )
        if source:
            domain, key, mode = source.domain, source.question_hash, source.test_mode
        else:
            recovered = recover_question(spec, original, column, row)
            if not recovered:
                return
            domain, key, mode = recovered
    else:
        domain = domain_for(spec, row.inputs)
        if not domain:
            return
        key, mode = question_hash(spec, column.params), enabled(db)
    db.add(
        CompanyFact(
            domain=domain,
            question_hash=key,
            test_mode=mode,
            fact_key=spec["fact_key"],
            value_type=spec["value_type"],
            value=item.value,
            source_url="workspace:correction",
            quote="Corrected by a workspace user",
            provider="workspace",
            fetched_at=datetime.now(UTC),
            cost=0,
            kind="corrected",
            correction_id=item.id,
        )
    )


def observations(db, test_mode):
    """Return only the preferred observation per company and semantic question."""
    key = (CompanyFact.domain, CompanyFact.question_hash)
    return (
        select(CompanyFact)
        .where(
            CompanyFact.workspace_id == workspace_id(db),
            CompanyFact.test_mode == test_mode,
        )
        .distinct(*key)
        .order_by(
            *key,
            (CompanyFact.kind == "corrected").desc(),
            CompanyFact.fetched_at.desc(),
            CompanyFact.id.desc(),
        )
    )


def matching(db, spec, params, rows, mode, days=30):
    """Batch lookup for planning. The worker checks again under a transaction lock."""
    if (
        not days
        or spec.get("type") != "research"
        or spec.get("source") in {"input", "contacts"}
    ):
        return {}
    domains = {r.id: domain_for(spec, r.inputs) for r in rows}
    choices = list(set(domains.values()) - {None})
    found = {}
    for offset in range(0, len(choices), 2000):
        query = eligible(db, spec, params, mode, days).where(
            CompanyFact.domain.in_(choices[offset : offset + 2000])
        )
        found.update((f.domain, f) for f in db.scalars(query))
    return {rid: found[d] for rid, d in domains.items() if d in found}


def eligible(db, spec, params, mode, days):
    return observations(db, mode).where(
        CompanyFact.question_hash == question_hash(spec, params),
        (CompanyFact.kind == "corrected")
        | (CompanyFact.fetched_at >= datetime.now(UTC) - timedelta(days=days)),
    )


def lookup(db, spec, params, fields, mode, days):
    domain = domain_for(spec, fields)
    if not domain or not days:
        return None
    # Serialize only workers researching the same company question. Commit releases
    # the lock. The waiting worker rechecks the committed observation before billing.
    identity = content_hash(
        [workspace_id(db), domain, question_hash(spec, params), mode]
    )
    db.execute(select(func.pg_advisory_xact_lock(int(identity[:15], 16))))
    return db.scalar(
        eligible(db, spec, params, mode, days).where(CompanyFact.domain == domain)
    )


def needs_update(current, preferred):
    if not current or current.corrected:
        return False
    reused = (current.change or {}).get("memory", {})
    if preferred and preferred.kind == "corrected":
        return reused.get("id") != preferred.id
    return reused.get("kind") == "corrected"


def provenance(record):
    return {
        "id": record.id,
        "kind": record.kind,
        "fetched_at": record.fetched_at.isoformat(),
    }


def copy_fact(db, record, row, run, spec):
    fact = Evidence(
        table_id=row.table_id,
        row_id=row.id,
        fact_key=spec["fact_key"],
        value_type=record.value_type,
        value=record.value,
        source_url=record.source_url,
        quote=record.quote,
        provider=record.provider,
        fetched_at=record.fetched_at,
        verification=record.verification,
        cost=0,
        research_run_id=run.id,
        company_fact_id=record.id,
        from_memory=True,
    )
    db.add(fact)
    db.flush()
    return record.value, [fact.id]
