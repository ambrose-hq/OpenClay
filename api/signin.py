"""Browser sessions, single-use mailbox links and Google authorization codes."""

import base64
import hashlib
import logging
import os
import secrets
import smtplib
import ssl
import time
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from typing import Annotated
from urllib.parse import urlencode

import httpx
import jwt
from email_validator import EmailNotValidError, validate_email
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Request,
    Response,
)
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, SecretStr, field_validator
from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from api.auth import (
    SESSION_COOKIE,
    Auth,
    Database,
    Owner,
    emails,
    origin,
    same_origin,
    user_info,
)
from api.contracts import WorkspaceInfo
from api.limits import SIGN_IN_EMAILS, take
from api.paging import Paging
from shared.auth import digest, issue_token
from shared.models import (
    AccessKey,
    CompanyLogin,
    CustomerInvite,
    Membership,
    SignInLink,
    User,
    Workspace,
)


def hosted():
    if os.getenv("OPENCLAY_AUTH", "off") == "off":
        raise HTTPException(404, "Browser sign-in disabled")


router = APIRouter(prefix="/v1", dependencies=[Depends(hosted)])
GOOGLE_COOKIE = "__Host-openclay-google"
GOOGLE_KEYS = jwt.PyJWKClient("https://www.googleapis.com/oauth2/v3/certs", timeout=5)
COOKIE_OPTIONS = {"secure": True, "httponly": True, "samesite": "lax", "path": "/"}


def session_user(auth: Auth):
    if not auth or auth[1] != "session":
        raise HTTPException(403, "User session required")
    return auth[0]


SessionUser = Annotated[dict, Depends(session_user)]


def address(value):
    try:
        return validate_email(
            value.strip(), check_deliverability=False, allow_smtputf8=False
        ).ascii_email.lower()
    except EmailNotValidError:
        raise ValueError("Invalid email address") from None


class Mailbox(BaseModel):
    email: str = Field(max_length=254)
    normalize = field_validator("email")(address)


class Confirmation(BaseModel):
    token: SecretStr = Field(min_length=32, max_length=128)


class Switch(BaseModel):
    workspace_id: int


class NotInvited(HTTPException):
    def __init__(self):
        super().__init__(
            403, "Open Prospect is invite-only. Ask your contact for an invitation"
        )


class CompanyOnly(HTTPException):
    def __init__(self):
        super().__init__(
            403,
            "This workspace needs your company login. Sign in again and choose it",
        )


def company_only(db, wid):
    """Whether members must use the company login. Owners can always use email."""
    return bool(db.scalar(select(CompanyLogin.required).filter_by(workspace_id=wid)))


def may_join(db, email):
    """Members can always sign in. New people must be invited or on the server's list."""
    allowed = emails("OPENCLAY_SIGNUP_EMAILS")
    return bool(
        "*" in allowed
        or email in allowed
        or db.get(CustomerInvite, email)
        or db.scalar(
            select(Membership.user_id).join(User).where(User.email == email).limit(1)
        )
    )


def send_link(email, url, invite, company=None):
    try:
        message = EmailMessage()
        message["From"] = os.environ["OPENCLAY_SMTP_FROM"]
        message["To"] = email
        message["Subject"] = (
            "Join an Open Prospect workspace" if invite else "Sign in to Open Prospect"
        )
        lifetime = "48 hours" if invite else "15 minutes"
        message.set_content(
            f"Open this link to continue to Open Prospect. It expires in {lifetime}.\n\n{url}\n\nIf you did not expect this email, ignore it."
        )
        if company:
            message.replace_header("Subject", "Your invitation to Open Prospect")
            message.set_content(
                f"You are invited to Open Prospect, an AI research spreadsheet that remembers its work.\n\nOpen this link to start the workspace for {company}. It works once and expires in 48 hours.\n\n{url}\n\nAfter that, sign in with this email address at {origin()}/sign-in\n\nIf you did not expect this email, ignore it."
            )
        with smtplib.SMTP_SSL(
            os.environ["OPENCLAY_SMTP_HOST"],
            int(os.getenv("OPENCLAY_SMTP_PORT", "465")),
            timeout=10,
            context=ssl.create_default_context(),
        ) as smtp:
            smtp.login(
                os.environ["OPENCLAY_SMTP_USER"], os.environ["OPENCLAY_SMTP_PASSWORD"]
            )
            smtp.send_message(message)
    except (OSError, KeyError, ValueError, smtplib.SMTPException):
        raise HTTPException(503, "Email delivery unavailable") from None


def one_at_a_time(db, email):
    """Serialize work on one address, including requests to different API workers."""
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:email, 0))"),
        {"email": email},
    )


