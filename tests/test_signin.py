from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_workspaces import account

from api.main import app
from shared.models import User

ORIGIN = "https://app.example.org"
COOKIE = "__Host-openclay"
MAGIC = "/v1/auth/magic-link"
CONFIRM = "/v1/auth/confirm"
GOOGLE = "/v1/auth/google"
OPTIONS = "/v1/auth/options"


@pytest.fixture
def browser(client, monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    monkeypatch.setenv("OPENCLAY_ORIGIN", ORIGIN)
    monkeypatch.setenv("OPENCLAY_SIGNUP_EMAILS", "*")
    monkeypatch.setenv("OPENCLAY_GOOGLE_CLIENT_ID", "test-client")
    monkeypatch.setenv("OPENCLAY_GOOGLE_CLIENT_SECRET", "test-secret")
    for name in ("HOST", "FROM", "USER", "PASSWORD"):
        monkeypatch.setenv("OPENCLAY_SMTP_" + name, "test")
    with TestClient(
        app, base_url=ORIGIN, headers={"Origin": ORIGIN}, follow_redirects=False
    ) as b:
        yield b


def test_missing_mail_config_fails_closed(browser, monkeypatch):
    monkeypatch.delenv("OPENCLAY_SMTP_HOST", raising=False)
    assert browser.post(MAGIC, json={"email": "a@example.org"}).status_code == 503
    assert (
        browser.post(
            MAGIC, json={"email": "a@example.org\nbcc:b@example.org"}
        ).status_code
        == 422
    )


@pytest.fixture
def mails(monkeypatch):
    sent = []
    monkeypatch.setattr(
        "api.signin.send_link",
        lambda email, url, invite, company=None: sent.append((email, url, invite)),
    )
    return sent


def request_link(browser, mails, email, path=MAGIC, **kwargs):
    res = browser.post(path, json={"email": email}, **kwargs)
    assert res.status_code == 202, res.text
    address, url, invite = mails[-1]
    assert address == email.lower() and invite == (path != MAGIC)
    assert url.startswith(ORIGIN + "/auth/confirm#token=")
    token = url.split("#token=")[1]
    assert token not in res.text
    return {"token": token}


def test_one_use_link_cookie_and_logout(browser, db, mails):
    body = request_link(browser, mails, "Alice@example.org")
    assert not db.scalar(select(User.id))
    assert (
        browser.post(
            CONFIRM, json=body, headers={"Origin": "https://foreign.example"}
        ).status_code
        == 403
    )
    result = browser.post(CONFIRM, json=body)
    assert result.status_code == 200, result.text
    cookie = result.headers["set-cookie"].lower()
    assert all(s in cookie for s in ("secure", "httponly", "samesite=lax", "path=/"))
    assert result.json()["workspace_id"] != 1 and result.json()["role"] == "owner"
    assert browser.get("/v1/me").json() == result.json()
    assert browser.post(CONFIRM, json=body).status_code == 400
    assert (
        browser.get("/tables", headers={"Authorization": "Bearer bad"}).status_code
        == 401
    )
    assert (
        browser.post(
            "/v1/auth/logout", headers={"Origin": "https://foreign.example"}
        ).status_code
        == 403
    )
    session = browser.cookies[COOKIE]
    assert browser.post("/v1/auth/logout").status_code == 204
    assert (
        browser.get(
            "/v1/me", headers={"Authorization": "Bearer " + session}
        ).status_code
        == 401
    )


def test_expiry_and_throttle(browser, db, mails):
    from shared.models import SignInLink

    body = request_link(browser, mails, "other@example.org")
    browser.post(MAGIC, json={"email": "other@example.org"})
    assert len(mails) == 1
    link = db.scalar(select(SignInLink))
    assert body["token"] != link.digest
    link.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    db.flush()
    assert browser.post(CONFIRM, json=body).status_code == 400
    assert browser.get("/v1/me").status_code == 401


def test_invite_and_switch(browser, db, mails):
    wid, owner = account(db, "owner")
    personal, _ = account(db, "invitee")
    _, other = account(db, "other", "member")
    path = "/v1/invites"
    assert (
        browser.post(path, headers=other, json={"email": "a@example.org"}).status_code
        == 403
    )
    body = request_link(browser, mails, "invitee@example.org", path, headers=owner)
    result = browser.post(CONFIRM, json=body).json()
    assert result["workspace_id"] == wid and result["role"] == "member"
    assert {r["id"] for r in browser.get("/v1/workspaces").json()} == {wid, personal}
    old = browser.cookies[COOKIE]
    assert (
        browser.post("/v1/workspaces/switch", json={"workspace_id": 1}).status_code
        == 403
    )
    assert (
        browser.post("/v1/workspaces/switch", json={"workspace_id": personal}).json()[
            "role"
        ]
        == "owner"
    )
    assert (
        browser.get("/v1/me", headers={"Authorization": "Bearer " + old}).status_code
        == 401
    )
    assert browser.get("/v1/me").json()["workspace_id"] == personal


def test_google_state_and_verified_identity(browser, monkeypatch):
    res = browser.get(GOOGLE)
    assert res.status_code == 302
    params = parse_qs(urlsplit(res.headers["location"]).query)
    assert params["redirect_uri"] == [ORIGIN + "/api" + GOOGLE + "/callback"]
    assert params["code_challenge_method"] == ["S256"]
    state = params["state"][0]
    callback = GOOGLE + "/callback"
    assert (
        browser.get(callback, params={"code": "good", "state": "wrong"}).status_code
        == 400
    )
    monkeypatch.setattr(
        "api.signin.google_identity",
        lambda code, verifier, nonce: ("google-1", "user@gmail.com"),
    )
    response = browser.get(callback, params={"code": "good", "state": state})
    assert response.status_code == 303
    assert browser.get("/v1/me").json()["user"]["email"] == "user@gmail.com"
    assert (
        browser.get(callback, params={"code": "good", "state": state}).status_code
        == 400
    )


@pytest.mark.parametrize("missing", [None, "ID", "SECRET"])
def test_the_page_learns_whether_google_is_set_up(browser, monkeypatch, missing):
    if missing:
        monkeypatch.setenv("OPENCLAY_GOOGLE_CLIENT_" + missing, "")
    options = browser.get(OPTIONS)
    assert options.status_code == 200
    assert options.json() == {"google": not missing}
    started = browser.get(GOOGLE)
    if missing:
        assert started.status_code == 303
        assert started.headers["location"] == ORIGIN + "/sign-in#no-google"
        assert "set-cookie" not in started.headers
    else:
        assert started.headers["location"].startswith("https://accounts.google.com/")


def test_auth_off_has_no_public_signup(client):
    assert client.post(MAGIC, json={"email": "user@example.org"}).status_code == 404
    assert client.get(GOOGLE).status_code == 404
    assert client.get(OPTIONS).status_code == 404


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"nonce": "wrong"},
        {"aud": "other"},
        {"email_verified": False},
        {"email": "unmanaged@example.org"},
        {"exp": 1},
    ],
)
def test_google_id_token(browser, monkeypatch, bad):
    import time
    from types import SimpleNamespace

    import httpx
    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa

    from api import signin

    start = browser.get(GOOGLE)
    params = parse_qs(urlsplit(start.headers["location"]).query)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    claims = {
        "iss": "https://accounts.google.com",
        "sub": "123",
        "aud": "test-client",
        "exp": int(time.time()) + 3600,
        "iat": int(time.time()),
        "email": "alice@gmail.com",
        "nonce": params["nonce"][0],
        "email_verified": True,
    }
    signed = jwt.encode(claims | bad, key, algorithm="RS256")

    def exchange(url, *, data, timeout):
        assert url == "https://oauth2.googleapis.com/token"
        assert (
            data["code"] == "code"
            and signin.pkce(data["code_verifier"]) == params["code_challenge"][0]
        )
        return httpx.Response(
            200, request=httpx.Request("POST", url), json={"id_token": signed}
        )

    monkeypatch.setattr(signin.httpx, "post", exchange)
    monkeypatch.setattr(
        signin.GOOGLE_KEYS,
        "get_signing_key_from_jwt",
        lambda token: SimpleNamespace(key=key.public_key()),
    )
    r = browser.get(
        GOOGLE + "/callback", params={"code": "code", "state": params["state"][0]}
    )
    assert r.status_code == (400 if bad else 303)
    assert browser.get("/v1/me").status_code == (401 if bad else 200)


