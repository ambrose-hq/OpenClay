"""Read and update existing organizations and company records by stable ID."""

import json
import re
import time
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode
from uuid import UUID

import urllib3

from integrations.hubspot import answered, weak
from shared import hooks

ATTIO = "https://api.attio.com/v2/objects/companies/records"
PIPEDRIVE_FIELDS = {"name", "website", "employee_count"}
ATTIO_SLUG = re.compile(r"[a-zA-Z][a-zA-Z0-9_-]{0,99}")
PAGE_SIZE = 100
# Seconds to send one page of rows, so a slow CRM does not hold up the server.
LONGEST = 300


def pipedrive_url(instance_url):
    if not re.fullmatch(
        r"https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.pipedrive\.com/?",
        instance_url.lower(),
    ):
        raise ValueError
    return instance_url.lower().rstrip("/") + "/api/v2/organizations"


class RequestError(ValueError):
    def __init__(self, status):
        self.status = status


def retry_delay(value):
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        try:
            seconds = parsedate_to_datetime(value).timestamp() - time.time()
        except (TypeError, ValueError, OverflowError):
            seconds = 1
    return min(5, max(0, seconds))


def request(method, url, headers, body=None):
    if isinstance(body, bytes):
        payload = body
    else:
        headers = {"Content-Type": "application/json", **headers}
        payload = (
            json.dumps(body, allow_nan=False).encode() if body is not None else None
        )
    for attempt in range(3):
        try:
            status, response_headers, raw = hooks.request(
                method, url, payload, headers, limit=8 * 1024 * 1024, timeout=15
            )
        except (OSError, urllib3.exceptions.HTTPError):
            raise ValueError from None
        if status == 200:
            return json.loads(raw)
        if status != 429 or attempt == 2:
            raise RequestError(status)
        time.sleep(retry_delay(response_headers.get("Retry-After", 2**attempt)))


def record_id(provider, key):
    if provider == "pipedrive":
        if not re.fullmatch(r"[1-9][0-9]{0,18}", str(key)):
            raise ValueError
        return str(key)
    if not isinstance(key, str) or str(UUID(key)) != key.lower():
        raise ValueError
    return key.lower()


def organizations(fields, cursor):
    params = {"limit": PAGE_SIZE}
    if cursor:
        params["cursor"] = cursor
    page = request(
        "GET",
        pipedrive_url(fields["instance_url"]) + "?" + urlencode(params),
        {"x-api-token": fields["token"]},
    )
    if page["success"] is not True or not isinstance(page["data"], list):
        raise ValueError
    records = []
    for item in page["data"]:
        address = item.get("address") or {}
        records.append(
            (
                record_id("pipedrive", item["id"]),
                {
                    "name": item.get("name"),
                    "website": item.get("website"),
                    "industry": item.get("industry"),
                    "employees": item.get("employee_count"),
                    "city": address.get("locality"),
                    "country": address.get("country"),
                },
            )
        )
    return records, (page.get("additional_data") or {}).get("next_cursor")


def first(values, field):
    return next(iter(values.get(field) or []), {})


def option_title(values, field):
    return (first(values, field).get("option") or {}).get("title")


def companies(fields, cursor):
    offset = int(cursor or 0)
    page = request(
        "POST",
        ATTIO + "/query",
        {"Authorization": "Bearer " + fields["token"]},
        {"limit": PAGE_SIZE, "offset": offset},
    )
    if not isinstance(page["data"], list):
        raise TypeError
    records = []
    for item in page["data"]:
        values = item["values"]
        address = first(values, "primary_location")
        records.append(
            (
                record_id("attio", item["id"]["record_id"]),
                {
                    "name": first(values, "name").get("value"),
                    "website": first(values, "domains").get("domain"),
                    "industry": option_title(values, "categories"),
                    "employees": option_title(values, "employee_range"),
                    "city": address.get("locality"),
                    "country": address.get("country_code"),
                },
            )
        )
    more = str(offset + PAGE_SIZE) if len(records) == PAGE_SIZE else None
    return records, more


def validate_mapping(provider, mapping):
    if len(set(mapping.values())) != len(mapping):
        raise ValueError
    for field in mapping.values():
        if provider == "pipedrive":
            if field not in PIPEDRIVE_FIELDS and not re.fullmatch(
                r"[0-9a-f]{40}", field
            ):
                raise ValueError
        elif not ATTIO_SLUG.fullmatch(field):
            raise ValueError


def present(value):
    if isinstance(value, list):
        return bool(value) and all(present(v) for v in value)
    return isinstance(value, (bool, int, float)) or (
        isinstance(value, str) and bool(value.strip())
    )


def updates(provider, grid, mapping, id_field, only, failed):
    """Prepare one page, skipping invalid or conflicting IDs before writing."""
    ids = {c["name"]: str(c["id"]) for c in grid["columns"]}
    pending = {}
    conflicts = set()
    for row in grid["rows"]:
        outdated = row.get("outdated", ())
        if only is not None and (
            row["values"].get(ids[only]) is not True
            or weak(row, ids[only])
            or int(ids[only]) in outdated
        ):
            continue
        key = row["inputs"].get(id_field)
        if key is None or not str(key).strip():
            continue
        current = {k: v for k, v in mapping.items() if int(ids[k]) not in outdated}
        values = {k: v for k, v in answered(row, ids, current) if present(v)}
        if values:
            try:
                key = record_id(provider, key)
            except ValueError:
                failed.append(failure(str(key), "Invalid record ID"))
                continue
            if key in conflicts:
                continue
            if key in pending and pending[key] != values:
                failed.append(failure(key, "Conflicting updates"))
                conflicts.add(key)
                del pending[key]
                continue
            pending[key] = values
    return pending


def failure(key, message):
    return {"record": key, "errors": [{"message": message}]}


def update(provider, fields, key, values):
    if provider == "pipedrive":
        body = {k: v for k, v in values.items() if k in PIPEDRIVE_FIELDS}
        custom = {k: v for k, v in values.items() if k not in PIPEDRIVE_FIELDS}
        if custom:
            body["custom_fields"] = custom
        result = request(
            "PATCH",
            pipedrive_url(fields["instance_url"]) + "/" + key,
            {"x-api-token": fields["token"]},
            body,
        )
        if result["success"] is not True or str(result["data"]["id"]) != key:
            raise ValueError
    else:
        # PUT replaces only supplied attributes. PATCH appends multiselects.
        result = request(
            "PUT",
            ATTIO + "/" + key,
            {"Authorization": "Bearer " + fields["token"]},
            {"data": {"values": values}},
        )
        if result["data"]["id"]["record_id"] != key:
            raise ValueError


def push(provider, fields, pending, definitions, failed):
    updated = 0
    end = time.monotonic() + LONGEST
    for key, values in pending.items():
        if time.monotonic() > end:
            failed.append(failure(key, "The CRM answered too slowly. Send it again"))
            continue
        try:
            typed = {k: definitions[k].convert(v) for k, v in values.items()}
            update(provider, fields, key, typed)
        except RequestError as exc:
            # These would fail for every company, so end the push.
            if exc.status in (401, 403, 429):
                raise
            failed.append(failure(key, f"CRM returned HTTP {exc.status}"))
        except (ValueError, LookupError, TypeError, AttributeError, OverflowError):
            failed.append(failure(key, "Could not convert or save the answer"))
        else:
            updated += 1
    return updated
