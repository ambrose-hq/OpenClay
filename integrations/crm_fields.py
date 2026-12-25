"""Discover writable company fields and format answers using provider metadata."""

import math
import re
from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit

from integrations import hubspot, salesforce
from integrations.company_records import (
    ATTIO,
    ATTIO_SLUG,
    PIPEDRIVE_FIELDS,
    pipedrive_url,
    request,
)


@dataclass(frozen=True)
class Field:
    label: str
    type: str
    options: list | None = None
    multiple: bool = False

    def convert(self, value):
        items = value if isinstance(value, list) else [value]
        if self.multiple or self.type == "set":
            return [scalar(self, item) for item in items]
        if len(items) > 1:
            if self.type not in ("text", "varchar", "varchar_auto"):
                raise ValueError
            return ", ".join(map(text, items))
        return scalar(self, items[0])


SAMPLES = {
    "hubspot": {
        "description": Field("Description", "string"),
        "numberofemployees": Field("Employees", "number"),
    },
    "salesforce": {
        "Description": Field("Description", "textarea"),
        "NumberOfEmployees": Field("Employees", "int"),
    },
    "pipedrive": {
        "a" * 40: Field("Good fit", "varchar"),
        "employee_count": Field("Employees", "int"),
    },
    "attio": {
        "good_fit": Field("Good fit", "checkbox"),
        "score": Field("Score", "number"),
    },
}


def organization_fields(fields):
    base = pipedrive_url(fields["instance_url"]).removesuffix("/organizations")
    params = {"limit": 500}
    seen = set()
    for _ in range(20):
        page = request(
            "GET",
            base + "/organizationFields?" + urlencode(params),
            {"x-api-token": fields["token"]},
        )
        if page["success"] is not True:
            raise ValueError
        for field in page["data"]:
            key = field["field_code"]
            if key not in PIPEDRIVE_FIELDS and not re.fullmatch(r"[0-9a-f]{40}", key):
                continue
            if field.get("is_read_only") or field.get("is_writable") is False:
                continue
            if field["field_type"] in (
                "varchar",
                "varchar_auto",
                "text",
                "int",
                "double",
                "date",
                "enum",
                "set",
                "url",
            ):
                yield (
                    key,
                    Field(
                        field["field_name"], field["field_type"], field.get("options")
                    ),
                )
        cursor = (page.get("additional_data") or {}).get("next_cursor")
        if not cursor:
            return
        if not isinstance(cursor, str) or cursor in seen or len(cursor) > 1024:
            raise ValueError
        seen.add(cursor)
        params["cursor"] = cursor
    raise ValueError


def attributes(fields):
    base = ATTIO.removesuffix("/records")
    for offset in range(0, 10000, 500):
        page = request(
            "GET",
            base + f"/attributes?limit=500&offset={offset}",
            {"Authorization": "Bearer " + fields["token"]},
        )
        for field in page["data"]:
            if not field["is_writable"] or field.get("is_archived"):
                continue
            if field["type"] in (
                "text",
                "number",
                "checkbox",
                "rating",
                "date",
                "timestamp",
                "select",
                "domain",
                "currency",
                "status",
            ):
                key = field["api_slug"]
                if not ATTIO_SLUG.fullmatch(key):
                    continue
                yield (
                    key,
                    Field(
                        field["title"],
                        field["type"],
                        multiple=field.get("is_multiselect", False),
                    ),
                )
        if len(page["data"]) < 500:
            return
    raise ValueError


def properties(fields):
    page = request(
        "GET",
        hubspot.BASE + "/crm/v3/properties/companies",
        {"Authorization": "Bearer " + fields["token"]},
    )
    for field in page["results"]:
        if (
            not field.get("archived")
            and not field.get("calculated")
            and field.get("modificationMetadata", {}).get("readOnlyValue") is False
            and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,99}", field["name"])
        ):
            yield field["name"], Field(field["label"], field["type"])


def account_fields(fields):
    # Keep both the token exchange and the describe call on the pinned transport.
    host = salesforce.PAGES.sub(
        ".my.salesforce.com", urlsplit(fields["instance_url"]).hostname or ""
    )
    if not host.endswith(".my.salesforce.com"):
        raise ValueError
    base = "https://" + host
    token = request(
        "POST",
        base + "/services/oauth2/token",
        {"Content-Type": "application/x-www-form-urlencoded"},
        urlencode(
            {
                "grant_type": "client_credentials",
                "client_id": fields["client_id"],
                "client_secret": fields["client_secret"],
            }
        ).encode(),
    )
    page = request(
        "GET",
        base + f"/services/data/{salesforce.VERSION}/sobjects/Account/describe",
        {"Authorization": "Bearer " + token["access_token"]},
    )
    for field in page["fields"]:
        if (
            field["updateable"]
            and not field.get("calculated")
            and salesforce.FIELD.fullmatch(field["name"])
        ):
            yield field["name"], Field(field["label"], field["type"])


def writable(provider, fields):
    fetch = {
        "pipedrive": organization_fields,
        "attio": attributes,
        "hubspot": properties,
        "salesforce": account_fields,
    }
    return dict(fetch[provider](fields))


def text(value):
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return str(value)


def scalar(field, value):
    if field.type in ("number", "int", "double", "rating", "currency"):
        number = float(value)
        if not math.isfinite(number) or (
            field.type in ("int", "rating") and not number.is_integer()
        ):
            raise ValueError
        return int(number) if number.is_integer() else number
    if field.type == "checkbox":
        choice = str(value).strip().lower()
        if choice not in ("true", "yes", "1", "false", "no", "0"):
            raise ValueError
        return choice in ("true", "yes", "1")
    if field.type in ("enum", "set"):
        for option in field.options or ():
            if text(value).casefold() == option["label"].casefold() or str(
                value
            ) == str(option["id"]):
                return option["id"]
        raise ValueError
    return text(value)
