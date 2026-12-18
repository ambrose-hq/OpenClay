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


@pytest.fixture
def browser(client, monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    monkeypatch.setenv("OPENCLAY_ORIGIN", ORIGIN)
    monkeypatch.setenv("OPENCLAY_GOOGLE_CLIENT_ID", "test-client")
    monkeypatch.setenv("OPENCLAY_GOOGLE_CLIENT_SECRET", "test-secret")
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
        lambda email, url, invite: sent.append((email, url, invite)),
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


def test_auth_off_has_no_public_signup(client):
    assert client.post(MAGIC, json={"email": "user@example.org"}).status_code == 404
    assert client.get(GOOGLE).status_code == 404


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


def test_smtp_errors_are_private(browser, monkeypatch):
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
    assert r.status_code == 503 and "secret-test-only" not in r.text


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