def test_smtp_errors_are_private(browser, db, monkeypatch, caplog):
    import smtplib

    for name, value in {
        "HOST": "mail.example.org",
        "FROM": "team@example.org",
        "USER": "test",
        "PASSWORD": "secret-test-only",
    }.items():
        monkeypatch.setenv("OPENCLAY_SMTP_" + name, value)

    def fail(*args, **kwargs):
        raise smtplib.SMTPException("secret-test-only")

    monkeypatch.setattr(smtplib, "SMTP_SSL", fail)
    r = browser.post(MAGIC, json={"email": "test@example.org"})
    assert r.status_code == 202
    assert "could not be sent" in caplog.text and "test@" not in caplog.text
    _, owner = account(db, "inviter")
    r = browser.post("/v1/invites", json={"email": "a@example.org"}, headers=owner)
    assert r.status_code == 503
    assert "secret-test-only" not in r.text + caplog.text


def test_revoked_inviter_cannot_grant_access(browser, db, mails):
    from shared.models import Membership

    wid, owner = account(db, "inviter")
    body = request_link(
        browser, mails, "person@example.org", "/v1/invites", headers=owner
    )
    db.scalar(select(Membership).filter_by(workspace_id=wid)).role = "member"
    db.flush()
    assert browser.post(CONFIRM, json=body).status_code == 403
    assert browser.get("/v1/me").status_code == 401


