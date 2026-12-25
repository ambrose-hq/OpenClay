"""Follow named contacts, and notice who is new in a role."""

from collections import Counter
from decimal import Decimal

from sqlalchemy import select

from shared.contacts import MATCH, SEARCH
from shared.domains import normalize_domain
from shared.models import CellRun, Job
from shared.runs import latest
from shared.signals import normalized, recent
from worker.contacts import add_mobiles, check_emails, find_contacts

# People looked for in a role. The search itself is free.
MOST = 25


def watched_contacts(db, run, spec, fields, meter):
    kinds = {s["column_id"]: s["kind"] for s in run.scope.get("signals", [])}
    if not kinds or "apollo" not in spec["providers"]:
        return None
    job = db.get(Job, meter.job_id)
    kind = kinds.get(job.column_id)
    if kind not in ("job_change", "promotion", "new_hire"):
        return None
    previous = (
        latest(db, [job.row_id], [job.column_id]).get(job.row_id, {}).get(job.column_id)
    )
    if kind == "new_hire":
        if previous and job.input_hash != previous.input_hash:
            previous = None
        return arrivals(db, spec, fields, meter, job, previous)
    if not previous or job.input_hash != previous.input_hash or not previous.value:
        return None  # First run discovers the contacts through the ordinary recipe.
    domain = normalize_domain(fields[spec["inputs"][0]])
    people = previous.value
    counts = Counter(normalized(p["name"]) for p in people)
    refreshed = []
    confirmed = False
    for i, person in enumerate(people):
        name = person["name"]
        company = person.get("company", domain)
        pid = person.get("person_id")
        if counts[normalized(name)] != 1:
            refreshed.append(person)
            continue
        answer = meter.call(
            f"apollo.job.{i}",
            meter.price("apollo.contact"),
            lambda session, name=name, company=company, pid=pid: meter.providers(
                session
            ).employment(name, company, pid),
        )
        role = answer.data.get("job")
        if (
            not role
            or normalized(role["name"]) != normalized(name)
            or (pid and role.get("person_id") != pid)
        ):
            refreshed.append(person)
            continue
        confirmed = True
        # An old work email or phone is no longer attributable after a move.
        retained = person if role["company"] == company else {}
        refreshed.append(
            {**retained, **role, "source": "apollo", "cost": str(answer.cost)}
        )
    if not confirmed:
        return False
    return refreshed, MATCH, "Current employment", "apollo"


def arrivals(db, spec, fields, meter, job, previous):
    """Add the people who joined lately to the contacts already known.

    The first check only notes who is there. Later ones pay to look at people who were
    not, at most as many at a time as the column holds.
    """
    domain = normalize_domain(fields[spec["inputs"][0]])
    ids = meter.call(
        "apollo.role",
        Decimal(0),
        lambda session: meter.providers(session).people(domain, spec["role"], MOST),
    ).data["ids"]
    seen = db.scalar(
        select(CellRun.change["people"])
        .where(
            CellRun.row_id == job.row_id,
            CellRun.column_id == job.column_id,
            CellRun.input_hash == job.input_hash,
            CellRun.scenario_id.is_(None),
            CellRun.change.has_key("people"),
        )
        .order_by(CellRun.id.desc())
        .limit(1)
    )
    if seen is None:
        meter.people = ids
        found = None if previous else find_contacts(spec, domain, meter)
        return found or (
            previous.value if previous else [],
            SEARCH,
            spec["role"],
            "apollo",
        )
    new = [pid for pid in ids if pid not in seen][: spec["limit"]]
    hired = []
    for i, pid in enumerate(new):
        answer = meter.call(
            f"apollo.arrival.{i}",
            meter.price("apollo.contact"),
            lambda session, pid=pid: meter.providers(session).arrival(pid, domain),
        )
        role, day = answer.data.get("job"), answer.data.get("joined")
        if role and role["company"] == domain and recent(day):
            hired.append(
                {
                    **(answer.data.get("contact") or {}),
                    **role,
                    "event_date": day,
                    "source": "apollo",
                    "cost": str(answer.cost),
                }
            )
    reachable = [person for person in hired if person.get("email")]
    if reachable and spec.get("verify_emails"):
        check_emails(reachable, meter)
    if reachable and spec.get("mobile_numbers"):
        add_mobiles(reachable, domain, meter)
    meter.people = [*seen, *new]
    known = previous.value if previous and previous.value else []
    return [*known, *hired], MATCH, "Current employment", "apollo"
