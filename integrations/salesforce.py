"""Push a table's companies into Salesforce Accounts without creating duplicates.

Salesforce has no unique domain field, so existing Accounts are found by their
Website (compared after normalising), updated by Id without touching their Name,
and the rest are created with the domain as their Name.

    SALESFORCE_INSTANCE_URL=https://yourorg.my.salesforce.com SALESFORCE_TOKEN=... \
        python -m integrations.salesforce --table-id 1 \
        --mapping '{"employees": "NumberOfEmployees", "fit": "OpenClay_Fit__c"}' --only fit
"""

import argparse
import json
import os
import re
from urllib.parse import urlsplit

import httpx

from integrations.hubspot import answered, clean, left_out, weak

VERSION = "v61.0"
BATCH = 200
DOMAIN = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+$")
FIELD = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,79}$")


# The address bar shows these hosts. Only my.salesforce.com serves the API.
PAGES = re.compile(r"\.(lightning\.force|my\.salesforce-setup)\.com$")


class SalesforceError(Exception):
    pass


class SignInError(SalesforceError):
    """Its message is ours, so it is safe to show."""


def sign_in(instance_url, client_id, client_secret, transport=None):
    """Return the org's API address and a new access token for the app's own user."""
    host = urlsplit(instance_url).hostname or ""
    host = PAGES.sub(".my.salesforce.com", host)
    if not host.endswith(".my.salesforce.com"):
        raise SignInError(
            "Use your Salesforce address, like https://yourcompany.my.salesforce.com"
        )
    url = "https://" + host
    try:
        with httpx.Client(timeout=30, transport=transport) as client:
            response = client.post(
                url + "/services/oauth2/token",
                data={
                    "grant_type": "client_credentials",
                    "client_id": client_id,
                    "client_secret": client_secret,
                },
            )
        body = response.json()
        if response.is_success:
            return url, body["access_token"]
        code = body["error"]
    except httpx.HTTPError:
        raise SignInError("Salesforce didn't answer at that address") from None
    except (ValueError, KeyError, TypeError):
        raise SignInError("Salesforce gave an answer we can't read") from None
    if code in ("invalid_client_id", "invalid_client"):
        raise SignInError(
            "Salesforce doesn't accept that consumer key and secret. "
            "A new app can need 10 minutes before it works"
        )
    raise SignInError(
        "Salesforce refused to sign in. In the app's policies, turn on the "
        "Client Credentials Flow and choose the user it runs as"
    )


class Salesforce:
    def __init__(self, instance_url, token, transport=None):
        parts = urlsplit(instance_url or "")
        if parts.scheme != "https" or not (parts.hostname or "").endswith(
            (".salesforce.com", ".force.com")
        ):
            raise SalesforceError("Use your org's https://....my.salesforce.com URL")
        self.client = httpx.Client(
            base_url=f"https://{parts.hostname}/services/data/{VERSION}",
            headers={"Authorization": "Bearer " + token},
            timeout=60,
            transport=transport,
        )

    def call(self, method, path, **kwargs):
        response = self.client.request(method, path, **kwargs)
        if not response.is_success:
            raise SalesforceError(f"Salesforce {response.status_code}: {response.text[:300]}")
        return response.json()

    def existing(self, domains):
        """Map each domain to one existing Account Id, matched on Website."""
        found = {}
        for chunk in batches(sorted(domains)):
            # Domains are validated against DOMAIN, so they cannot break out of the quotes.
            likes = " OR ".join(f"Website LIKE '%{d}%'" for d in chunk)
            page = self.call(
                "GET", "/query", params={"q": f"SELECT Id, Website FROM Account WHERE {likes}"}
            )
            while True:
                for record in page["records"]:
                    domain = clean(record.get("Website") or "")
                    if domain in chunk:
                        found.setdefault(domain, record["Id"])
                if page.get("done", True):
                    break
                path = page["nextRecordsUrl"].split(f"/services/data/{VERSION}", 1)[1]
                page = self.call("GET", path)
        return found

    def save(self, method, records):
        failed = []
        for chunk in batches(records):
            results = self.call(
                method, "/composite/sobjects", json={"allOrNone": False, "records": chunk}
            )
            failed += [
                {"record": rec.get("Id") or rec.get("Website"), "errors": res.get("errors")}
                for rec, res in zip(chunk, results)
                if not res.get("success")
            ]
        return failed


def batches(items):
    return [items[i : i + BATCH] for i in range(0, len(items), BATCH)]


def shape(value):
    if isinstance(value, (bool, int, float, str)):
        return value
    return json.dumps(value)


def records(grid, mapping, domain_field, only=None):
    bad = [f for f in mapping.values() if not FIELD.match(f)]
    if bad:
        raise SalesforceError("Invalid field names: " + ", ".join(bad))
    ids = {c["name"]: str(c["id"]) for c in grid["columns"]}
    unknown = (set(mapping) | {only} - {None}) - ids.keys()
    if unknown:
        raise SalesforceError("Unknown columns: " + ", ".join(sorted(unknown)))
    result = {}
    for row in grid["rows"]:
        if only and (row["values"].get(ids[only]) is not True or weak(row, ids[only])):
            continue
        domain = clean(str(row["inputs"].get(domain_field) or ""))
        if DOMAIN.match(domain):
            result[domain] = {
                field: shape(value) for field, value in answered(row, ids, mapping)
            }
    return result


def push(salesforce, grid, mapping, domain_field="domain", only=None):
    rows = records(grid, mapping, domain_field, only)
    found = salesforce.existing(rows)
    account = {"type": "Account"}
    updates = [
        {"attributes": account, "Id": found[d], **fields}
        for d, fields in rows.items()
        if d in found and fields
    ]
    creates = [
        {"attributes": account, "Name": d, "Website": d, **fields}
        for d, fields in rows.items()
        if d not in found
    ]
    failed = salesforce.save("PATCH", updates) + salesforce.save("POST", creates)
    return {
        "updated": len(updates),
        "created": len(creates),
        "failed": failed,
        "left_out": left_out(grid, only),
    }


def main(argv=None):
    from clients import actions

    parser = argparse.ArgumentParser(prog="python -m integrations.salesforce")
    parser.add_argument("--table-id", type=int, required=True)
    parser.add_argument("--mapping", type=json.loads, required=True,
                        help='Column to Account field, e.g. {"employees": "NumberOfEmployees"}')
    parser.add_argument("--domain-field", default="domain")
    parser.add_argument("--only", help="Push only rows where this column is true")
    args = parser.parse_args(argv)
    token = os.getenv("SALESFORCE_TOKEN")
    if not token:
        parser.exit(1, "Set SALESFORCE_INSTANCE_URL and SALESFORCE_TOKEN\n")
    try:
        client = Salesforce(os.getenv("SALESFORCE_INSTANCE_URL"), token)
        grid = actions.request("GET", f"/tables/{args.table_id}")
        result = push(client, grid, args.mapping, args.domain_field, args.only)
    except (SalesforceError, httpx.HTTPError) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
