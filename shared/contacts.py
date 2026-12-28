"""Project provider responses down to named work contacts at the requested company."""

from datetime import date

from email_validator import EmailNotValidError, validate_email

from shared.domains import normalize_domain
from shared.provider_runtime import Result, price

HUNTER = "https://api.hunter.io/v2/domain-search"
SEARCH = "https://api.apollo.io/api/v1/mixed_people/api_search"
MATCH = "https://api.apollo.io/api/v1/people/match"


def contact(record, domain, provider):
    address = record.get("email" if provider == "apollo" else "value")
    if not isinstance(address, str) or record.get("type") == "generic":
        return None
    try:
        email = validate_email(address, check_deliverability=False)
    except EmailNotValidError:
        return None
    if email.ascii_domain != domain or domain in {
        "gmail.com",
        "outlook.com",
        "yahoo.com",
        "hotmail.com",
        "icloud.com",
        "proton.me",
    }:
        return None
    name = " ".join(
        str(record.get(k) or "") for k in ("first_name", "last_name")
    ).strip()
    title = record.get("position") or record.get("title")
    if not name or not title:
        return None
    return {
        "name": name,
        "title": title,
        "email": email.normalized,
        "source": provider,
        "confidence": record.get("confidence")
        if provider == "hunter"
        else record.get("email_status") or "unknown",
    }


def employment(person):
    """Project just the current role. Never retain raw profiles or personal contact data."""
    if not person or not person.get("title"):
        return None
    org = person.get("organization") or {}
    try:
        company = normalize_domain(
            org.get("primary_domain") or org.get("website_url") or ""
        )
    except ValueError:
        return None
    name = person.get("name") or " ".join(
        str(person.get(f) or "") for f in ("first_name", "last_name")
    )
    job = {
        "name": name.strip(),
        "company": company,
        "title": person["title"],
        "person_id": person.get("id"),
    }
    dates = set()
    for item in person.get("employment_history") or []:
        if (
            item.get("current") is True
            and item.get("organization_id")
            and item["organization_id"] == org.get("id")
            and item.get("title") == job["title"]
        ):
            try:
                dates.add(date.fromisoformat(item.get("start_date") or "").isoformat())
            except ValueError:
                pass
    job["event_date"] = dates.pop() if len(dates) == 1 else None
    return job


def joined(person):
    """The day a person's first job at their current company began, when it is known."""
    org = (person.get("organization") or {}).get("id")
    starts = [
        item.get("start_date")
        for item in person.get("employment_history") or []
        if org and item.get("organization_id") == org
    ]
    try:
        return min(date.fromisoformat(start or "") for start in starts).isoformat()
    except ValueError:  # No job there, or one without a date.
        return None


class ContactProviders:
    def arrival(self, person_id, domain):
        """One person's current job, work contact and first day at the company."""

        def prepare():
            cost = price("apollo.contact")

            def decode(body):
                person = body.get("person")
                if not person:
                    return Result({"job": None}, 0)
                return Result(
                    {
                        "job": employment(person),
                        "contact": contact(person, domain, "apollo"),
                        "joined": joined(person),
                    },
                    cost,
                )

            return decode

        return self._call(
            "apollo",
            MATCH,
            {
                "id": person_id,
                "domain": domain,
                "reveal_personal_emails": False,
                "reveal_phone_number": False,
            },
            prepare,
        )

    def employment(self, name, company, person_id):
        def prepare():
            cost = price("apollo.contact")

            def decode(body):
                person = body.get("person")
                return Result({"job": employment(person)}, cost if person else 0)

            return decode

        identity = {"id": person_id} if person_id else {"name": name, "domain": company}
        return self._call(
            "apollo",
            MATCH,
            {**identity, "reveal_personal_emails": False, "reveal_phone_number": False},
            prepare,
        )

    def hunter_contacts(self, domain, role, limit):
        def prepare():
            rate = price("hunter.contacts")

            def decode(body):
                contacts, returned = {}, body["data"]["emails"]
                for raw in returned:
                    item = contact(raw, domain, "hunter")
                    if item:
                        contacts[item["email"]] = item
                # A search by job title costs one credit for each email returned.
                return Result(
                    {"contacts": list(contacts.values())[:limit]}, rate * len(returned)
                )

            return decode

        return self._call(
            "hunter",
            HUNTER,
            {"domain": domain, "job_titles": role, "type": "personal", "limit": limit},
            prepare,
            method="GET",
        )

    def people(self, domain, role, limit):
        def prepare():
            return lambda body: Result(
                {
                    "ids": list(
                        dict.fromkeys(
                            p["id"]
                            for p in body["people"]
                            if p.get("id") and p.get("has_email", True)
                        )
                    )[:limit]
                }
            )

        return self._call(
            "apollo",
            SEARCH,
            {
                "q_organization_domains_list": [domain],
                "person_titles": [role],
                "include_similar_titles": False,
                "per_page": limit,
            },
            prepare,
        )

    def work_email(self, person_id, domain):
        def prepare():
            cost = price("apollo.contact")

            def decode(body):
                person = body.get("person")
                return Result(
                    {"contact": contact(person, domain, "apollo") if person else None},
                    cost if person else 0,
                )

            return decode

        return self._call(
            "apollo",
            MATCH,
            {
                "id": person_id,
                "domain": domain,
                "reveal_personal_emails": False,
                "reveal_phone_number": False,
            },
            prepare,
        )
