from decimal import Decimal

from shared.contact_checks import options_price
from shared.contacts import HUNTER, MATCH
from shared.domains import normalize_domain
from shared.provider_runtime import ProviderError


def find_contacts(spec, target, meter):
    try:
        domain = normalize_domain(target)
    except ValueError:
        return None
    role, limit = spec["role"], spec["limit"]
    options_price(spec, meter)  # A missing price must stop us before we pay for contacts.
    for provider in spec["providers"]:
        if provider == "hunter":
            answer = meter.call(
                "hunter.contacts",
                meter.price("hunter.contacts") * limit,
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
            if spec.get("verify_emails"):
                check_emails(contacts, meter)
            if spec.get("mobile_numbers"):
                add_mobiles(contacts, domain, meter)
            return contacts, HUNTER if provider == "hunter" else MATCH, role, provider
    return None


def add_cost(item, cost):
    item["cost"] = str(Decimal(item["cost"]) + cost)


def check_emails(contacts, meter):
    for i, item in enumerate(contacts):
        try:
            answer = meter.call(
                f"reoon.{i}",
                meter.price("reoon"),
                lambda s, email=item["email"]: meter.providers(s).check_email(email),
            )
        except ProviderError as error:  # A failed check must not lose the contact.
            item["email_status"] = "unknown"
            add_cost(item, error.cost)
        else:
            item["email_status"] = answer.data["status"]
            add_cost(item, answer.cost)


def add_mobiles(contacts, domain, meter):
    """Look up every contact in one search, charged to the first like Hunter's batch."""
    # FullEnrich needs a first and a last name.
    names = {str(i): c["name"] for i, c in enumerate(contacts) if " " in c["name"]}
    data = {"mobiles": {}, "complete": False}
    if names:
        step = "fullenrich.mobiles"
        try:
            answer = meter.call(
                step,
                meter.price("fullenrich.mobile") * len(names),
                lambda s: meter.providers(s).start_mobiles(names, domain),
            )
            if search := answer.data.get("enrichment_id"):
                answer = meter.collect(
                    step, lambda s: meter.providers(s).mobiles(search)
                )
        except ProviderError as error:
            add_cost(contacts[0], error.cost)
        else:
            data = answer.data
            add_cost(contacts[0], answer.cost)
    for i, item in enumerate(contacts):
        item["mobile"] = data["mobiles"].get(str(i))
        item["mobile_status"] = (
            "found"
            if item["mobile"]
            else "not found"
            if data["complete"] and str(i) in names
            else "unknown"
        )