def test_cookie_writes_to_data_routes_need_the_app_origin(browser, db):
    _, headers = account(db, "carol")
    browser.cookies.set(COOKIE, headers["Authorization"].removeprefix("Bearer "))
    body = {"name": "t", "row_key_field": "domain", "fields": ["domain"]}
    # A cross-site page can make the browser send the cookie, but not our Origin.
    for origin in ("https://foreign.example", "null", None):
        sent = {"Origin": origin} if origin else {}
        request = browser.build_request("POST", "/tables", json=body, headers=sent)
        if origin is None:
            del request.headers["origin"]
        assert browser.send(request).status_code == 403
    assert browser.post("/tables", json=body).status_code == 201
    # Reads are allowed without Origin; they cannot be read cross-site anyway.
    assert browser.get("/tables", headers={"Origin": "https://foreign.example"}).is_success


def test_signup_is_invite_only(browser, db, mails, monkeypatch):
    monkeypatch.setenv("OPENCLAY_SIGNUP_EMAILS", "Founder@example.org, x@example.org")
    account(db, "member", "member")
    stranger = browser.post(MAGIC, json={"email": "stranger@example.org"})
    assert stranger.status_code == 202 and mails == []
    for email in ("founder@example.org", "member@example.org"):
        body = request_link(browser, mails, email)
        assert browser.post(CONFIRM, json=body).is_success
    # A link sent before the address left the list no longer creates a workspace.
    body = request_link(browser, mails, "x@example.org")
    monkeypatch.delenv("OPENCLAY_SIGNUP_EMAILS")
    assert browser.post(CONFIRM, json=body).status_code == 403
    assert not db.scalar(select(User).filter_by(email="x@example.org"))
    # An invited teammate needs no place on the list.
    _, owner = account(db, "lead")
    body = request_link(browser, mails, "new@example.org", "/v1/invites", headers=owner)
    assert browser.post(CONFIRM, json=body).json()["role"] == "member"


def test_sign_in_reply_never_shows_who_has_an_account(browser, db, monkeypatch):
    """The lookup and the email come after the reply, which is the same for everyone."""
    from fastapi import HTTPException

    monkeypatch.delenv("OPENCLAY_SIGNUP_EMAILS")
    account(db, "member", "member")
    sent = []

    def fail(email, *_):
        sent.append(email)
        raise HTTPException(503, "Email delivery unavailable")

    monkeypatch.setattr("api.signin.send_link", fail)
    replies = [
        browser.post(MAGIC, json={"email": f"{name}@example.org"})
        for name in ("stranger", "member")
    ]
    assert sent == ["member@example.org"]
    assert {(r.status_code, r.text) for r in replies} == {(202, '{"status":"accepted"}')}


def test_google_signup_is_invite_only(browser, db, monkeypatch):
    monkeypatch.delenv("OPENCLAY_SIGNUP_EMAILS")
    identity = lambda *_: ("subject", "stranger@example.org")  # noqa: E731
    monkeypatch.setattr("api.signin.google_identity", identity)
    start = browser.get(GOOGLE).headers["location"]
    state = parse_qs(urlsplit(start).query)["state"][0]
    result = browser.get(GOOGLE + "/callback", params={"state": state, "code": "c"})
    assert result.status_code == 303
    assert result.headers["location"] == ORIGIN + "/sign-in#invite-only"
    assert COOKIE + "=" not in result.headers.get("set-cookie", "")
    assert not db.scalar(select(User).filter_by(email="stranger@example.org"))


