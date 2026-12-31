"""OAuth authorization server for the configured MCP resource."""

import base64
import os
import re
import secrets
from datetime import UTC, datetime, timedelta
from html import escape
from typing import Annotated
from urllib.parse import parse_qsl, urlencode, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import delete, func, or_, select

from api.auth import SESSION_COOKIE, Database, origin, same_origin
from api.signin import google_ready, hosted, pkce
from shared.auth import digest
from shared.models import AccessKey, OAuthClient, OAuthGrant, OAuthRefresh, Workspace

METHODS = ("none", "client_secret_basic", "client_secret_post")
GRANTS = ("authorization_code", "refresh_token")
NO_STORE = {
    "Cache-Control": "no-store",
    "Pragma": "no-cache",
    "Referrer-Policy": "no-referrer",
}
PUBLIC = {**NO_STORE, "Access-Control-Allow-Origin": "*"}


def resource():
    value = os.getenv("OPENCLAY_MCP_URL", "")
    url = urlsplit(value)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username is not None
        or url.fragment
    ):
        raise HTTPException(503, "Configure the public HTTPS MCP URL")
    return value


router = APIRouter(dependencies=[Depends(hosted), Depends(resource)])


def error(code="invalid_request"):
    headers = PUBLIC
    if code == "invalid_client":
        headers = {**PUBLIC, "WWW-Authenticate": "Basic"}
    return JSONResponse(
        {"error": code}, 401 if code == "invalid_client" else 400, headers=headers
    )


@router.options("/register")
@router.options("/token")
@router.options("/revoke")
@router.options("/.well-known/oauth-authorization-server")
def preflight():
    return Response(
        status_code=204,
        headers={
            **PUBLIC,
            "Access-Control-Allow-Methods": "POST, GET, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type, Authorization, MCP-Protocol-Version",
        },
    )


@router.get("/.well-known/oauth-authorization-server")
def metadata():
    issuer = origin()
    return JSONResponse(
        {
            "issuer": issuer,
            "authorization_endpoint": issuer + "/authorize",
            "token_endpoint": issuer + "/token",
            "registration_endpoint": issuer + "/register",
            "revocation_endpoint": issuer + "/revoke",
            "response_types_supported": ["code"],
            "grant_types_supported": GRANTS,
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": METHODS,
            "revocation_endpoint_auth_methods_supported": METHODS,
            "scopes_supported": ["read", "write"],
        },
        headers=PUBLIC,
    )


class Registration(BaseModel):
    redirect_uris: list[str] = Field(min_length=1, max_length=10)
    client_name: str = Field(default="Unnamed client", min_length=1, max_length=100)
    token_endpoint_auth_method: str = "client_secret_basic"
    grant_types: list[str] = ["authorization_code"]
    response_types: list[str] = ["code"]
    scope: str = "read write"


def redirect_allowed(value):
    if (
        len(value) > 2048
        or not value.isascii()
        or re.search(r"[\x00-\x20\x7f\\#]", value)
    ):
        return False
    try:
        url = urlsplit(value)
        if (
            not url.hostname
            or url.username is not None
            or url.port == 0
            or "%" in url.netloc
        ):
            return False
        if {"state", "code", "error", "iss"} & dict(parse_qsl(url.query)).keys():
            return False
        return url.scheme == "https" or (
            url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1")
        )
    except ValueError:
        return False


async def limited(request: Request):
    data = bytearray()
    async for part in request.stream():
        if len(data) + len(part) > 16384:
            raise HTTPException(413, "Request too large")
        data.extend(part)
    return bytes(data)


@router.post("/register")
def register(raw: Annotated[bytes, Depends(limited)], db: Database):
    try:
        body = Registration.model_validate_json(raw)
    except ValidationError:
        return error("invalid_client_metadata")
    if any(ord(c) < 32 for c in body.client_name):
        return error("invalid_client_metadata")
    if not all(map(redirect_allowed, body.redirect_uris)):
        return error("invalid_redirect_uri")
    method = body.token_endpoint_auth_method
    if (
        method not in METHODS
        or "authorization_code" not in body.grant_types
        or set(body.grant_types) - set(GRANTS)
        or body.response_types != ["code"]
        or set(body.scope.split()) != {"read", "write"}
    ):
        return error("invalid_client_metadata")
    secret = secrets.token_urlsafe(32) if method != "none" else None
    cid = secrets.token_urlsafe(24)
    forgotten = (
        select(OAuthClient.id)
        .where(
            OAuthClient.unused_until <= func.now(),
            ~select(OAuthGrant.id).filter_by(client_id=OAuthClient.id).exists(),
        )
        .with_for_update(skip_locked=True)
    )
    db.execute(delete(OAuthClient).where(OAuthClient.id.in_(forgotten)))
    db.add(
        OAuthClient(
            id=cid,
            name=body.client_name,
            redirects=body.redirect_uris,
            method=method,
            refresh="refresh_token" in body.grant_types,
            secret_digest=digest(secret) if secret else None,
            unused_until=datetime.now(UTC) + timedelta(days=1),
        )
    )
    db.commit()
    result = {
        **body.model_dump(),
        "client_id": cid,
        "client_id_issued_at": int(datetime.now(UTC).timestamp()),
    }
    if secret:
        result.update(client_secret=secret, client_secret_expires_at=0)
    return JSONResponse(result, status_code=201, headers=PUBLIC)


