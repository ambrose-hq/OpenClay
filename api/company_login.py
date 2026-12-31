"""Let a company sign in with its own provider, using OpenID Connect."""

import base64
import json
import secrets
from datetime import UTC, datetime
from urllib.parse import quote, urlencode

import dns.exception
import dns.resolver
import jwt
import urllib3
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import undefer

from api.auth import SESSION_COOKIE, Database, Owner, origin, owner
from api.keys import KeyRoute
from api.limits import (
    EACH_COMPANY,
    EACH_VISITOR,
    EVERY_COMPANY,
    client_ip,
    one_of_few,
    place,
    returning,
    visitors,
)
from api.signin import COOKIE_OPTIONS, address, hosted, pkce, start_session
from shared.auth import digest
from shared.credentials import CredentialError
from shared.domains import normalize_domain
from shared.hooks import destination
from shared.hooks import request as fetch
from shared.integrations import decrypt, encrypt
from shared.models import (
    AccessKey,
    CompanyIdentity,
    CompanyLogin,
    Membership,
    OAuthGrant,
    User,
)

router = APIRouter(prefix="/v1", dependencies=[Depends(hosted)], route_class=KeyRoute)
COOKIE = "__Host-openclay-company"
GOOGLE = "https://accounts.google.com"
ENDPOINTS = ("authorization_endpoint", "token_endpoint", "jwks_uri")
UNREACHABLE = (OSError, ValueError, TypeError, urllib3.exceptions.HTTPError)


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    domain: str = Field(max_length=253)
    issuer: str = Field(max_length=500)
    client_id: str = Field(pattern=r"^[!-~]{1,500}$")
    client_secret: SecretStr | None = Field(None, min_length=6, max_length=2000)
    normalize = field_validator("domain")(normalize_domain)


class Requirement(BaseModel):
    required: bool


class CompanyLoginInfo(BaseModel):
    domain: str
    issuer: str
    client_id: str
    callback_url: str
    record_name: str
    record_value: str
    verified: bool
    worked_at: datetime | None
    required: bool


class Refused(Exception):
    """Why a sign-in failed, as a code that the sign-in page puts into words."""


def callback_url(wid):
    # One address per workspace, so one provider's reply is never used for another.
    return f"{origin()}/api/v1/auth/company/{wid}/callback"


def record_name(domain):
    return "_open-prospect." + domain


def shown(row):
    return {
        "domain": row.domain,
        "issuer": row.issuer,
        "client_id": row.client_id,
        "callback_url": callback_url(row.workspace_id),
        "record_name": record_name(row.domain),
        "record_value": row.proof,
        "verified": row.verified_at is not None,
        "worked_at": row.worked_at,
        "required": row.required,
    }


def ask(method, url, body=None, headers=None):
    """Read JSON from the provider, only at a public HTTPS address."""
    status, _, raw = fetch(
        method,
        url,
        body,
        {
            "Accept": "application/json",
            "Accept-Encoding": "identity",
            **(headers or {}),
        },
        limit=500_000,
        timeout=8,
    )
    result = json.loads(raw)
    if status != 200 or not isinstance(result, dict):
        raise ValueError
    return result


def discover(issuer):
    """The provider's own name and the addresses it publishes."""
    issuer = issuer.strip().removesuffix("/.well-known/openid-configuration")
    try:
        found = ask("GET", issuer.rstrip("/") + "/.well-known/openid-configuration")
        name = found["issuer"]
        # Shared addresses, such as Microsoft's "common", answer with another name.
        if name.rstrip("/") != issuer.rstrip("/"):
            raise ValueError
        endpoints = {key: found[key] for key in ENDPOINTS}
        for url in endpoints.values():
            destination(url)
        methods = found.get("token_endpoint_auth_methods_supported")
        endpoints["basic"] = methods is None or "client_secret_basic" in methods
        return name, endpoints
    except (*UNREACHABLE, KeyError, AttributeError):
        raise HTTPException(
            422,
            "No sign-in provider was found at this address. Copy the issuer address "
            "for your own company from the provider's settings",
        ) from None


