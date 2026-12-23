"""Company observations live independently of tables, jobs and response caching."""

from datetime import UTC, datetime

from sqlalchemy import delete, select

from shared.domains import normalize_domain
from shared.hashing import content_hash
from shared.models import CompanyFact, Evidence
from shared.sandbox import enabled
from shared.workspaces import recipe_spec, workspace_id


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
        }
    )


def domain_for(spec, fields):
    if spec.get("type") != "research" or spec.get("source") in {"contacts", "input"}:
        return None
    target = fields.get(spec["inputs"][0])
    if isinstance(target, str):
        try:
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
    if original:
        source = db.scalar(
            select(CompanyFact)
            .join(Evidence, Evidence.company_fact_id == CompanyFact.id)
            .where(
                Evidence.id.in_(original.evidence_ids),
                CompanyFact.workspace_id == workspace_id(db),
            )
        )
        if not source:
            return
        domain, key, mode = source.domain, source.question_hash, source.test_mode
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
