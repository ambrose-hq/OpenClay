"""Push a table's companies into HubSpot without creating duplicates.

HubSpot's batch upsert cannot use `domain` as its key, because domains are not
unique there. So: look up existing companies by domain, update those, and
create the rest.

    HUBSPOT_TOKEN=... python -m integrations.hubspot --table-id 1 \
        --mapping '{"employees": "numberofemployees", "fit": "openclay_fit"}' --only fit

The token is a HubSpot service key with the crm.objects.companies read and
write scopes, plus crm.schemas.companies.write for --create-properties.
"""

import argparse
import json
import os
import time

import httpx

BASE = "https://api.hubapi.com"
BATCH = 100


class HubSpotError(Exception):
    pass


class HubSpot:
    def __init__(self, token, transport=None, sleep=time.sleep):
        self.client = httpx.Client(
            base_url=BASE,
            headers={"Authorization": "Bearer " + token},
            timeout=30,
            transport=transport,
        )
        self.sleep = sleep

    def call(self, method, path, body=None, allow=()):
        for attempt in range(5):
            response = self.client.request(method, path, json=body)
            if response.status_code != 429:
                break
            retry = response.headers.get("Retry-After", "")
            self.sleep(int(retry) if retry.isdecimal() else 2**attempt)
        if response.status_code in allow:
            return response
        if not response.is_success:
            # HubSpot error bodies never echo the token, but keep them short.
            raise HubSpotError(f"HubSpot {response.status_code}: {response.text[:300]}")
        return response

    def ensure_property(self, name, kind):
        path = f"/crm/v3/properties/companies/{name}"
        if self.call("GET", path, allow=(404,)).status_code != 404:
            return False
        number = kind == "number"
        self.call(
            "POST",
            "/crm/v3/properties/companies",
            {
                "name": name,
                "label": name.replace("_", " ").title(),
                "groupName": "companyinformation",
                "type": "number" if number else "string",
                "fieldType": "number" if number else "text",
            },
        )
        return True

    def existing(self, domains):
        """Map each domain to one existing company ID."""
        found = {}
        for chunk in batches(sorted(domains)):
            body = {
                "filterGroups": [
                    {"filters": [{"propertyName": "domain", "operator": "IN", "values": chunk}]}
                ],
                "properties": ["domain"],
                "limit": 100,
            }
            after = None
            while True:
                if after:
                    body["after"] = after
                page = self.call("POST", "/crm/v3/objects/companies/search", body).json()
                for item in page["results"]:
                    domain = clean(item["properties"].get("domain") or "")
                    found.setdefault(domain, item["id"])
                after = page.get("paging", {}).get("next", {}).get("after")
                if not after:
                    break
        return found


def clean(domain):
    domain = domain.strip().lower()
    for prefix in ("https://", "http://", "www."):
        domain = domain.removeprefix(prefix)
    return domain.split("/")[0]


def batches(items):
    return [items[i : i + BATCH] for i in range(0, len(items), BATCH)]


def weak(row, column):
    """True when the checker rejected the proof behind this answer. Never send those on."""
    return int(column) in row.get("weak", ())


def left_out(grid, only):
    """Count the rows that pass `only` on nothing but rejected proof."""
    ids = {c["name"]: str(c["id"]) for c in grid["columns"]}
    return sum(
        row["values"].get(ids[only]) is True and weak(row, ids[only])
        for row in grid["rows"]
    ) if only else 0


def answered(row, ids, mapping):
    """Yield each mapped field that has an answer we can stand behind. Sending a
    blank would clear the CRM's own value."""
    for column, field in mapping.items():
        value = row["values"].get(ids[column])
        if value is not None and value != "" and value != [] and not weak(row, ids[column]):
            yield field, value


def shape(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return value
    return value if isinstance(value, str) else json.dumps(value)


def records(grid, mapping, domain_field, only=None):
    """Turn the API's table view into {domain: HubSpot properties}."""
    ids = {c["name"]: str(c["id"]) for c in grid["columns"]}
    unknown = (set(mapping) | {only} - {None}) - ids.keys()
    if unknown:
        raise HubSpotError("Unknown columns: " + ", ".join(sorted(unknown)))
    result = {}
    for row in grid["rows"]:
        if only and (row["values"].get(ids[only]) is not True or weak(row, ids[only])):
            continue
        domain = clean(str(row["inputs"].get(domain_field) or ""))
        if not domain:
            continue
        result[domain] = {
            "domain": domain,
            **{prop: shape(value) for prop, value in answered(row, ids, mapping)},
        }
    return result


def push(hubspot, grid, mapping, domain_field="domain", only=None, create_properties=False):
    rows = records(grid, mapping, domain_field, only)
    created_properties = []
    if create_properties:
        kinds = {}
        for props in rows.values():
            for prop, value in props.items():
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    kinds.setdefault(prop, "number")
                else:
                    kinds[prop] = "string"
        for prop in sorted(set(mapping.values())):
            if hubspot.ensure_property(prop, kinds.get(prop, "string")):
                created_properties.append(prop)
    found = hubspot.existing(rows)
    updates = [
        {"id": found[d], "properties": p}
        for d, p in rows.items()
        if d in found and p.keys() != {"domain"}
    ]
    creates = [{"properties": p} for d, p in rows.items() if d not in found]
    for chunk in batches(updates):
        hubspot.call("POST", "/crm/v3/objects/companies/batch/update", {"inputs": chunk})
    for chunk in batches(creates):
        hubspot.call("POST", "/crm/v3/objects/companies/batch/create", {"inputs": chunk})
    return {
        "updated": len(updates),
        "created": len(creates),
        "created_properties": created_properties,
        "left_out": left_out(grid, only),
    }


def main(argv=None):
    from clients import actions

    parser = argparse.ArgumentParser(prog="python -m integrations.hubspot")
    parser.add_argument("--table-id", type=int, required=True)
    parser.add_argument("--mapping", type=json.loads, required=True,
                        help='Column to HubSpot property, e.g. {"employees": "numberofemployees"}')
    parser.add_argument("--domain-field", default="domain")
    parser.add_argument("--only", help="Push only rows where this column is true")
    parser.add_argument("--create-properties", action="store_true")
    args = parser.parse_args(argv)
    token = os.getenv("HUBSPOT_TOKEN")
    if not token:
        parser.exit(1, "Set HUBSPOT_TOKEN to a HubSpot service key\n")
    grid = actions.request("GET", f"/tables/{args.table_id}")
    try:
        result = push(HubSpot(token), grid, args.mapping, args.domain_field,
                      args.only, args.create_properties)
    except (HubSpotError, httpx.HTTPError) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