def current(db, wid, lock=False):
    row = db.get(CompanyLogin, wid, with_for_update=lock, populate_existing=True)
    if not row:
        raise HTTPException(404, "Company login is not set up")
    return row


@router.get("/company-login", response_model=CompanyLoginInfo)
def read_company_login(db: Database, caller: Owner):
    return shown(current(db, caller["workspace_id"]))


@router.put(
    "/company-login",
    response_model=CompanyLoginInfo,
    dependencies=[Depends(owner), Depends(one_of_few)],
)
def save_company_login(body: Settings, db: Database, caller: Owner):
    db.rollback()  # Hold no connection while the provider answers.
    issuer, endpoints = discover(body.issuer)
    wid = caller["workspace_id"]
    row = db.get(CompanyLogin, wid, with_for_update=True)
    same = row and (row.issuer, row.client_id) == (issuer, body.client_id)
    if not body.client_secret and not same:
        raise HTTPException(422, "Enter the client secret")
    if not row:
        proof = "open-prospect-verification=" + secrets.token_urlsafe(24)
        row = CompanyLogin(workspace_id=wid, proof=proof, required=False)
        db.add(row)
    if not same or row.domain != body.domain:
        # Nobody has signed in with these settings yet, so nobody may depend on them.
        row.required = False
        row.worked_at = None
    if row.domain != body.domain:
        row.verified_at = None
    row.domain = body.domain
    row.issuer = issuer
    row.client_id = body.client_id
    row.endpoints = endpoints
    if body.client_secret:
        secret = body.client_secret.get_secret_value()
        row.ciphertext = encrypt(wid, row.provider, secret)
    settle(db)
    return shown(row)


def settle(db):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "This changed just now. Try again") from None


def proven(domain, proof):
    """Whether the domain's DNS holds this record."""
    try:
        found = dns.resolver.resolve(record_name(domain), "TXT", lifetime=5)
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        return False
    except dns.exception.DNSException:
        raise HTTPException(503, "The DNS lookup failed. Try again") from None
    return any(b"".join(record.strings) == proof.encode() for record in found)


@router.post(
    "/company-login/verify",
    response_model=CompanyLoginInfo,
    dependencies=[Depends(owner), Depends(one_of_few)],
)
def verify_company_domain(db: Database, caller: Owner):
    wid = caller["workspace_id"]
    domain, proof = (row := current(db, wid)).domain, row.proof
    db.rollback()  # Hold no connection while the DNS answers.
    if not proven(domain, proof):
        raise HTTPException(
            409, "The record is not there yet. New DNS records can take an hour or more"
        )
    # Another workspace keeps the domain only while its own record is still there.
    held = select(CompanyLogin).where(
        CompanyLogin.domain == domain,
        CompanyLogin.verified_at.is_not(None),
        CompanyLogin.workspace_id != wid,
    )
    if holder := db.scalar(held):
        proof = holder.proof
        db.rollback()
        if proven(domain, proof):
            raise HTTPException(409, "Another workspace already uses this domain")
        holder = db.scalar(held.with_for_update())
        if holder and holder.proof != proof:
            raise HTTPException(409, "This changed just now. Try again")
        if holder:
            holder.required = False
            holder.verified_at = None
            db.flush()
    row = current(db, wid, lock=True)
    if row.domain != domain:
        raise HTTPException(409, "This changed just now. Try again")
    row.verified_at = datetime.now(UTC)
    settle(db)
    return shown(row)


@router.patch("/company-login", response_model=CompanyLoginInfo)
def require_company_login(body: Requirement, db: Database, caller: Owner):
    wid = caller["workspace_id"]
    row = current(db, wid, lock=True)
    if body.required and not (row.verified_at and row.worked_at):
        raise HTTPException(
            409, "Sign in with the company login once before you require it"
        )
    if body.required and not row.required:
        # What members started by email ends now. Owners keep theirs.
        members = select(Membership.user_id).where(
            Membership.workspace_id == wid, Membership.role != "owner"
        )
        for model, started in ((AccessKey, ~AccessKey.company), (OAuthGrant, True)):
            db.execute(
                delete(model)
                .where(model.workspace_id == wid, model.user_id.in_(members), started)
                .execution_options(synchronize_session=False)
            )
    row.required = body.required
    db.commit()
    return shown(row)


