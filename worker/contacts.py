from decimal import Decimal

from shared.contacts import HUNTER, MATCH
from shared.domains import normalize_domain


def find_contacts(spec, target, meter):
    try:
        domain = normalize_domain(target)
    except ValueError:
        return None
    role, limit = spec["role"], spec["limit"]
    for provider in spec["providers"]:
        if provider == "hunter":
            answer = meter.call(
                "hunter.contacts",
                meter.price("hunter.contacts"),
                lambda s: meter.providers(s).hunter_contacts(domain, role, limit),
            )
            contacts = answer.data.get("contacts", [])
            if contacts:
                # Allocate a batch charge only once.
                for i, item in enumerate(contacts):
                    item["cost"] = str(answer.cost if i == 0 else Decimal(0))
        else:
            ids = meter.call(
                "apollo.people",
                Decimal(0),
                lambda s: meter.providers(s).people(domain, role, limit),
            ).data["ids"]
            contacts = []
            for i, pid in enumerate(ids):
                answer = meter.call(
                    f"apollo.contact.{i}",
                    meter.price("apollo.contact"),
                    lambda s, pid=pid: meter.providers(s).work_email(pid, domain),
                )
                if item := answer.data.get("contact"):
                    contacts.append({**item, "cost": str(answer.cost)})
        if contacts:
            return contacts, HUNTER if provider == "hunter" else MATCH, role, provider
    return None
