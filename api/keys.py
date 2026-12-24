import json
import os
from typing import Annotated, get_args

from fastapi import APIRouter, Depends, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, SecretStr
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from api.auth import Auth
from api.contracts import ProviderInfo
from api.paging import Paging
from shared.credentials import CredentialError, ModelProvider, Provider, reveal, seal
from shared.db import get_session
from shared.models import ProviderKey
from shared.provider_runtime import ProviderError, price
from shared.workspaces import workspace_id


class KeyRoute(APIRoute):
    """FastAPI's default validation errors can echo the submitted input."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def guarded(request):
            try:
                return await handler(request)
            except RequestValidationError:
                raise HTTPException(422, "Invalid credential request") from None
            except CredentialError as exc:
                raise HTTPException(503, str(exc)) from None

        return guarded


router = APIRouter(prefix="/keys", route_class=KeyRoute)
Database = Annotated[Session, Depends(get_session)]


def manage(auth: Auth):
    """Owners, or an owner's access key. An agent's token cannot change credentials."""
    if auth and (auth[1] not in ("session", "access") or auth[0]["role"] != "owner"):
        raise HTTPException(403, "Only a workspace owner can change provider keys")


def valid_key(value):
    if not (
        8 <= len(value) <= 4096
        and value.isascii()
        and value.isprintable()
        and " " not in value
    ):
        raise HTTPException(422, "Invalid credential")
    return value


class NewKey(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Provider
    key: SecretStr


# The OPENCLAY_PRICES entries behind each service, where they differ from its name.
PRICES = {
    "youcom": ["youcom", "youcom.page"],
    "apollo": ["apollo", "apollo.search", "apollo.contact"],
    "hunter": ["hunter", "hunter.contacts"],
    "fullenrich": ["fullenrich.mobile"],
    "firecrawl": ["firecrawl.page"],
    "zenrows": ["zenrows.page"],
}


def priced(name):
    try:
        price(name)
    except ProviderError:
        return False
    return True


def missing_prices(provider):
    """Without its price a service is never called, so say which prices are absent."""
    if provider not in get_args(ModelProvider):
        return [name for name in PRICES.get(provider, [provider]) if not priced(name)]
    try:
        names = list(json.loads(os.getenv("OPENCLAY_PRICES") or "{}"))
    except (ValueError, TypeError):
        names = []
    for name in names:
        model = name.removesuffix("/input")
        if (
            name.startswith(provider + "/")
            and model != name
            and priced(name)
            and priced(model + "/output")
        ):
            return []
    return [f"{provider}/MODEL/input", f"{provider}/MODEL/output"]


def masked(row: ProviderKey):
    return {
        "id": row.id,
        "provider": row.provider,
        "masked": "****" + reveal(row)[-4:],
        "missing_prices": missing_prices(row.provider),
    }


@router.post(
    "",
    status_code=201,
    response_model=ProviderInfo,
    dependencies=[Depends(manage)],
)
def add_key(body: NewKey, db: Database):
    value = valid_key(body.key.get_secret_value())
    stmt = insert(ProviderKey).values(
        workspace_id=workspace_id(db),
        provider=body.provider,
        ciphertext=seal(body.provider, value),
    )
    row = db.scalar(stmt.on_conflict_do_nothing().returning(ProviderKey))
    if row is None:
        raise HTTPException(409, "Delete the existing credential before replacing it")
    result = masked(row)
    db.commit()
    return result


@router.get("", response_model=list[ProviderInfo])
def list_keys(db: Database, page: Paging):
    return page.trim(
        [
            masked(row)
            for row in db.scalars(
                page.query(select(ProviderKey).order_by(ProviderKey.id))
            )
        ]
    )


@router.delete("/{key_id}", status_code=204, dependencies=[Depends(manage)])
def delete_key(key_id: int, db: Database):
    row = db.get(ProviderKey, key_id, populate_existing=True)
    if row is None:
        raise HTTPException(404, "Credential not found")
    db.delete(row)
    db.commit()
