"""Scheduled company signals. Keep raw research off outbound events."""

import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select, true
from sqlalchemy.dialects.postgresql import insert

from shared.domains import normalize_domain
from shared.formulas import formula_value
from shared.hashing import content_hash
from shared.memory import domain_for
from shared.models import CellRun, Event, Evidence, Job, Row
from shared.seniority import is_promotion
from shared.workspaces import recipe_spec, workspace_id

DATES = re.compile(
    r"\b(?:\d{4}-\d{2}-\d{2}|[a-z]{3,9} \d{1,2},? \d{4}|\d{1,2} [a-z]{3,9} \d{4})\b",
    re.IGNORECASE,
)
MONEY = re.compile(
    r"(?:(?P<currency>USD|EUR|GBP|[$€£])\s*)?(?P<amount>\d[\d,]*(?:\.\d+)?)"
    r"(?:\s*(?P<scale>billion|million|thousand|bn|[bmk]))?\b",
    re.IGNORECASE,
)


# How long ago something can have happened and still be news.
RECENT = timedelta(days=90)
PEOPLE = ("job_change", "new_hire", "promotion")


def recent(day):
    return bool(day) and date.fromisoformat(day) >= datetime.now(UTC).date() - RECENT


def watchable(spec):
    """The kinds of event a column can be watched for."""
    if spec.get("source") == "contacts":
        return list(PEOPLE) if "apollo" in spec.get("providers", []) else []
    # An alert compares one answer that rests on one proof of its own.
    if spec.get("answers") or spec.get("depends_on"):
        return []
    if spec.get("source") in {"web", "apollo", "hunter", "pdl"}:
        yes_or_no = spec["source"] == "web" and spec.get("value_type") == "bool"
        return ["funding", "hiring", "news"] + ["question"] * yes_or_no
    return []


def event_date(quote):
    """Only use unambiguous full dates in the cited passage."""
    dates = set()
    for candidate in DATES.findall(quote):
        for fmt in ("%Y-%m-%d", "%B %d %Y", "%b %d %Y", "%d %B %Y", "%d %b %Y"):
            try:
                dates.add(datetime.strptime(candidate.replace(",", ""), fmt).date())
                break
            except ValueError:
                continue
    return dates.pop().isoformat() if len(dates) == 1 else None


def normalized(value):
    return " ".join(re.findall(r"\w+", str(value).casefold()))


def fact(kind, value):
    if isinstance(value, dict):
        value = value.get(
            {"funding": "amount", "hiring": "person", "news": "headline"}[kind], value
        )
    if kind == "funding":
        text = str(value).strip()
        for match in MONEY.finditer(text):
            currency, amount, scale = match.groups()
            if not currency and not scale and match.group() != text:
                continue
            units = {"€": "eur", "£": "gbp", "$": "usd"}
            multiplier = {"k": 3, "t": 3, "m": 6, "b": 9}.get(
                (scale or " ")[0].lower(), 0
            )
            return [
                units.get(currency, (currency or "USD").lower()),
                format(
                    Decimal(amount.replace(",", "")).scaleb(multiplier).normalize(), "f"
                ),
            ]
    return normalized(value)


def proof_for(db, result):
    if (
        len(result.evidence_ids) != 1
        or result.value is None
        or not normalized(result.value)
    ):
        return None
    proof = db.get(Evidence, result.evidence_ids[0])
    if (
        proof
        and proof.source_url.startswith(("https://", "http://"))
        and not (proof.verification or {}).get("flagged")
    ):
        return proof
    return None


def baseline(db, current, kind, proof, identity, month):
    """The initial observation and suppressed changes count as seen too."""
    history = (
        select(
            CellRun.id,
            CellRun.value,
            Evidence.source_url,
            Evidence.quote,
            Evidence.verification,
        )
        .join(Evidence, Evidence.id == CellRun.evidence_ids[0].as_integer())
        .where(
            CellRun.row_id == current.row_id,
            CellRun.column_id == current.column_id,
            CellRun.input_hash == current.input_hash,
            CellRun.scenario_id.is_(None),
            CellRun.id < current.id,
        )
        .order_by(CellRun.id.desc())
    )
    previous = None
    for old in db.execute(history):
        if (
            old.value is None
            or not normalized(old.value)
            or not old.source_url.startswith(("https://", "http://"))
            or (old.verification or {}).get("flagged")
        ):
            continue
        if kind in {"news", "hiring"} and old.source_url == proof.source_url:
            return None
        seen = (event_date(old.quote) or "")[:7]
        # A report without a date can be about the same event.
        if fact(kind, old.value) == identity and (
            not seen or not month or seen == month
        ):
            return None
        if previous is None:
            previous = old
    return previous


def qualifies(rule, old, new):
    if not rule:
        return True
    try:
        return bool(formula_value(rule, {"old": old, "new": new}))
    except (TypeError, ValueError, KeyError):
        return False


