"""Columns that read any web API, and the keys those APIs need."""

import re
from decimal import Decimal
from typing import Annotated, Any, Literal
from urllib.parse import parse_qsl, urlsplit

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import delete, select

from api.auth import Auth, Database
from api.columns import Name, editable, save
from api.contracts import ColumnInfo
from api.keys import KeyRoute, manage, valid_key
from api.limits import one_of_few
from api.paging import Paging
from shared.credentials import CredentialError
from shared.hooks import destination
from shared.http_column import (
    PLACE,
    Blank,
    call_once,
    convert,
    names,
    pick,
    saved_keys,
    shown,
)
from shared.integrations import decrypt, encrypt
from shared.models import Column, HttpSecret, ResearchColumn, Row
from shared.provider_runtime import ProviderError
from shared.runs import latest
from shared.sandbox import enabled
from shared.workspaces import recipe_spec, workspace_id

router = APIRouter(prefix="/v1")
keys = APIRouter(prefix="/v1/http-keys", route_class=KeyRoute)
SENSITIVE = re.compile(
    r"authorization|auth(?!or)|cookie|passw|secret|token|signature"
    r"|(^|api|app|access|private|subscription)[-_.]?key$",
    re.IGNORECASE,
)
OURS = {
    "host",
    "content-length",
    "transfer-encoding",
    "connection",
    "accept-encoding",
    "content-type",
}


PARTS = {"url", "headers", "body"}


def people_only(auth: Auth):
    """A page an agent reads must not talk it into sending rows to a stranger."""
    # Scripts and agents use access keys, so only a signed-in person will do.
    if auth and auth[1] != "session":
        raise HTTPException(403, "Only people can set up HTTP columns")


People = Depends(people_only)


def sees_request(auth):
    """A web address, header or body can hold a secret that nobody noticed."""
    return not auth or (auth[1] == "session" and auth[0]["role"] == "owner")


def key_access(auth, request):
    """A saved key can do anything its website allows, so owners decide its use."""
    if auth and auth[0]["role"] != "owner" and names(request)[1]:
        raise HTTPException(403, "Ask a workspace owner to set up a saved key here")


class HttpRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(min_length=1, max_length=2048)
    method: Literal["GET", "POST"] = "GET"
    headers: dict[str, str] = Field(default_factory=dict, max_length=20)
    body: dict[str, Any] | list[Any] | None = None
    path: str = Field("", max_length=300)
    value_type: Literal["number", "bool", "string", "date", "list"] = "string"
    cost: Decimal = Field(Decimal(0), ge=0, le=100, decimal_places=8)


class HttpColumn(HttpRequest):
    name: Name

    @property
    def params(self):
        return {}


def pairs(item):
    """Every named piece of text in a JSON body."""
    for name, value in item.items() if isinstance(item, dict) else enumerate(item):
        if isinstance(value, str):
            yield str(name), value
        elif isinstance(value, dict | list):
            yield from pairs(value)


def http_request(db, body):
    """Check the request before saving it, and leave out the parts not in use."""
    try:
        target = destination(PLACE.sub("x", body.url))
        # The website is fixed. A row's value must never choose where a key goes.
        if urlsplit(body.url).netloc != target.netloc:
            raise ValueError
    except ValueError:
        raise HTTPException(
            422, "Use a public https address with a fixed website name"
        ) from None
    if body.method == "GET" and body.body is not None:
        raise HTTPException(422, "Only a POST request can have a body")
    for name, value in body.headers.items():
        if (
            not re.fullmatch(r"[A-Za-z0-9!#$%&'*+.^_`|~-]{1,100}", name)
            or name.lower() in OURS
            or len(value) > 2000
            or not value.isprintable()
        ):
            raise HTTPException(422, "Remove or correct the header " + name[:100])
    query = parse_qsl(urlsplit(body.url).query, keep_blank_values=True)
    for name, value in [*body.headers.items(), *query, *pairs(body.body or [])]:
        # Column settings are visible to everyone and are exported with recipes.
        if SENSITIVE.search(name) and value.strip() and not PLACE.search(value):
            raise HTTPException(422, f"Save the value of {name} as a key first")
    request = {"method": body.method, "url": body.url}
    if body.headers:
        request["headers"] = body.headers
    if body.body is not None:
        request["body"] = body.body
        if len(str(body.body)) > 20000 or "\x00" in str(body.body):
            raise HTTPException(422, "The body is too long")
    try:
        saved_keys(db, request)
    except CredentialError as error:
        raise HTTPException(422, str(error)) from None
    return request


def http_spec(db, body, table, columns):
    request = http_request(db, body)
    used = names(request)[0]
    if unknown := used - set(table.input_fields) - set(columns):
        raise HTTPException(422, "Unknown column " + sorted(unknown)[0][:100])
    if not used:
        raise HTTPException(422, "Use at least one column in the request")
    return {
        "type": "research",
        "source": "http",
        "prompt": body.name,
        "fact_key": body.name,
        "value_type": body.value_type,
        "inputs": sorted(used & set(table.input_fields)),
        "depends_on": sorted(used - set(table.input_fields)),
        "tools": ["http"],
        "request": request,
        "path": body.path,
        "cost": str(body.cost),
    }