@router.delete("/company-login", status_code=204)
def remove_company_login(db: Database, caller: Owner):
    wid = caller["workspace_id"]
    row = current(db, wid, lock=True)
    db.execute(
        delete(AccessKey).where(AccessKey.workspace_id == wid, AccessKey.company)
    )
    db.execute(delete(CompanyIdentity).filter_by(workspace_id=wid))
    db.delete(row)
    db.commit()


def sign_in_page(problem):
    response = RedirectResponse(f"{origin()}/sign-in#{problem}", 303)
    response.delete_cookie(COOKIE, **COOKIE_OPTIONS)
    return response


@router.get("/auth/company")
def company(request: Request, db: Database, domain: str = ""):
    # Only our own page may start this, so no other site can sign someone in.
    if request.headers.get("sec-fetch-site", "same-origin") != "same-origin":
        return sign_in_page("company-start")
    row = db.scalar(
        select(CompanyLogin).where(
            CompanyLogin.domain == domain.strip().lower(),
            CompanyLogin.verified_at.is_not(None),
        )
    )
    if not row:
        return sign_in_page("no-company")
    verifier = secrets.token_urlsafe(48)
    url = row.endpoints["authorization_endpoint"]
    params = {
        "client_id": row.client_id,
        "redirect_uri": callback_url(row.workspace_id),
        "response_type": "code",
        "scope": "openid email",
        "state": digest("state:" + verifier),
        "nonce": digest("nonce:" + verifier),
        "code_challenge": pkce(verifier),
        "code_challenge_method": "S256",
    }
    if row.issuer == GOOGLE:
        params["hd"] = row.domain
    response = RedirectResponse(
        url + ("&" if "?" in url else "?") + urlencode(params), 302
    )
    response.set_cookie(
        COOKIE, f"{row.workspace_id}.{verifier}", max_age=600, **COOKIE_OPTIONS
    )
    response.headers["Cache-Control"] = "no-store"
    return response


def exchange(row, code, verifier):
    """Swap the code for the provider's signed statement of who this is."""
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "code_verifier": verifier,
        "redirect_uri": callback_url(row.workspace_id),
    }
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    try:
        secret = decrypt(row)
        if row.endpoints["basic"]:
            pair = f"{quote(row.client_id, safe='')}:{quote(secret, safe='')}"
            encoded = base64.b64encode(pair.encode()).decode()
            headers["Authorization"] = "Basic " + encoded
        else:
            form |= {"client_id": row.client_id, "client_secret": secret}
        url = row.endpoints["token_endpoint"]
        return ask("POST", url, urlencode(form), headers)["id_token"]
    except (*UNREACHABLE, KeyError, CredentialError):
        raise Refused("company-refused") from None


def who(row, token, nonce):
    """Check the statement. Return the provider's own ID, the email and if it was checked."""
    try:
        keys = jwt.PyJWKSet.from_dict(ask("GET", row.endpoints["jwks_uri"])).keys
        kid = jwt.get_unverified_header(token).get("kid")
        usable = [k for k in keys if k.public_key_use in (None, "sig")]
        if kid is not None:
            usable = [k for k in usable if k.key_id == kid]
        (key,) = usable
        claims = jwt.decode(
            token,
            key.key,
            algorithms=["RS256", "ES256"],
            audience=row.client_id,
            # Google also signs with its name written without https.
            issuer=[row.issuer, "accounts.google.com"]
            if row.issuer == GOOGLE
            else row.issuer,
            options={"require": ["exp", "iat", "sub", "nonce", "aud", "iss"]},
            leeway=30,
        )
        if (
            not secrets.compare_digest(str(claims["nonce"]).encode(), nonce.encode())
            or not claims["sub"]
            or claims.get("azp", row.client_id) != row.client_id
        ):
            raise ValueError
    except (*UNREACHABLE, jwt.PyJWTError, KeyError, AttributeError):
        raise Refused("company-refused") from None
    try:
        email = address(claims["email"])
    except (ValueError, KeyError, AttributeError):
        raise Refused("company-email") from None
    # Some providers, such as Entra ID, never say whether they checked the email.
    checked = claims.get("email_verified")
    if (
        email.rpartition("@")[2] != row.domain
        or checked not in (None, True)
        # Anyone can have a Google account, so Google must name the company itself.
        or (row.issuer == GOOGLE and claims.get("hd") != row.domain)
    ):
        raise Refused("company-email")
    return claims["sub"], email, checked is True