def page(contents):
    return HTMLResponse(
        """<!doctype html><html lang="en"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Connect to Open Prospect</title><style>
    body{font:1rem/1.55 system-ui;color:#172c2a;margin:12vh auto;max-width:29rem;padding:1.5rem;overflow-wrap:anywhere}
    h1{line-height:1.15;letter-spacing:-.035em}small{letter-spacing:.12em;color:#32645e}
    button,a{font:inherit;color:#175c50}button{cursor:pointer;padding:.6rem 1.2rem;border:1px solid #175c50;background:white;border-radius:.4rem;margin:.5rem .4rem 0 0}
    button[value=allow]{color:white;background:#175c50}</style>
    <main><small>AMBROSE / OPEN PROSPECT</small>"""
        + contents
        + "</main></html>",
        headers={
            **NO_STORE,
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
            "X-Frame-Options": "DENY",
        },
    )


def browser_session(request, db):
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    return db.scalar(
        select(AccessKey).where(
            AccessKey.digest == digest(token),
            AccessKey.kind == "session",
            AccessKey.expires_at > func.now(),
        )
    )


@router.get("/authorize")
def authorize(request: Request, db: Database):
    q = request.query_params
    if (
        len(q.multi_items()) != len(q)
        or len(request.url.query) > 8192
        or any("\x00" in v for v in q.values())
    ):
        return error()
    client = db.get(OAuthClient, q.get("client_id", ""))
    redirect = q.get("redirect_uri", "")
    challenge = q.get("code_challenge", "")
    if not client or redirect not in client.redirects:
        return error()
    if q.get("resource") != resource():
        return error("invalid_target")
    if (
        q.get("response_type") != "code"
        or q.get("code_challenge_method") != "S256"
        or not re.fullmatch(r"[A-Za-z0-9_-]{43}", challenge)
    ):
        return error()
    if set(q.get("scope", "read write").split()) != {"read", "write"}:
        return error("invalid_scope")
    session = browser_session(request, db)
    if not session:
        ways = '<a target="_blank" rel="noopener" href="/sign-in">Sign in with email</a>'
        if google_ready():
            ways = (
                '<a target="_blank" rel="noopener" href="/api/v1/auth/google">Sign in with Google</a> or '
                '<a target="_blank" rel="noopener" href="/sign-in">use email</a>'
            )
        return page(f"""<h1>Sign in to connect</h1><p>Sign in using another tab, then return here to review access.</p>
            <p>{ways}</p>
            <a href="/authorize?{escape(request.url.query)}">Continue</a>""")
    workspace = db.get(Workspace, session.workspace_id)
    handle = secrets.token_urlsafe(32)
    db.execute(delete(OAuthGrant).where(OAuthGrant.expires_at <= func.now()))
    db.add(
        OAuthGrant(
            workspace_id=session.workspace_id,
            user_id=session.user_id,
            client_id=client.id,
            redirect_uri=redirect,
            resource=resource(),
            state=q.get("state"),
            challenge=challenge,
            session_digest=session.digest,
            consent_digest=digest(handle),
            expires_at=datetime.now(UTC) + timedelta(minutes=10),
        )
    )
    consent = page(f"""<h1>Connect {escape(client.name)}?</h1>
        <p>This app will be able to read and change data and start paid runs in
        <strong>{escape(workspace.name)}</strong> (workspace {workspace.id}).</p>
        <p>Only continue if you trust this destination.<br><bdi>{escape(redirect)}</bdi></p>
        <form method="post" action="/authorize">
        <input type="hidden" name="consent" value="{handle}">
        <button name="decision" value="allow">Allow access</button>
        <button name="decision" value="deny">Cancel</button></form>""")
    db.commit()
    return consent


def form_fields(request: Request, raw: Annotated[bytes, Depends(limited)]):
    if (
        request.headers.get("content-type", "").split(";")[0].lower()
        != "application/x-www-form-urlencoded"
    ):
        return {}
    try:
        items = parse_qsl(
            raw.decode(), keep_blank_values=True, max_num_fields=30, errors="strict"
        )
    except ValueError:
        return {}
    if any("\x00" in value for _, value in items):
        return {}
    fields = dict(items)
    return fields if len(fields) == len(items) else {}


Form = Annotated[dict, Depends(form_fields)]