def deliver(db, email, caller=None, company=None):
    wid = caller["workspace_id"] if caller else None
    inviter = caller["user"]["id"] if caller else None
    now = datetime.now(UTC)
    one_at_a_time(db, email)
    previous = select(SignInLink).filter_by(email=email, workspace_id=wid)
    recent = previous.where(SignInLink.sent_at > now - timedelta(minutes=1))
    # A customer's invitation has its own limit, so it is never dropped here.
    if not company and db.scalar(recent):
        return {"status": "accepted"}
    db.execute(delete(SignInLink).where(SignInLink.expires_at <= now))
    token = secrets.token_urlsafe(32)
    lifetime = timedelta(hours=48) if caller or company else timedelta(minutes=15)
    # Anyone can ask for a sign-in link, so it must not end a link sent before it.
    if caller or company:
        db.execute(delete(SignInLink).filter_by(email=email, workspace_id=wid))
    elif take(time.monotonic(), SIGN_IN_EMAILS):
        raise HTTPException(429, "Too many sign-in emails. Try again later")
    db.add(
        SignInLink(
            digest=digest(token),
            email=email,
            workspace_id=wid,
            inviter_id=inviter,
            sent_at=now,
            expires_at=now + lifetime,
        )
    )
    db.flush()
    send_link(email, origin() + "/auth/confirm#token=" + token, bool(caller), company)
    db.commit()
    return {"status": "accepted"}


@router.post("/auth/magic-link", status_code=202, dependencies=[Depends(same_origin)])
def magic_link(body: Mailbox, db: Database, tasks: BackgroundTasks):
    mail = ("HOST", "FROM", "USER", "PASSWORD")
    if not all(os.getenv("OPENCLAY_SMTP_" + name) for name in mail):
        raise HTTPException(503, "Email delivery unavailable")
    # Look the address up after replying. The reply and its timing are then the
    # same for everyone, so they do not reveal who has an account.
    tasks.add_task(send_if_member, db, body.email)
    return {"status": "accepted"}


def send_if_member(db, email):
    try:
        if may_join(db, email):
            deliver(db, email)
    except HTTPException:
        logging.getLogger(__name__).error("A sign-in email could not be sent")


@router.post("/invites", status_code=202)
def invite(body: Mailbox, db: Database, caller: Owner):
    if company_only(db, caller["workspace_id"]):
        raise HTTPException(
            409, "People join this workspace by signing in with the company login"
        )
    return deliver(db, body.email, caller)


def start_session(db, response, user, membership, company=False):
    token = issue_token(
        db, membership.workspace_id, user.id, kind="session", company=company
    )
    info = user_info(user.id, user.email, membership.workspace_id, membership.role)
    db.commit()
    response.set_cookie(SESSION_COOKIE, token, max_age=12 * 3600, **COOKIE_OPTIONS)
    response.headers["Cache-Control"] = "no-store"
    return info


def email_allowed(db, membership):
    return membership.role == "owner" or not company_only(db, membership.workspace_id)


def login(db, response, email, *, wid=None, subject=None):
    # A customer's invitation gives them a workspace of their own, once.
    invited = wid is None and db.scalar(
        select(CustomerInvite)
        .filter_by(email=email, joined_at=None)
        .with_for_update()
    )
    if wid is None and not may_join(db, email):
        raise NotInvited
    db.execute(insert(User).values(email=email).on_conflict_do_nothing())
    user = db.scalar(select(User).filter_by(email=email).with_for_update())
    if subject:
        if user.google_subject not in (None, subject):
            raise HTTPException(403, "Use email sign-in")
        user.google_subject = subject
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            raise HTTPException(403, "Use email sign-in") from None
    memberships = select(Membership).filter_by(user_id=user.id)
    if wid is not None:
        membership = db.scalar(memberships.filter_by(workspace_id=wid))
    elif invited:
        membership = None
        invited.joined_at = datetime.now(UTC)
    else:
        joined = db.scalars(memberships.order_by(Membership.workspace_id)).all()
        membership = next((m for m in joined if email_allowed(db, m)), None)
        if joined and not membership:
            raise CompanyOnly
    if wid is not None and (not membership or membership.role != "owner"):
        if company_only(db, wid):
            raise CompanyOnly
    if not membership:
        if wid is None:
            workspace = Workspace(name=invited.company if invited else "My workspace")
            db.add(workspace)
            db.flush()
        membership = Membership(
            user_id=user.id,
            workspace_id=wid if wid is not None else workspace.id,
            role="member" if wid is not None else "owner",
        )
        db.add(membership)
        db.flush()
    return start_session(db, response, user, membership)


@router.post("/auth/confirm", dependencies=[Depends(same_origin)])
def confirm(body: Confirmation, db: Database, response: Response):
    token = digest(body.token.get_secret_value())
    if email := db.scalar(select(SignInLink.email).filter_by(digest=token)):
        one_at_a_time(db, email)
    link = db.scalar(
        delete(SignInLink)
        .where(SignInLink.digest == token, SignInLink.expires_at > func.now())
        .returning(SignInLink)
    )
    if not link:
        raise HTTPException(400, "Link expired or already used")
    if link.workspace_id is None:
        # The person is in, so the other links to their own account end too.
        db.execute(delete(SignInLink).filter_by(email=link.email, workspace_id=None))
    else:
        inviter = db.get(
            Membership, (link.workspace_id, link.inviter_id), with_for_update=True
        )
        if not inviter or inviter.role != "owner":
            raise HTTPException(403, "Invitation no longer valid")
    return login(db, response, link.email, wid=link.workspace_id)


