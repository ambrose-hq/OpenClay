"""Follow named contacts instead of looking for replacements in the old role."""

from collections import Counter

from shared.contacts import MATCH
from shared.domains import normalize_domain
from shared.models import Job
from shared.runs import latest
from shared.signals import normalized


def watched_contacts(db, run, spec, fields, meter):
    columns = {
        s["column_id"]
        for s in run.scope.get("signals", [])
        if s["kind"] == "job_change"
    }
    if not columns or "apollo" not in spec["providers"]:
        return None
    job = db.get(Job, meter.job_id)
    if job.column_id not in columns:
        return None
    previous = (
        latest(db, [job.row_id], [job.column_id]).get(job.row_id, {}).get(job.column_id)
    )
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
