"""Use only the caller's own workspace connections, never process-wide tokens."""

import hashlib
import json
import re
from typing import Annotated, Literal
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import select, text

from api.auth import Auth, Database
from api.contracts import DestinationInfo
from api.grid import grid
from api.keys import KeyRoute
from api.limits import one_of_few
from api.paging import Paging
from integrations import company_records, crm_fields, hubspot, salesforce, slack
from shared.credentials import cipher
from shared.integrations import decrypt, encrypt
from shared.models import Integration, Row
from shared.sandbox import enabled
from shared.workspaces import workspace_id

router = APIRouter(prefix="/v1", route_class=KeyRoute)
Provider = Literal["hubspot", "salesforce", "slack", "pipedrive", "attio"]


def manage(auth: Auth):
    if auth and (auth[1] != "session" or auth[0]["role"] != "owner"):
        raise HTTPException(403, "Owner session required")


class Connection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: SecretStr | None = None
    instance_url: SecretStr | None = None
    client_id: SecretStr | None = None
    client_secret: SecretStr | None = None
    webhook_url: SecretStr | None = None
    events: list[Literal["run.finished", "alert.raised"]] = Field(
        default_factory=list, max_length=2
    )


def validate(provider, body):
    fields = {
        key: getattr(body, key).get_secret_value()
        for key in (
            "token",
            "instance_url",
            "client_id",
            "client_secret",
            "webhook_url",
        )
        if getattr(body, key) is not None
    }
    expected = {
        "hubspot": {"token"},
        "pipedrive": {"token", "instance_url"},
        "attio": {"token"},
        "salesforce": {"instance_url", "client_id", "client_secret"},
        "slack": {"webhook_url"},
    }
    invalid = HTTPException(422, f"Invalid {provider} credential")
    if fields.keys() != expected[provider] or (body.events and provider != "slack"):
        raise invalid
    if any(not re.fullmatch(r"[!-~]{6,4096}", v) for v in fields.values()):
        raise invalid
    try:
        if provider == "salesforce":
            url = urlsplit(fields["instance_url"])
            if (
                url.path not in ("", "/")
                or url.port not in (None, 443)
                or url.username is not None
                or url.query
                or url.fragment
            ):
                raise invalid
        elif provider == "pipedrive":
            company_records.pipedrive_url(fields["instance_url"])
        elif provider == "slack":
            url = urlsplit(slack.check_url(fields["webhook_url"]))
            if (
                url.query
                or url.fragment
                or url.username is not None
                or not re.fullmatch(
                    r"/services/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+", url.path
                )
            ):
                raise invalid
    except (slack.SlackError, ValueError):
        raise invalid from None
    return fields


def masked(row):
    return {
        "provider": row.provider,
        "masked": "****" + row.suffix,
        "events": row.events,
    }


def connection(db, provider):
    return db.scalar(
        select(Integration).filter_by(provider=provider, workspace_id=workspace_id(db))
    )


@router.get(
    "/integrations",
    dependencies=[Depends(manage)],
    response_model=list[DestinationInfo],
)
def connections(db: Database, page: Paging):
    return page.trim(
        [
            masked(row)
            for row in db.scalars(
                page.query(select(Integration).order_by(Integration.provider))
            )
        ]
    )


@router.put(
    "/integrations/{provider}",
    dependencies=[Depends(manage)],
    response_model=DestinationInfo,
)
def save(provider: Provider, body: Connection, db: Database):
    fields = validate(provider, body)
    # Test mode calls nothing outside.
    if provider == "salesforce" and not enabled(db):
        try:
            salesforce.sign_in(**fields)
        except salesforce.SignInError as exc:
            raise HTTPException(422, str(exc)) from None
    wid = workspace_id(db)
    ciphertext = encrypt(wid, provider, fields)
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 1))"),
        {"key": f"{wid}:{provider}"},
    )
    # Give rotations a new identity. Pending posts to the old destination expire.
    old = connection(db, provider)
    if old:
        db.delete(old)
        db.flush()
    row = Integration(
        workspace_id=wid,
        provider=provider,
        ciphertext=ciphertext,
        suffix=(
            fields.get("token") or fields.get("client_id") or fields["webhook_url"]
        )[-4:],
        events=sorted(set(body.events)),
    )
    db.add(row)
    result = masked(row)
    db.commit()
    return result


