"""Read company records through saved connections, never through global tokens."""

import re
from typing import Literal
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from api.auth import Database
from api.columns import editable
from api.integrations import connection, manage
from api.keys import KeyRoute
from integrations import hubspot, salesforce
from shared.domains import normalize_domain
from shared.integrations import decrypt
from shared.models import Row, Table
from shared.sandbox import enabled

router = APIRouter(prefix="/v1", route_class=KeyRoute)
FIELDS = {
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


def companies(crm):
    params = {"limit": "100", "properties": ",".join(FIELDS["hubspot"].values())}
    seen = set()
    while True:
        page = crm.call("GET", "/crm/v3/objects/companies?" + urlencode(params)).json()
        for record in page["results"]:
            yield record["id"], record["properties"]
        cursor = page.get("paging", {}).get("next")
        if cursor is None:
            return
        after = cursor["after"]
        if (
            not isinstance(after, str)
            or not after
            or after in seen
            or len(after) > 1024
        ):
            raise ValueError
        seen.add(after)
        params["after"] = after


def accounts(crm):
    names = ", ".join(FIELDS["salesforce"].values())
    page = crm.call(
        "GET", "/query", params={"q": f"SELECT Id, {names} FROM Account ORDER BY Id"}
    )
    seen = set()
    while True:
        for record in page["records"]:
            yield record["Id"], record
        if page["done"] is True:
            return
        path = page["nextRecordsUrl"].removeprefix(
            f"/services/data/{salesforce.VERSION}"
        )
        if not re.fullmatch(r"/query/[A-Za-z0-9_-]+", path) or path in seen:
            raise ValueError
        seen.add(path)
        page = crm.call("GET", path)


def read_records(provider, fields):
    try:
        if provider == "hubspot":
            crm = hubspot.HubSpot(fields["token"])
            records = companies(crm)
        else:
            crm = salesforce.Salesforce(*salesforce.sign_in(**fields))
            records = accounts(crm)
        pending = {}
        try:
            for key, record in records:
                if not isinstance(key, str) or not re.fullmatch(
                    r"[a-zA-Z0-9_-]{1,128}", key
                ):
                    raise ValueError
                values = {}
                for target, source in FIELDS[provider].items():
                    value = record.get(source)
                    if value is not None and str(value).strip():
                        if not isinstance(value, (int, float, str)) or "\x00" in str(
                            value
                        ):
                            raise ValueError
                        values[target] = str(value).strip()
                for site in (values.pop("domain", ""), values.get("website", "")):
                    try:
                        values["domain"] = normalize_domain(site)
                        break
                    except ValueError:
                        continue
                pending[key] = {provider + "_id": key, **values}
        finally:
            crm.client.close()
        return pending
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


@router.post("/tables/import/crm/{provider}", dependencies=[Depends(manage)])
def import_crm(
    provider: Literal["hubspot", "salesforce"], body: ImportCRM, db: Database
):
    """Create a company table or refresh by CRM ID. Leave missing values and absent rows intact."""
    key = provider + "_id"
    fields = [
        key,
        "domain",
        "name",
        "website",
        "industry",
        "city",
        "country",
        "employees",
    ]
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
    pending = read_records(provider, decrypt(row))
    # Wait until after remote paging to take the table lock.
    if table is not None:
        table = editable(db, body.table_id)
    else:
        table = Table(
            name=body.name
            or (
                "HubSpot companies" if provider == "hubspot" else "Salesforce accounts"
            ),
            row_key_field=key,
            input_fields=fields,
        )
        db.add(table)
        db.flush()
    inserted = updated = 0
    for row in db.scalars(
        select(Row).filter_by(table_id=table.id).execution_options(yield_per=500)
    ):
        incoming = pending.pop(row.row_key, None)
        if incoming and any(row.inputs.get(k) != v for k, v in incoming.items()):
            row.inputs = {**row.inputs, **incoming}
            updated += 1
    for record_id, values in pending.items():
        db.add(
            Row(
                table_id=table.id,
                row_key=record_id,
                inputs=dict.fromkeys(fields, "") | values,
            )
        )
        inserted += 1
    table_id = table.id
    db.commit()
    return {"table_id": table_id, "inserted": inserted, "updated": updated}
