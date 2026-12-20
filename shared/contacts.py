"""Project provider responses down to named work contacts at the requested company."""

from email_validator import EmailNotValidError, validate_email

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


class ContactProviders:
    def hunter_contacts(self, domain, role, limit):
        def prepare():
            cost = price("hunter.contacts")

            def decode(body):
                contacts = {}
                for raw in body["data"]["emails"]:
                    item = contact(raw, domain, "hunter")
                    if item:
                        contacts[item["email"]] = item
                return Result({"contacts": list(contacts.values())[:limit]}, cost)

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
