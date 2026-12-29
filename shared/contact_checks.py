"""Check that emails work with Reoon and find mobile numbers with FullEnrich."""

import logging
import threading
from decimal import Decimal

import httpx

from shared.provider_runtime import LostResponse, ProviderError, Result, price

REOON = "https://emailverifier.reoon.com/api/v1/verify"
FULLENRICH = "https://app.fullenrich.com/api/v2/contact/enrich/bulk"

# Each option on a contacts column, and the price it adds per contact.
OPTIONS = {"verify_emails": "reoon", "mobile_numbers": "fullenrich.mobile"}

# Reoon's advice for each status: keep, delete, or handle with care.
STATUSES = {
    "safe": "valid",
    "invalid": "invalid",
    "disabled": "invalid",
    "disposable": "invalid",
    "spamtrap": "invalid",
    "catch_all": "risky",
    "role_account": "risky",
    "inbox_full": "risky",
    "unknown": "unknown",
}
FINISHED = {"FINISHED", "CANCELED", "CREDITS_INSUFFICIENT"}

# Reoon asks for at most five checks at once.
slots = threading.BoundedSemaphore(5)


def safe_request_log(record):
    # httpx logs the whole outbound URL at INFO. Reoon takes the key in the URL.
    return not any(
        isinstance(arg, httpx.URL) and arg.host == "emailverifier.reoon.com"
        for arg in record.args or ()
    )


logging.getLogger("httpx").addFilter(safe_request_log)


def options_price(spec, meter):
    """The most the options on a contacts column can cost for one row."""
    rates = [meter.price(key) for option, key in OPTIONS.items() if spec.get(option)]
    return sum(rates) * spec["limit"]


class ContactChecks:
    def check_email(self, email):
        def prepare():
            cost = price("reoon")

            def decode(body):
                status = body["status"]
                if status == "error":  # A bad key or no credit. It does not say which.
                    raise ProviderError("Reoon refused the check", why="refused:reoon")
                # Reoon never charges for an unknown result.
                return Result(
                    {"status": STATUSES[status], "detail": status},
                    Decimal(0) if status == "unknown" else cost,
                )

            return decode

        try:
            with slots:
                return self._call(
                    "reoon",
                    REOON,
                    {"email": email, "mode": "power"},
                    prepare,
                    method="GET",
                    read_errors=True,
                    timeout=90,
                )
        except LostResponse:
            # One slow check must not pause a run. Assume we were charged for it.
            raise ProviderError(
                "No email check response", price("reoon"), "no_answer:reoon"
            ) from None

    def start_mobiles(self, names, domain):
        """Submit one search for every name. The answer takes a minute or more."""

        def prepare():
            # Hold the full price until the search ends and we know what was found.
            cost = price("fullenrich.mobile") * len(names)
            return lambda body: Result({"enrichment_id": body["enrichment_id"]}, cost)

        return self._call(
            "fullenrich",
            FULLENRICH + "?silentFail=true",
            {
                "name": "Open Prospect",
                "data": [
                    {
                        "first_name": name.split(None, 1)[0],
                        "last_name": name.split(None, 1)[1],
                        "domain": domain,
                        "enrich_fields": ["contact.phones"],
                        "custom": {"contact": key},
                    }
                    for key, name in names.items()
                ],
            },
            prepare,
            ttl=3600,
        )

    def mobiles(self, enrichment_id):
        """Read a search's result. Raises while FullEnrich is still working on it."""

        def prepare():
            rate = price("fullenrich.mobile")

            def decode(body):
                if body.get("status") not in FINISHED:
                    raise ProviderError("Mobile search has not finished")
                found = {}
                for record in body["data"]:
                    phone = (record.get("contact_info") or {}).get(
                        "most_probable_phone"
                    )
                    if phone and phone.get("number"):
                        found[record["custom"]["contact"]] = phone["number"]
                # Repeat searches within three months are free.
                free = (body.get("cost") or {}).get("credits") == 0
                return Result(
                    {"mobiles": found, "complete": body["status"] == "FINISHED"},
                    Decimal(0) if free else rate * len(found),
                )

            return decode

        return self._call(
            "fullenrich",
            f"{FULLENRICH}/{enrichment_id}",
            {},
            prepare,
            ttl=0,
            method="GET",
            read_errors=True,
        )