def signed_in(db, request, user, wid):
    """Whether this browser is already signed in here as this person."""
    return db.scalar(
        select(AccessKey.id).where(
            AccessKey.digest == digest(request.cookies.get(SESSION_COOKIE, "")),
            AccessKey.kind == "session",
            AccessKey.expires_at > func.now(),
            AccessKey.user_id == user.id,
            AccessKey.workspace_id == wid,
        )
    )


def join(db, request, row, subject, email, checked):
    """Find the person by the provider's ID. Only their first sign-in goes by email."""
    wid, issuer = row.workspace_id, row.issuer
    known = db.get(CompanyIdentity, (wid, issuer, subject))
    if known:
        return db.get(User, known.user_id), db.get(Membership, (wid, known.user_id))
    db.execute(insert(User).values(email=email).on_conflict_do_nothing())
    user = db.scalar(select(User).filter_by(email=email).with_for_update())
    taken = select(CompanyIdentity).filter_by(
        workspace_id=wid, issuer=issuer, user_id=user.id
    )
    if db.scalar(taken):
        raise Refused("company-changed")
    membership = db.get(Membership, (wid, user.id))
    # An unchecked email must not be enough to become an owner.
    if membership and membership.role == "owner" and not checked:
        if not signed_in(db, request, user, wid):
            raise Refused("company-owner")
    if not membership:
        membership = Membership(workspace_id=wid, user_id=user.id, role="member")
        db.add(membership)
        db.flush()
    db.add(
        CompanyIdentity(
            workspace_id=wid, issuer=issuer, subject=subject, user_id=user.id
        )
    )
    db.flush()
    return user, membership


@router.get("/auth/company/{workspace_id}/callback")
def company_callback(
    workspace_id: int, request: Request, db: Database, state: str = "", code: str = ""
):
    started, _, verifier = request.cookies.get(COOKIE, "").partition(".")
    expected = digest("state:" + verifier).encode()
    if (
        not verifier
        or started != str(workspace_id)
        or not secrets.compare_digest(state.encode(), expected)
    ):
        return sign_in_page("company-expired")
    row = db.get(
        CompanyLogin,
        workspace_id,
        options=[undefer(CompanyLogin.ciphertext)],
        populate_existing=True,
    )
    if not code or not row or not row.verified_at:
        return sign_in_page("company-refused")
    # Hold no connection while the provider answers, and let only a few wait.
    db.expunge(row)
    db.rollback()
    try:
        with (
            place(client_ip(request), visitors, EACH_VISITOR, EVERY_COMPANY),
            place(workspace_id, returning, EACH_COMPANY, EVERY_COMPANY),
        ):
            token = exchange(row, code, verifier)
            person = who(row, token, digest("nonce:" + verifier))
        # The settings may have changed while the provider answered.
        used = (row.domain, row.issuer, row.client_id)
        row = db.get(
            CompanyLogin, workspace_id, with_for_update=True, populate_existing=True
        )
        if not row or not row.verified_at:
            raise Refused("company-refused")
        if used != (row.domain, row.issuer, row.client_id):
            raise Refused("company-refused")
        user, membership = join(db, request, row, *person)
    except Refused as problem:
        db.rollback()
        return sign_in_page(str(problem))
    except HTTPException:
        return sign_in_page("company-busy")
    row.worked_at = datetime.now(UTC)
    response = RedirectResponse(
        origin() + "/", 303, headers={"Referrer-Policy": "no-referrer"}
    )
    response.delete_cookie(COOKIE, **COOKIE_OPTIONS)
    start_session(db, response, user, membership, company=True)
    return response
