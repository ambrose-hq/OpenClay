"""Read company records through saved connections, never through global tokens."""

import json
import re
from contextlib import ExitStack
from typing import Literal
from urllib.parse import urlencode

import httpx
from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from api.auth import Auth, Database
from api.columns import editable
from api.integrations import connection
from api.keys import KeyRoute
from api.versions import LARGE_IMPORT, snapshot
from integrations import company_records, hubspot, salesforce
from shared.credentials import cipher
from shared.domains import normalize_domain
from shared.integrations import decrypt
from shared.models import Row, Table
from shared.sandbox import enabled
from shared.workspaces import workspace_id

router = APIRouter(prefix="/v1", route_class=KeyRoute)
TABLE_NAMES = {
    "hubspot": "HubSpot companies",
    "salesforce": "Salesforce accounts",
    "pipedrive": "Pipedrive organizations",
    "attio": "Attio companies",
}
COMPANY_FIELDS = [
    "domain",
    "name",
    "website",
    "industry",
    "city",
    "country",
    "employees",
]
FIELDS = {
    "pipedrive": {field: field for field in COMPANY_FIELDS},
    "attio": {field: field for field in COMPANY_FIELDS},
    "hubspot": {
        "name": "name",
        "domain": "domain",
        "website": "website",
        "industry": "industry",
        "city": "city",
        "country": "country",
        "employees": "numberofemployees",
    },
    "salesforce": {
        "name": "Name",
        "website": "Website",
        "industry": "Industry",
        "city": "BillingCity",
        "country": "BillingCountry",
        "employees": "NumberOfEmployees",
    },
}