def column_names(db, table_id):
    return db.scalars(select(Column.name).filter_by(table_id=table_id)).all()


@router.post(
    "/tables/{table_id}/http",
    status_code=201,
    response_model=ColumnInfo,
    dependencies=[People],
)
def add_http_column(table_id: int, body: HttpColumn, db: Database, auth: Auth):
    """Add a column that reads one value from a web API for each row."""
    key_access(auth, body.model_dump(include=PARTS))
    table = editable(db, table_id)
    spec = http_spec(db, body, table, column_names(db, table_id))
    return save(db, table, body, spec, ResearchColumn)


@router.put(
    "/tables/{table_id}/http/{column_id}",
    response_model=ColumnInfo,
    dependencies=[People],
)
def edit_http_column(
    table_id: int, column_id: int, body: HttpColumn, db: Database, auth: Auth
):
    """Replace the request behind an HTTP column. Its name stays the same."""
    key_access(auth, body.model_dump(include=PARTS))
    table = editable(db, table_id)
    col = db.get(Column, column_id, populate_existing=True)
    if col is None or col.table_id != table.id:
        raise HTTPException(404, "Unknown column")
    current = recipe_spec(db, col.recipe_version_hash)
    if body.name != col.name or current.get("source") != "http":
        raise HTTPException(422, "Keep column name and type")
    spec = http_spec(db, body, table, column_names(db, table_id))
    # A renamed column keeps the name its earlier results were saved under.
    spec["fact_key"] = current["fact_key"]
    return save(db, table, body, spec, ResearchColumn, col)


class Trial(HttpRequest):
    row_id: int


@router.post(
    "/tables/{table_id}/http/try", dependencies=[People, Depends(one_of_few)]
)
def try_http_request(table_id: int, body: Trial, db: Database, auth: Auth) -> dict:
    """Send the request once for one row and return the reply, without saving a value."""
    key_access(auth, body.model_dump(include=PARTS))
    row = db.get(Row, body.row_id, populate_existing=True)
    if row is None or row.table_id != table_id:
        raise HTTPException(404, "Unknown row")
    if enabled(db):
        raise HTTPException(409, "Turn off test mode to send a real request")
    request = http_request(db, body)
    ids = {
        c.id: c.name for c in db.scalars(select(Column).filter_by(table_id=table_id))
    }
    cells = latest(db, [row.id], list(ids)).get(row.id, {})
    values = {**row.inputs, **{ids[c]: item.value for c, item in cells.items()}}
    if unknown := names(request)[0] - set(row.inputs) - set(ids.values()):
        raise HTTPException(422, "Unknown column " + sorted(unknown)[0][:100])
    try:
        sent = shown(request, values)
        result = call_once(db, request, values, body.cost).data
    except Blank:
        raise HTTPException(422, "This row has no value for the request") from None
    except (ProviderError, CredentialError) as error:
        raise HTTPException(422, str(error)) from None
    db.commit()
    value = convert(pick(result["reply"], body.path), body.value_type)
    return {"url": sent["url"], **result, "value": value}


class NewSecret(BaseModel):
    model_config = ConfigDict(extra="forbid")
    host: str = Field(max_length=253)
    key: SecretStr


class SecretInfo(BaseModel):
    name: str
    host: str
    masked: str


def masked(row):
    return {
        "name": row.name,
        "host": row.host,
        "masked": "****" + decrypt(row)[-4:],
    }


SecretName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,62}$")]


@keys.put("/{name}", response_model=SecretInfo, dependencies=[Depends(manage)])
def save_http_key(name: SecretName, body: NewSecret, db: Database):
    """Save or replace a key that HTTP columns may send to one website only."""
    try:
        host = destination(f"https://{body.host}/").hostname
        if host != body.host:
            raise ValueError
    except ValueError:
        raise HTTPException(422, "Enter a website such as api.example.com") from None
    value = valid_key(body.key.get_secret_value())
    # A replaced key gets a new id, so replies to the old key are not reused.
    db.execute(delete(HttpSecret).where(HttpSecret.name == name))
    row = HttpSecret(name=name, host=host)
    row.ciphertext = encrypt(workspace_id(db), row.provider, value)
    db.add(row)
    db.flush()
    result = masked(row)
    db.commit()
    return result


@keys.get("", response_model=list[SecretInfo])
def list_http_keys(db: Database, page: Paging):
    """List the saved keys for HTTP columns with all but four characters hidden."""
    rows = db.scalars(page.query(select(HttpSecret).order_by(HttpSecret.id)))
    return page.trim([masked(row) for row in rows])


@keys.delete("/{name}", status_code=204, dependencies=[Depends(manage)])
def delete_http_key(name: str, db: Database):
    """Delete a saved key. Columns that use it stop working until it is saved again."""
    if not db.execute(delete(HttpSecret).where(HttpSecret.name == name)).rowcount:
        raise HTTPException(404, "Unknown key")
    db.commit()