def watch(db, run, kind, previous, current):
    if workspace_id(db) != run.workspace_id:
        raise ValueError("Workspace mismatch")
    proof = proof_for(db, current)
    if not proof:
        return
    if kind == "question":
        return answered_yes(db, run, previous, current, proof)
    if previous is None:
        return
    if previous.input_hash != current.input_hash:
        return
    if kind == "new_hire":
        return new_hires(db, run, previous, current, proof)
    if kind in PEOPLE:
        return job_changes(db, run, kind, previous, current, proof)
    day = event_date(proof.quote)
    identity = fact(kind, current.value)
    previous = baseline(db, current, kind, proof, identity, (day or "")[:7])
    if not previous or not qualifies(
        run.scope.get("alert_if"), previous.value, current.value
    ):
        return
    spec = recipe_spec(db, current.recipe_version_hash)
    if spec.get("source") not in {"web", "apollo", "hunter", "pdl"}:
        return
    company = company_of(db, spec, current)
    if not company:
        return
    record(db, run, previous, current, proof, kind, company, identity, day, {})


def company_of(db, spec, current):
    fields = db.get(Row, current.row_id).inputs
    return domain_for(spec, fields) or normalized(fields.get(spec["inputs"][0]) or "")


def answered_yes(db, run, previous, current, proof):
    """A question's answer became yes. Before, it was no or could not be found."""
    day = event_date(proof.quote)
    if current.value is not True or (day and not recent(day)):
        return
    if previous is None:
        # Only a check that found nothing makes the first yes a change.
        looked = select(Job.id).where(
            Job.row_id == current.row_id,
            Job.column_id == current.column_id,
            Job.input_hash == current.input_hash,
            Job.run_id != run.id,
            Job.status == "unsupported",
        )
        if not db.scalar(looked.limit(1)):
            return
    elif previous.value is True or previous.input_hash != current.input_hash:
        return
    for quote, url in db.execute(
        select(Evidence.quote, Evidence.source_url)
        .join(CellRun, Evidence.id == CellRun.evidence_ids[0].as_integer())
        .where(
            CellRun.row_id == current.row_id,
            CellRun.column_id == current.column_id,
            CellRun.input_hash == current.input_hash,
            CellRun.scenario_id.is_(None),
            CellRun.id < current.id,
            CellRun.value == func.to_jsonb(true()),
        )
    ):
        seen = event_date(quote)
        # A report without a date can be about the same event.
        if url == proof.source_url or not seen or not day or seen[:7] == day[:7]:
            return
    if not qualifies(
        run.scope.get("alert_if"), previous.value if previous else None, True
    ):
        return
    spec = recipe_spec(db, current.recipe_version_hash)
    if company := company_of(db, spec, current):
        question = normalized(spec["prompt"])
        record(
            db, run, previous, current, proof, "question", company, question, day, {}
        )


def new_hires(db, run, previous, current, proof):
    """People who were added since the last answer. Each joined within the last weeks."""
    spec = recipe_spec(db, current.recipe_version_hash)
    domain = normalize_domain(db.get(Row, current.row_id).inputs[spec["inputs"][0]])
    for i, person in enumerate(current.value):
        if i < len(previous.value or []) or not recent(person.get("event_date")):
            continue
        if not qualifies(run.scope.get("alert_if"), None, person["title"]):
            continue
        record(
            db,
            run,
            previous,
            current,
            proof,
            "new_hire",
            domain,
            normalized(person["name"]),
            person["event_date"],
            {"index": i, "domain": domain},
        )


def position(person, domain):
    return {
        "name": person["name"],
        "title": person["title"],
        "company": person.get("company", domain),
    }


def job_changes(db, run, kind, previous, current, proof):
    if not proof_for(db, previous):
        return
    spec = recipe_spec(db, current.recipe_version_hash)
    if spec.get("source") != "contacts" or "apollo" not in spec["providers"]:
        return
    domain = normalize_domain(db.get(Row, current.row_id).inputs[spec["inputs"][0]])
    # The watch updates contacts in place, never matching a replacement by index alone.
    for i, (before, after) in enumerate(
        zip(previous.value, current.value, strict=False)
    ):
        if normalized(before["name"]) != normalized(after["name"]):
            continue
        old = position(before, domain)
        new = position(after, domain)
        if old["company"] == new["company"] and normalized(old["title"]) == normalized(
            new["title"]
        ):
            continue
        day = after.get("event_date")
        if kind == "promotion":
            if old["company"] != new["company"]:
                continue
            if not is_promotion(old["title"], new["title"]):
                continue
            # Without a date, two sources can just name the same job differently.
            if not (recent(day) if day else before.get("source") == "apollo"):
                continue
        if not qualifies(run.scope.get("alert_if"), old["title"], new["title"]):
            continue
        identity = [normalized(new["name"]), new["company"], normalized(new["title"])]
        record(
            db,
            run,
            previous,
            current,
            proof,
            kind,
            domain,
            identity,
            day,
            {"index": i, "domain": domain},
        )


def record(db, run, previous, current, proof, kind, company, identity, day, details):
    mode = run.scope.get("test_mode", False)
    key = content_hash([mode, company, kind, identity, (day or "")[:7]])
    payload = {
        "table_id": run.table_id,
        "run_id": run.id,
        "column_id": current.column_id,
        "row_id": current.row_id,
        "previous_result": previous.id if previous else None,
        "current_result": current.id,
        "signal": kind,
        "event_date": day,
        "observed_at": proof.fetched_at.isoformat(),
        "evidence_id": proof.id,
        "test_mode": mode,
    }
    db.execute(
        insert(Event)
        .values(
            workspace_id=run.workspace_id,
            type="alert.raised",
            payload=payload,
            signal_key=key,
            signal_source={
                "url": proof.source_url,
                "provider": proof.provider,
                **details,
            },
        )
        .on_conflict_do_nothing(constraint="uq_workspace_signal")
    )