def test_owner_removes_members_and_invites(browser, db, mails):
    _, owner = account(db, "owner")
    _, outsider = account(db, "outsider")
    invites = "/v1/invites"
    body = request_link(browser, mails, "mate@example.org", invites, headers=owner)
    pending = browser.get(invites, headers=owner).json()
    assert [i["email"] for i in pending] == ["mate@example.org"]
    assert "digest" not in pending[0]
    assert browser.get(invites, headers=outsider).json() == []
    cancel = {"email": "Mate@example.org"}
    path = invites + "/cancel"
    assert browser.post(path, headers=outsider, json=cancel).status_code == 404
    assert browser.post(path, headers=owner, json=cancel).status_code == 204
    assert browser.get(invites, headers=owner).json() == []
    assert browser.post(CONFIRM, json=body).status_code == 400
    # Cancelling must not allow another email within the same minute.
    browser.post(invites, headers=owner, json=cancel)
    assert len(mails) == 1

    first = request_link(browser, mails, "pal@example.org", invites, headers=owner)
    joined = browser.post(CONFIRM, json=first).json()
    session = {"Authorization": "Bearer " + browser.cookies[COOKIE]}
    browser.cookies.clear()
    spare = request_link(browser, mails, "pal@example.org", invites, headers=owner)
    member = f"/v1/members/{joined['user']['id']}"
    roles = {m["email"]: m["role"] for m in browser.get("/v1/members", headers=owner).json()}
    assert roles == {"owner@example.org": "owner", "pal@example.org": "member"}
    assert browser.get("/v1/members", headers=session).status_code == 403
    assert browser.delete(member, headers=session).status_code == 403
    assert browser.delete(member, headers=outsider).status_code == 404
    assert browser.delete(member, headers=owner).status_code == 204
    assert browser.get("/v1/me", headers=session).status_code == 401
    assert browser.post(CONFIRM, json=spare).status_code == 400
    me = browser.get("/v1/me", headers=owner).json()["user"]["id"]
    assert browser.delete(f"/v1/members/{me}", headers=owner).status_code == 409


def test_asking_again_does_not_end_an_earlier_link(browser, db, mails):
    from shared.models import SignInLink

    def later():
        for link in db.scalars(select(SignInLink)):
            link.sent_at -= timedelta(minutes=2)
        db.flush()

    email = "alice@example.org"
    first = request_link(browser, mails, email)
    later()
    second = request_link(browser, mails, email)
    later()
    third = request_link(browser, mails, email)
    other = request_link(browser, mails, "bob@example.org")
    assert len({link["token"] for link in (first, second, third)}) == 3
    # Any of them works. Using one ends the others, and nobody else's.
    assert browser.post(CONFIRM, json=first).status_code == 200
    for used in (first, second, third):
        assert browser.post(CONFIRM, json=used).status_code == 400
    assert browser.post(CONFIRM, json=other).status_code == 200


def test_signing_in_keeps_an_invitation_to_another_workspace(browser, db, mails):
    _, owner = account(db, "owner")
    email = "mate@example.org"
    invited = request_link(browser, mails, email, "/v1/invites", headers=owner)
    own = request_link(browser, mails, email)
    assert browser.post(CONFIRM, json=own).json()["role"] == "owner"
    assert browser.post(CONFIRM, json=invited).json()["role"] == "member"


def test_only_emails_that_go_out_use_the_shared_places(browser, db, mails, monkeypatch):
    from api import limits, signin

    monkeypatch.setattr(signin, "SIGN_IN_EMAILS", (("sign-in emails",), 2, 600))
    monkeypatch.setitem(limits.LIMITS, MAGIC, (100, 1000, 600))
    monkeypatch.setenv("OPENCLAY_SIGNUP_EMAILS", "a@example.org b@example.org c@example.org")
    ask = lambda name: browser.post(MAGIC, json={"email": name + "@example.org"}).status_code  # noqa: E731
    assert {ask(f"stranger{n}") for n in range(20)} == {202} and mails == []
    # The reply never shows whether an email went out.
    assert [ask(name) for name in "abc"] == [202] * 3
    assert [email for email, _, _ in mails] == ["a@example.org", "b@example.org"]
