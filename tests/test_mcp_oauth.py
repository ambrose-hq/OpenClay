import base64
import hashlib
import re
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from test_workspaces import account

from api.main import app

ORIGIN = "https://app.example.org"
RESOURCE = "https://agents.example.org/mcp"
REDIRECT = "https://agent.example.org/callback?from=app"
VERIFIER = "v" * 64
CHALLENGE = (
    base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest())
    .decode()
    .rstrip("=")
)


@pytest.fixture
def browser(client, db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    monkeypatch.setenv("OPENCLAY_ORIGIN", ORIGIN)
    monkeypatch.setenv("OPENCLAY_MCP_URL", RESOURCE)
    _, owner = account(db, "sample")
    with TestClient(
        app, base_url=ORIGIN, headers={"origin": ORIGIN}, follow_redirects=False
    ) as b:
        b.cookies.set("__Host-openclay", owner["Authorization"].split()[1])
        yield b


def register(b, method="none"):
    result = b.post(
        "/register",
        json={
            "client_name": "Agent & Co",
            "redirect_uris": [REDIRECT],
            "token_endpoint_auth_method": method,
            "grant_types": ["authorization_code", "refresh_token"],
        },
    )
    assert result.status_code == 201, result.text
    return result.json()


def authorization(client):
    return {
        "client_id": client["client_id"],
        "redirect_uri": REDIRECT,
        "response_type": "code",
        "state": "opaque",
        "code_challenge_method": "S256",
        "code_challenge": CHALLENGE,
        "resource": RESOURCE,
    }


def consent(b, params):
    response = b.get("/authorize", params=params)
    assert response.status_code == 200, response.text
    assert "sample" in response.text and "Agent &amp; Co" in response.text
    return re.search('name="consent" value="([^"]+)"', response.text)[1]


def grant(b, client):
    challenge = consent(b, authorization(client))
    data = {"consent": challenge, "decision": "allow"}
    approval = b.post("/authorize", data=data)
    assert approval.status_code == 303, approval.text
    assert b.post("/authorize", data=data).status_code == 400
    location = approval.headers["location"]
    assert location.startswith(REDIRECT + "&")
    params = parse_qs(urlsplit(location).query)
    assert params["state"] == ["opaque"]
    return {
        "grant_type": "authorization_code",
        "code": params["code"][0],
        "client_id": client["client_id"],
        "resource": RESOURCE,
        "redirect_uri": REDIRECT,
        "code_verifier": VERIFIER,
    }


def test_discovery_and_registration(browser):
    info = browser.get("/.well-known/oauth-authorization-server").json()
    assert info["code_challenge_methods_supported"] == ["S256"]
    assert info["authorization_endpoint"] == ORIGIN + "/authorize"
    assert info["registration_endpoint"] == ORIGIN + "/register"
    assert info["revocation_endpoint"] == ORIGIN + "/revoke"
    for url in (
        "http://not-loopback.example/cb",
        "https://a.example/#evil",
        "https://x@y.example/cb",
        "javascript:bad",
        "https://a.example/\\evil",
    ):
        assert (
            browser.post("/register", json={"redirect_uris": [url]}).status_code == 400
        )
    assert (
        browser.post(
            "/register",
            json={
                "redirect_uris": ["http://127.0.0.1:3210/cb"],
                "token_endpoint_auth_method": "none",
            },
        ).status_code
        == 201
    )


@pytest.mark.parametrize("ready", [True, False])
def test_connecting_offers_google_only_when_set_up(browser, monkeypatch, ready):
    monkeypatch.setenv("OPENCLAY_GOOGLE_CLIENT_ID", "test-client")
    monkeypatch.setenv("OPENCLAY_GOOGLE_CLIENT_SECRET", "test-secret" if ready else "")
    params = authorization(register(browser))
    browser.cookies.clear()
    text = browser.get("/authorize", params=params).text
    assert ("Google" in text) == ("/auth/google" in text) == ready
    assert 'href="/sign-in"' in text and "Continue</a>" in text


def test_request_and_consent_validation(browser):
    params = authorization(register(browser))
    for bad in (
        {"redirect_uri": REDIRECT + "extra"},
        {"code_challenge_method": "plain"},
        {"resource": ORIGIN},
        {"code_challenge": "bad"},
    ):
        response = browser.get("/authorize", params=params | bad)
        assert response.status_code == 400 and "location" not in response.headers
    handle = consent(browser, params)
    data = {"consent": handle, "decision": "deny"}
    assert (
        browser.post(
            "/authorize", data=data, headers={"origin": "https://foreign.example"}
        ).status_code
        == 403
    )
    r = browser.post("/authorize", data=data)
    assert r.status_code == 303 and "error=access_denied" in r.headers["location"]
    browser.cookies.clear()
    assert "Sign in" in browser.get("/authorize", params=params).text


@pytest.mark.parametrize(
    "field,value",
    [
        ("code_verifier", "z" * 64),
        ("redirect_uri", REDIRECT + "x"),
        ("resource", ORIGIN),
        ("resource", ""),
    ],
)
def test_exchange_rejects_mismatch(browser, field, value):
    data = grant(browser, register(browser))
    response = browser.post("/token", data=data | {field: value})
    assert response.status_code == 400 and "error" in response.json()


def test_code_replay_rejected(browser):
    data = grant(browser, register(browser))
    assert browser.post("/token", data=data).is_success
    assert browser.post("/token", data=data).json()["error"] == "invalid_grant"


def test_access_rotation_and_revocation(browser, monkeypatch):
    client = register(browser)
    data = grant(browser, client)
    result = browser.post("/token", data=data)
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    pair = result.json()
    assert 0 < pair["expires_in"] <= 3600

    def headers(tokens):
        return {"Authorization": "Bearer " + tokens["access_token"]}

    browser.cookies.clear()
    assert (
        browser.get("/v1/me", headers=headers(pair)).json()["user"]["email"]
        == "sample@example.org"
    )
    assert browser.get("/tables", headers=headers(pair)).is_success
    assert browser.get("/v1/access-keys", headers=headers(pair)).status_code == 403
    assert browser.post(
        "/v1/tables/import/crm/hubspot", json={}, headers=headers(pair)
    ).status_code == 403
    monkeypatch.setenv("OPENCLAY_MCP_URL", RESOURCE + "/other")
    assert browser.get("/v1/me", headers=headers(pair)).status_code == 401
    monkeypatch.setenv("OPENCLAY_MCP_URL", RESOURCE)
    refresh = {
        "grant_type": "refresh_token",
        "client_id": client["client_id"],
        "resource": RESOURCE,
        "refresh_token": pair["refresh_token"],
    }
    assert (
        browser.post("/token", data=refresh | {"resource": ORIGIN}).status_code == 400
    )
    updated = browser.post("/token", data=refresh).json()
    assert updated["refresh_token"] != pair["refresh_token"]
    assert browser.get("/v1/me", headers=headers(pair)).status_code == 401
    assert browser.get("/v1/me", headers=headers(updated)).is_success
    assert (
        browser.post(
            "/revoke",
            data={"client_id": client["client_id"], "token": updated["refresh_token"]},
        ).status_code
        == 200
    )
    assert browser.get("/v1/me", headers=headers(updated)).status_code == 401


def test_client_auth_and_refresh_replay(browser):
    client = register(browser, "client_secret_basic")
    data = grant(browser, client)
    assert browser.post("/token", data=data).status_code == 401
    auth = (client["client_id"], client["client_secret"])
    token = browser.post("/token", data=data, auth=auth).json()
    refresh = {
        "grant_type": "refresh_token",
        "resource": RESOURCE,
        "refresh_token": token["refresh_token"],
    }
    current = browser.post("/token", data=refresh, auth=auth).json()
    assert browser.post("/token", data=refresh, auth=auth).status_code == 400
    assert (
        browser.get(
            "/v1/me", headers={"Authorization": "Bearer " + current["access_token"]}
        ).status_code
        == 401
    )


def test_token_expiry_and_client_binding(browser, db):
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import select

    from shared.models import OAuthGrant

    client = register(browser, "client_secret_post")
    data = grant(browser, client)
    other = register(browser)
    assert (
        browser.post(
            "/token", data=data | {"client_id": other["client_id"]}
        ).status_code
        == 400
    )
    pair = browser.post(
        "/token", data=data | {"client_secret": client["client_secret"]}
    ).json()
    access = pair["access_token"]
    info = {"Authorization": "Bearer " + access}
    assert browser.get("/v1/me", headers=info).is_success
    row = db.scalar(select(OAuthGrant))
    assert row.access_digest != access
    row.access_expires_at = datetime.now(UTC) - timedelta(minutes=1)
    db.flush()
    assert browser.get("/v1/me", headers=info).status_code == 401


def test_consent_cannot_follow_workspace_or_user_change(browser, db):
    cid = register(browser)
    handle = consent(browser, authorization(cid))
    _, other = account(db, "second")
    browser.cookies.clear()
    browser.cookies.set("__Host-openclay", other["Authorization"].split()[1])
    assert (
        browser.post(
            "/authorize", data={"decision": "allow", "consent": handle}
        ).status_code
        == 400
    )


def test_oauth_is_disabled_in_local_mode(client):
    assert client.get("/.well-known/oauth-authorization-server").status_code == 404
    assert client.post("/register", json={}).status_code == 404


def test_apps_that_nobody_allowed_are_forgotten(browser, db):
    from datetime import UTC, datetime, timedelta

    from shared.models import OAuthClient

    used, asked, unused = (register(browser) for _ in range(3))
    grant(browser, used)
    consent(browser, authorization(asked))  # Someone is still deciding.
    assert db.get(OAuthClient, used["client_id"]).unused_until is None
    old = datetime.now(UTC) - timedelta(minutes=1)
    for app_ in (asked, unused):
        db.get(OAuthClient, app_["client_id"]).unused_until = old
    db.flush()
    new = register(browser)
    db.expire_all()
    left = {c["client_id"]: bool(db.get(OAuthClient, c["client_id"])) for c in (used, asked, unused, new)}
    assert list(left.values()) == [True, True, False, True]