@router.delete(
    "/integrations/{provider}", status_code=204, dependencies=[Depends(manage)]
)
def remove(provider: Provider, db: Database):
    row = connection(db, provider)
    if not row:
        raise HTTPException(404, "Integration not found")
    db.delete(row)
    db.commit()


class Push(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mapping: dict[
        str, Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,99}$")]
    ] = Field(min_length=1, max_length=256)
    domain_field: str = "domain"
    only: str | None = None


class HubSpotPush(Push):
    create_properties: bool = False


class RecordPush(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mapping: dict[str, str] = Field(min_length=1, max_length=256)
    cursor: str | None = Field(None, min_length=1, max_length=4096)
    id_field: str | None = Field(None, min_length=1, max_length=256)
    only: str | None = None


class PushPage:
    """Read a bounded slice in row ID order, even if earlier rows are deleted."""

    limit = 25

    def __init__(self, table_id, connection, body):
        selection = json.dumps(body.model_dump(exclude={"cursor"}), sort_keys=True)
        self.scope = [
            "push",
            connection.workspace_id,
            connection.id,
            table_id,
            hashlib.sha256(selection.encode()).hexdigest(),
        ]
        self.after = 0
        self.next_cursor = None
        if body.cursor:
            try:
                scope, after = json.loads(cipher().decrypt(body.cursor.encode()))
                if scope != self.scope or not isinstance(after, int):
                    raise ValueError
                self.after = after
            except (InvalidToken, ValueError, TypeError):
                raise HTTPException(
                    422, "Use the cursor for this table, connection and mapping"
                ) from None

    def query(self, stmt):
        return stmt.where(Row.id > self.after).limit(self.limit + 1)

    def trim(self, rows):
        if len(rows) > self.limit:
            token = json.dumps([self.scope, rows[self.limit - 1].id])
            self.next_cursor = cipher().encrypt(token.encode()).decode()
        return rows[: self.limit]


class Notify(BaseModel):
    model_config = ConfigDict(extra="forbid")
    only: str | None = None
    show: list[str] = Field(default_factory=list, max_length=100)


def inputs(db, table_id, provider, body):
    # The libraries consume the HTTP grid shape, including stringified column IDs.
    row = connection(db, provider)
    sandbox = enabled(db)
    page = None
    if isinstance(body, RecordPush) and row and not sandbox:
        page = PushPage(table_id, row, body)
    data = grid(table_id, db, page)
    if page:
        data["next_cursor"] = page.next_cursor
    for item in data["rows"]:
        item["values"] = {str(k): v for k, v in item["values"].items()}
    if not row and not sandbox:
        raise HTTPException(
            422, f"Save a {provider} credential in this workspace first"
        )
    names = {c["name"] for c in data["columns"]}
    requested = set(body.show if isinstance(body, Notify) else body.mapping)
    if body.only is not None:
        requested.add(body.only)
    if not requested <= names:
        raise HTTPException(422, "Choose existing columns")
    if isinstance(body, Push) and body.domain_field not in data["fields"]:
        raise HTTPException(422, "Choose an existing domain field")
    return data, None if sandbox else decrypt(row)


def sanitized(value, fields):
    # Salesforce can report a partial failure inside an otherwise successful response.
    if isinstance(value, dict):
        return {sanitized(k, fields): sanitized(v, fields) for k, v in value.items()}
    if isinstance(value, list):
        return [sanitized(v, fields) for v in value]
    if isinstance(value, str):
        for secret in fields.values():
            value = value.replace(secret, "[redacted]")
    return value


def push(db, table_id, provider, body):
    data, fields = inputs(db, table_id, provider, body)
    if fields is None:
        return {"test_mode": True, "rows": len(data["rows"])}
    library = hubspot if provider == "hubspot" else salesforce
    try:
        if provider == "hubspot":
            crm = hubspot.HubSpot(fields["token"])
        else:
            # Tokens expire within hours, so every push gets its own.
            url, token = salesforce.sign_in(**fields)
            fields = {**fields, "instance_url": url, "token": token}
            crm = salesforce.Salesforce(url, token)
        try:
            result = library.push(crm, data, **body.model_dump())
        finally:
            crm.client.close()
    except salesforce.SignInError as exc:
        raise HTTPException(502, str(exc)) from None
    except (
        hubspot.HubSpotError,
        salesforce.SalesforceError,
        httpx.HTTPError,
        ValueError,
        LookupError,
        TypeError,
    ):
        raise HTTPException(502, f"{provider} push failed") from None
    return sanitized(result, fields)


@router.post("/tables/{table_id}/push/hubspot")
def push_hubspot(table_id: int, body: HubSpotPush, db: Database):
    return push(db, table_id, "hubspot", body)


@router.post("/tables/{table_id}/push/salesforce")
def push_salesforce(table_id: int, body: Push, db: Database):
    return push(db, table_id, "salesforce", body)


class CompanyField(BaseModel):
    key: str
    label: str
    type: str


def provider_error(provider, exc):
    if isinstance(exc, company_records.RequestError) and exc.status in (401, 403):
        return HTTPException(502, f"{provider} refused the connection")
    if isinstance(exc, company_records.RequestError) and exc.status == 429:
        return HTTPException(502, f"{provider} reached its request limit. Send again later")
    return HTTPException(502, f"Could not read {provider} company fields")


def definitions(provider, fields):
    try:
        return crm_fields.writable(provider, fields)
    except (ValueError, LookupError, TypeError, AttributeError) as exc:
        raise provider_error(provider, exc) from None


@router.get("/integrations/{provider}/fields", dependencies=[Depends(manage)])
def company_fields(
    provider: Literal["hubspot", "salesforce", "pipedrive", "attio"], db: Database
) -> list[CompanyField]:
    """List writable company fields for the workspace owner. Test mode uses sample fields."""
    if enabled(db):
        available = crm_fields.SAMPLES[provider]
    else:
        row = connection(db, provider)
        if not row:
            raise HTTPException(
                422, f"Save a {provider} credential in this workspace first"
            )
        fields = decrypt(row)
        db.rollback()
        available = definitions(provider, fields)
    return [
        CompanyField(key=k, label=v.label, type=v.type) for k, v in available.items()
    ]


def push_records(db, table_id, provider, body):
    data, fields = inputs(db, table_id, provider, body)
    key = body.id_field or provider + "_id"
    if key not in data["fields"]:
        raise HTTPException(422, "Choose an existing record ID field")
    try:
        company_records.validate_mapping(provider, body.mapping)
        failed = []
        pending = company_records.updates(
            provider, data, body.mapping, key, body.only, failed
        )
    except ValueError:
        raise HTTPException(
            422, "Check the destination fields and record IDs"
        ) from None
    if fields is None:
        return {"test_mode": True, "rows": len(data["rows"])}
    # No ORM objects are needed while waiting on the CRM, including rate limits.
    db.rollback()
    available = definitions(provider, fields) if pending else {}
    try:
        updated = company_records.push(provider, fields, pending, available, failed)
    except company_records.RequestError as exc:
        raise provider_error(provider, exc) from None
    return {
        "updated": updated,
        "failed": failed,
        "next_cursor": data["next_cursor"],
        "created": 0,
        "left_out": hubspot.left_out(data, body.only),
    }


@router.post(
    "/tables/{table_id}/push/pipedrive",
    dependencies=[Depends(manage), Depends(one_of_few)],
)
def push_pipedrive(table_id: int, body: RecordPush, db: Database):
    """Owner session required. Update organizations by pipedrive_id or id_field.
    Map columns to name, website, employee_count or custom field hashes.
    Pass next_cursor as cursor until null. Counts and failed records are per page.
    """
    return push_records(db, table_id, "pipedrive", body)


@router.post(
    "/tables/{table_id}/push/attio",
    dependencies=[Depends(manage), Depends(one_of_few)],
)
def push_attio(table_id: int, body: RecordPush, db: Database):
    """Owner session required. Update companies by attio_id or id_field.
    Map columns to writable attribute slugs. Supplied multiselect values replace
    the previous selection.
    Pass next_cursor as cursor until null. Counts and failed records are per page.
    """
    return push_records(db, table_id, "attio", body)


@router.post("/tables/{table_id}/notify/slack")
def notify(table_id: int, body: Notify, db: Database):
    data, fields = inputs(db, table_id, "slack", body)
    if fields is None:
        return {"posted": True, "test_mode": True}
    try:
        slack.post(fields["webhook_url"], slack.message(data, body.only, body.show))
    except (slack.SlackError, httpx.HTTPError, ValueError):
        raise HTTPException(502, "Slack notification failed") from None
    return {"posted": True}
