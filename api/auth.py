"""Authenticate once per request. Never take workspace identity from request data."""

import os
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from api.contracts import AccessKeyInfo, IssuedKey
from api.paging import Paging
from api.requests import admit
from api.versions import attribution
from shared.auth import digest, issue_token
from shared.db import get_session
from shared.models import AccessKey, Membership, OAuthGrant, User
from shared.workspaces import DEFAULT_WORKSPACE, workspace_scope

Database = Annotated[Session, Depends(get_session)]
bearer = HTTPBearer(auto_error=False)
router = APIRouter(prefix="/v1")


SESSION_COOKIE = "__Host-openclay"


def origin():
    from urllib.parse import urlsplit

    url = os.getenv("OPENCLAY_ORIGIN", "").rstrip("/")
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.path
        or parsed.query
        or parsed.fragment
    ):
        raise HTTPException(
            503, "Configure OPENCLAY_ORIGIN with the public HTTPS origin"
        )
    return url


def same_origin(request: Request):
    if request.headers.get("origin") != origin():
        raise HTTPException(403, "Same-origin request required")


def authenticate(
    request: Request,
    db: Database,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
):
    if os.getenv("OPENCLAY_AUTH", "off") == "off":
        # An unauthenticated local API must never validate arbitrary MCP credentials.
        with workspace_scope(db, DEFAULT_WORKSPACE), attribution(db, "local"):
            yield None
        return
    invalid = HTTPException(
        401, "Invalid or expired token", headers={"WWW-Authenticate": "Bearer"}
    )
    if "authorization" in request.headers:
        if credentials is None or len(request.headers.getlist("authorization")) != 1:
            raise invalid
        token = credentials.credentials
    else:
        token = request.cookies.get(SESSION_COOKIE)
        if not token or not token.startswith("ocs_"):
            raise invalid
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            same_origin(request)
    request.state.token_digest = digest(token)
    if token.startswith("ocm_"):
        model = OAuthGrant
        conditions = (
            model.access_digest == request.state.token_digest,
            model.resource == os.getenv("OPENCLAY_MCP_URL"),
            model.access_expires_at > func.now(),
            model.expires_at > func.now(),
        )
    else:
        model = AccessKey
        conditions = (
            model.digest == request.state.token_digest,
            or_(model.expires_at.is_(None), model.expires_at > func.now()),
        )
    record = db.execute(
        select(model, Membership.role, User.email)
        .join_from(model, Membership)
        .join(User, User.id == Membership.user_id)
        .where(*conditions)
    ).one_or_none()
    if not record:
        raise invalid
    key, role, email = record
    request.state.company = model is AccessKey and key.company
    identity = user_info(key.user_id, email, key.workspace_id, role)
    with workspace_scope(db, key.workspace_id), attribution(db, email):
        if model is AccessKey and key.kind == "access":
            admit(db, key, request)
        yield identity, "mcp" if model is OAuthGrant else key.kind


def emails(setting):
    return os.getenv(setting, "").lower().replace(",", " ").split()


def user_info(uid, email, wid, role):
    return {
        "workspace_id": wid,
        "user": {"id": uid, "email": email},
        "role": role,
        "admin": email in emails("OPENCLAY_ADMIN_EMAILS"),
        "scopes": ["read", "write"],
    }


Auth = Annotated[tuple[dict, str] | None, Depends(authenticate)]


def identity(auth: Auth):
    if not auth:
        raise HTTPException(401, "Authentication disabled")
    return auth[0]


def owner(auth: Auth):
    if not auth or auth[1] != "session" or auth[0]["role"] != "owner":
        raise HTTPException(403, "Owner session required")
    return auth[0]


@router.get("/me")
def me(caller: Annotated[dict, Depends(identity)]):
    return caller


Owner = Annotated[dict, Depends(owner)]


def for_good(auth):
    """Only owners, and no agent, may delete what nobody can bring back."""
    if auth and (auth[0]["role"] != "owner" or auth[1] == "mcp"):
        raise HTTPException(403, "Only a workspace owner can delete this for good")


class NewAccessKey(BaseModel):
    name: str = Field(min_length=1, max_length=120)


def masked(key):
    return {"id": key.id, "name": key.name, "masked": "****" + key.suffix}


@router.post("/access-keys", status_code=201, response_model=IssuedKey)
def create_key(body: NewAccessKey, db: Database, caller: Owner):
    token = issue_token(
        db, caller["workspace_id"], caller["user"]["id"], kind="access", name=body.name
    )
    key = db.scalar(select(AccessKey).filter_by(digest=digest(token)))
    result = {**masked(key), "token": token}
    db.commit()
    return result


@router.get("/access-keys", response_model=list[AccessKeyInfo])
def list_keys(db: Database, caller: Owner, page: Paging):
    return page.trim(
        [
            masked(key)
            for key in db.scalars(
                page.query(
                    select(AccessKey)
                    .filter_by(workspace_id=caller["workspace_id"], kind="access")
                    .order_by(AccessKey.id)
                )
            )
        ]
    )


@router.delete("/access-keys/{key_id}", status_code=204)
def revoke(key_id: int, db: Database, caller: Owner):
    key = db.scalar(
        select(AccessKey).filter_by(
            id=key_id, workspace_id=caller["workspace_id"], kind="access"
        )
    )
    if key is None:
        raise HTTPException(404, "Unknown access key")
    db.delete(key)
    db.commit()