@router.post("/authorize", dependencies=[Depends(same_origin)])
def approve(request: Request, db: Database, body: Form):
    session = browser_session(request, db)
    if not session or body.get("decision") not in ("allow", "deny"):
        return error()
    grant = db.scalar(
        select(OAuthGrant)
        .where(
            OAuthGrant.consent_digest == digest(body.get("consent", "")),
            OAuthGrant.session_digest == session.digest,
            OAuthGrant.resource == resource(),
            OAuthGrant.expires_at > func.now(),
        )
        .with_for_update()
    )
    if not grant:
        return error()
    params = {"iss": origin()}
    if grant.state is not None:
        params["state"] = grant.state
    url = grant.redirect_uri
    if body["decision"] == "deny":
        params["error"] = "access_denied"
        db.delete(grant)
    else:
        params["code"] = secrets.token_urlsafe(32)
        db.get(OAuthClient, grant.client_id).unused_until = None
        grant.consent_digest = None
        grant.code_digest = digest(params["code"])
        grant.expires_at = datetime.now(UTC) + timedelta(minutes=2)
    db.commit()
    return RedirectResponse(
        url + ("&" if "?" in url else "?") + urlencode(params), 303, headers=NO_STORE
    )


def authenticated_client(request, db, body):
    cid = body.get("client_id", "")
    secret = body.get("client_secret")
    method = "client_secret_post" if secret is not None else "none"
    if "authorization" in request.headers:
        scheme, _, encoded = request.headers["authorization"].partition(" ")
        if (
            scheme.lower() != "basic"
            or secret is not None
            or len(request.headers.getlist("authorization")) != 1
        ):
            return None
        try:
            basic_id, secret = (
                base64.b64decode(encoded, validate=True).decode().split(":", 1)
            )
        except ValueError:
            return None
        if cid and cid != basic_id:
            return None
        method, cid = "client_secret_basic", basic_id
    client = db.get(OAuthClient, cid)
    if not client or client.method != method:
        return None
    if secret is not None and not secrets.compare_digest(
        client.secret_digest, digest(secret)
    ):
        return None
    return client


def issue(db, grant, client):
    now = datetime.now(UTC)
    access = "ocm_" + secrets.token_urlsafe(32)
    grant.access_digest = digest(access)
    grant.access_expires_at = min(grant.expires_at, now + timedelta(minutes=15))
    result = {
        "access_token": access,
        "token_type": "Bearer",
        "scope": "read write",
        "expires_in": int((grant.access_expires_at - now).total_seconds()),
    }
    if client.refresh:
        refresh = secrets.token_urlsafe(40)
        db.add(
            OAuthRefresh(
                digest=digest(refresh),
                workspace_id=grant.workspace_id,
                grant_id=grant.id,
            )
        )
        result["refresh_token"] = refresh
    db.commit()
    return JSONResponse(result, headers=PUBLIC)


@router.post("/token")
def token(request: Request, body: Form, db: Database):
    client = authenticated_client(request, db, body)
    if not client:
        return error("invalid_client")
    if body.get("resource") != resource():
        return error("invalid_target")
    if set(body.get("scope", "read write").split()) != {"read", "write"}:
        return error("invalid_scope")
    query = (
        select(OAuthGrant)
        .where(
            OAuthGrant.resource == resource(),
            OAuthGrant.client_id == client.id,
            OAuthGrant.expires_at > func.now(),
        )
        .with_for_update()
    )
    if body.get("grant_type") == "authorization_code":
        grant = db.scalar(
            query.where(OAuthGrant.code_digest == digest(body.get("code", "")))
        )
        verifier = body.get("code_verifier", "")
        if (
            not grant
            or grant.redirect_uri != body.get("redirect_uri")
            or not re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", verifier)
            or not secrets.compare_digest(grant.challenge, pkce(verifier))
        ):
            return error("invalid_grant")
        if grant.access_digest:
            db.delete(grant)
            db.commit()
            return error("invalid_grant")
        grant.expires_at = datetime.now(UTC) + timedelta(days=30)
    elif body.get("grant_type") == "refresh_token" and client.refresh:
        value = digest(body.get("refresh_token", ""))
        grant = db.scalar(
            query.where(
                OAuthGrant.id
                == select(OAuthRefresh.grant_id)
                .filter_by(digest=value)
                .scalar_subquery()
            )
        )
        if not grant:
            return error("invalid_grant")
        refresh = db.get(OAuthRefresh, value, populate_existing=True)
        if refresh.used:
            db.delete(grant)
            db.commit()
            return error("invalid_grant")
        refresh.used = True
    else:
        return error("unsupported_grant_type")
    return issue(db, grant, client)


@router.post("/revoke")
def revoke(request: Request, body: Form, db: Database):
    client = authenticated_client(request, db, body)
    if not client:
        return error("invalid_client")
    if not body.get("token"):
        return error()
    value = digest(body["token"])
    db.execute(
        delete(OAuthGrant).where(
            OAuthGrant.client_id == client.id,
            or_(
                OAuthGrant.access_digest == value,
                OAuthGrant.id
                == select(OAuthRefresh.grant_id)
                .filter_by(digest=value)
                .scalar_subquery(),
            ),
        )
    )
    db.commit()
    return Response(status_code=200, headers=PUBLIC)