def revoke_session(db, request):
    db.execute(
        delete(AccessKey).filter_by(digest=request.state.token_digest, kind="session")
    )


@router.post("/auth/logout", status_code=204)
def logout(db: Database, request: Request, response: Response, caller: SessionUser):
    revoke_session(db, request)
    db.commit()
    response.delete_cookie(SESSION_COOKIE, **COOKIE_OPTIONS)


@router.get("/workspaces", response_model=list[WorkspaceInfo])
def workspaces(db: Database, request: Request, caller: SessionUser, page: Paging):
    mine = Membership.user_id == caller["user"]["id"]
    if request.state.company:
        mine &= Membership.workspace_id == caller["workspace_id"]
    return page.trim(
        [
            dict(r)
            for r in db.execute(
                page.query(
                    select(Workspace.id, Workspace.name, Membership.role)
                    .join(Membership)
                    .where(mine)
                    .order_by(Workspace.id)
                )
            ).mappings()
        ]
    )


@router.post("/workspaces/switch")
def switch(
    body: Switch,
    db: Database,
    request: Request,
    response: Response,
    caller: SessionUser,
):
    uid = caller["user"]["id"]
    membership = db.get(Membership, (body.workspace_id, uid))
    if not membership:
        raise HTTPException(403, "Membership required")
    if request.state.company:
        raise HTTPException(403, "Sign in with email to open another workspace")
    if not email_allowed(db, membership):
        raise CompanyOnly
    revoke_session(db, request)
    return start_session(db, response, db.get(User, uid), membership)


def google_ready():
    return all(
        os.getenv("OPENCLAY_GOOGLE_CLIENT_" + part) for part in ("ID", "SECRET")
    )


def google_config():
    if not google_ready():
        raise HTTPException(503, "Google sign-in unavailable")
    return (
        os.environ["OPENCLAY_GOOGLE_CLIENT_ID"],
        os.environ["OPENCLAY_GOOGLE_CLIENT_SECRET"],
        origin() + "/api/v1/auth/google/callback",
    )


def pkce(verifier):
    return (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .decode()
        .rstrip("=")
    )


class SignInOptions(BaseModel):
    google: bool


@router.get("/auth/options", response_model=SignInOptions)
def sign_in_options():
    return {"google": google_ready()}


@router.get("/auth/google")
def google():
    if not google_ready():
        return RedirectResponse(origin() + "/sign-in#no-google", 303)
    client, _, callback = google_config()
    verifier = secrets.token_urlsafe(48)
    params = urlencode(
        {
            "client_id": client,
            "redirect_uri": callback,
            "response_type": "code",
            "scope": "openid email",
            "state": digest("state:" + verifier),
            "nonce": digest("nonce:" + verifier),
            "code_challenge": pkce(verifier),
            "code_challenge_method": "S256",
        }
    )
    response = RedirectResponse(
        "https://accounts.google.com/o/oauth2/v2/auth?" + params, 302
    )
    response.set_cookie(GOOGLE_COOKIE, verifier, max_age=600, **COOKIE_OPTIONS)
    response.headers["Cache-Control"] = "no-store"
    return response


def google_identity(code, verifier, nonce):
    client, secret, callback = google_config()
    try:
        result = httpx.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": client,
                "client_secret": secret,
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": callback,
                "grant_type": "authorization_code",
            },
            timeout=10,
        )
        result.raise_for_status()
        raw = result.json()["id_token"]
        key = GOOGLE_KEYS.get_signing_key_from_jwt(raw)
        claims = jwt.decode(
            raw,
            key.key,
            algorithms=["RS256"],
            audience=client,
            issuer=["accounts.google.com", "https://accounts.google.com"],
            options={
                "require": ["exp", "iat", "sub", "nonce", "email", "email_verified"]
            },
        )
        email = address(claims["email"])
        if (
            claims["nonce"] != nonce
            or not claims["sub"]
            or claims["email_verified"] is not True
            or claims.get("azp", client) != client
            or not (email.endswith("@gmail.com") or claims.get("hd"))
        ):
            raise ValueError
        return claims["sub"], email
    except (
        httpx.HTTPError,
        jwt.PyJWTError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
    ):
        raise HTTPException(400, "Google sign-in failed. Try email sign-in.") from None


@router.get("/auth/google/callback")
def callback(request: Request, db: Database, state: str = "", code: str = ""):
    verifier = request.cookies.get(GOOGLE_COOKIE)
    if (
        not verifier
        or not code
        or not secrets.compare_digest(
            state.encode(), digest("state:" + verifier).encode()
        )
    ):
        raise HTTPException(400, "Invalid Google sign-in request")
    subject, email = google_identity(code, verifier, digest("nonce:" + verifier))
    response = RedirectResponse(
        origin() + "/", 303, headers={"Referrer-Policy": "no-referrer"}
    )
    response.delete_cookie(GOOGLE_COOKIE, **COOKIE_OPTIONS)
    try:
        login(db, response, email, subject=subject)
    except CompanyOnly:
        return RedirectResponse(origin() + "/sign-in#company-only", 303)
    except NotInvited:
        return RedirectResponse(origin() + "/sign-in#invite-only", 303)
    return response