class ImportCRM(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str | None = Field(None, min_length=1, max_length=120, pattern=r"^[^\x00]+$")
    table_id: int | None = Field(None, gt=0)

    cursor: str | None = Field(None, min_length=1, max_length=4096)


def resume(body, integration):
    if not body.cursor:
        return None
    try:
        tag, connection_id, table_id, token = json.loads(
            cipher().decrypt(body.cursor.encode())
        )
        if (tag, connection_id, table_id) == ("crm", integration.id, body.table_id):
            return token
    except (InvalidToken, ValueError, TypeError):
        pass
    raise HTTPException(422, "Use the cursor for this table and connection")


def companies(crm, cursor):
    params = {"limit": "100", "properties": ",".join(FIELDS["hubspot"].values())}
    if cursor:
        params["after"] = cursor
    page = crm.call("GET", "/crm/v3/objects/companies?" + urlencode(params)).json()
    records = [(r["id"], r["properties"]) for r in page["results"]]
    more = page.get("paging", {}).get("next")
    return records, more["after"] if more else None


def accounts(crm, cursor):
    names = ", ".join(FIELDS["salesforce"].values())
    params = {} if cursor else {"q": f"SELECT Id, {names} FROM Account ORDER BY Id"}
    page = crm.call(
        "GET",
        cursor or "/query",
        params=params,
        headers={"Sforce-Query-Options": "batchSize=1000"},
    )
    records = [(r["Id"], r) for r in page["records"]]
    if page["done"] is True:
        return records, None
    path = page["nextRecordsUrl"].removeprefix(f"/services/data/{salesforce.VERSION}")
    if not re.fullmatch(r"/query/[A-Za-z0-9_-]+", path):
        raise ValueError
    return records, path


def read_records(provider, fields, cursor):
    try:
        pending = {}
        seen = {cursor}
        with ExitStack() as stack:
            if provider == "hubspot":
                crm = hubspot.HubSpot(fields["token"])
                stack.callback(crm.client.close)
                fetch, size = companies, 100
            elif provider == "salesforce":
                crm = salesforce.Salesforce(*salesforce.sign_in(**fields))
                stack.callback(crm.client.close)
                fetch, size = accounts, 1000
            else:
                crm = fields
                fetch = {
                    "pipedrive": company_records.organizations,
                    "attio": company_records.companies,
                }[provider]
                size = company_records.PAGE_SIZE
            for _ in range(5000 // size):
                records, cursor = fetch(crm, cursor)
                if len(records) > size:
                    raise ValueError
                for key, record in records:
                    pending[key] = inputs(provider, key, record)
                if cursor is None:
                    break
                if (
                    not isinstance(cursor, str)
                    or not cursor
                    or len(cursor) > 1024
                    or cursor in seen
                ):
                    raise ValueError
                seen.add(cursor)
        return pending, cursor
    except (
        salesforce.SalesforceError,
        hubspot.HubSpotError,
        httpx.HTTPError,
        ValueError,
        LookupError,
        TypeError,
        AttributeError,
    ):
        raise HTTPException(502, f"Could not read {provider} companies") from None


def inputs(provider, key, record):
    if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", key):
        raise ValueError
    values = {}
    for target, source in FIELDS[provider].items():
        value = record.get(source)
        if value is not None and str(value).strip():
            if not isinstance(value, (int, float, str)) or "\x00" in str(value):
                raise ValueError
            values[target] = str(value).strip()
    for site in (values.pop("domain", ""), values.get("website", "")):
        try:
            values["domain"] = normalize_domain(site)
            break
        except ValueError:
            continue
    return {provider + "_id": key, **values}


def import_access(auth: Auth):
    # Owners may use a workspace key for imports. Managing connections still needs a session.
    if auth and (auth[0]["role"] != "owner" or auth[1] not in ("access", "session")):
        raise HTTPException(403, "Owner session or owner access key required")


@router.post("/tables/import/crm/{provider}", dependencies=[Depends(import_access)])
def import_crm(
    provider: Literal["hubspot", "salesforce", "pipedrive", "attio"],
    body: ImportCRM,
    db: Database,
):
    """Create a company table or refresh by CRM ID. Leave missing values and absent rows intact."""
    key = provider + "_id"
    fields = [key, *COMPANY_FIELDS]
    table = None
    if body.table_id:
        table = db.get(Table, body.table_id, populate_existing=True)
        if not table:
            raise HTTPException(404, "Unknown table")
        if (
            body.name
            or table.row_key_field != key
            or table.key_type != "text"
            or not set(fields) <= set(table.input_fields)
        ):
            raise HTTPException(422, "Choose a matching CRM table and omit name")
    if enabled(db):
        raise HTTPException(409, "Leave test mode to import CRM records")
    row = connection(db, provider)
    if not row:
        raise HTTPException(
            422, f"Save a {provider} credential in this workspace first"
        )
    pending, cursor = read_records(provider, decrypt(row), resume(body, row))
    # Wait until after remote paging to take the table lock.
    if table is not None:
        table = editable(db, body.table_id)
        if len(pending) >= LARGE_IMPORT:
            snapshot(db, table.id, f"Imported {len(pending)} CRM records")
    else:
        table = Table(
            name=body.name or TABLE_NAMES[provider],
            row_key_field=key,
            input_fields=fields,
        )
        db.add(table)
        db.flush()
    next_cursor = (
        cipher()
        .encrypt(json.dumps(["crm", row.id, table.id, cursor]).encode())
        .decode()
        if cursor
        else None
    )
    updated = 0
    for row in db.scalars(
        select(Row).where(Row.table_id == table.id, Row.row_key.in_(list(pending)))
    ):
        incoming = pending.pop(row.row_key, None)
        if incoming and any(row.inputs.get(k) != v for k, v in incoming.items()):
            row.inputs = {**row.inputs, **incoming}
            updated += 1
    inserted = 0
    if pending:
        stmt = (
            insert(Row)
            .on_conflict_do_nothing(index_elements=[Row.table_id, Row.row_key])
            .returning(Row.id)
        )
        inserted = len(
            db.scalars(
                stmt,
                [
                    {
                        "workspace_id": workspace_id(db),
                        "table_id": table.id,
                        "row_key": key,
                        "inputs": dict.fromkeys(fields, "") | values,
                    }
                    for key, values in pending.items()
                ],
            ).all()
        )
    table_id = table.id
    db.commit()
    return {
        "table_id": table_id,
        "inserted": inserted,
        "updated": updated,
        "next_cursor": next_cursor,
    }
