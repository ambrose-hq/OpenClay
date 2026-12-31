import json
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import dns.exception
import dns.resolver
import jwt
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import select, text
from test_signin import CONFIRM, COOKIE, ORIGIN, browser, mails, request_link  # noqa: F401
from test_workspaces import account

from shared.auth import issue_token
from shared.models import CompanyLogin, Membership, OAuthClient, OAuthGrant, User

PATH = "/v1/company-login"
ISSUER = "https://acme.okta.example"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class Provider:
    """A sign-in provider and a DNS server, as the app sees them."""

    def __init__(self):
        self.issuer, self.records, self.sent = ISSUER, {}, []
        self.claims, self.key, self.status = {}, KEY, 200
        self.methods, self.watch = {}, lambda: None

    def fetch(self, method, url, body, headers, limit=0, timeout=10):
        assert limit and timeout <= 10
        self.sent.append((method, url, body, headers))
        self.watch()
        if url.endswith("/.well-known/openid-configuration"):
            reply = {
                "issuer": self.issuer,
                "authorization_endpoint": self.issuer + "/authorize",
                "token_endpoint": self.issuer + "/token",
                "jwks_uri": self.issuer + "/keys",
                **self.methods,
            }
        elif url.endswith("/keys"):
            public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
            reply = {"keys": [{**public, "kid": "one", "use": "sig"}]}
        else:
            signed = jwt.encode(
                self.claims, self.key, algorithm="RS256", headers={"kid": "one"}
            )
            return self.status, {}, json.dumps({"id_token": signed}).encode()
        return 200, {}, json.dumps(reply).encode()

    def resolve(self, name, kind, lifetime):
        assert kind == "TXT" and lifetime <= 5
        if name not in self.records:
            raise dns.resolver.NXDOMAIN
        if self.records[name] is None:
            raise dns.exception.Timeout
        return [
            SimpleNamespace(strings=[v[:9].encode(), v[9:].encode()])
            for v in self.records[name]
        ]


@pytest.fixture
def provider(monkeypatch):
    fake = Provider()
    monkeypatch.setenv("OPENCLAY_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr("api.company_login.fetch", fake.fetch)
    monkeypatch.setattr("dns.resolver.resolve", fake.resolve)
    return fake


def settings(**changes):
    return {
        "domain": "acme.example",
        "issuer": ISSUER,
        "client_id": "open-prospect",
        "client_secret": "s:cret/value",
    } | changes


def connect(browser, provider, owner, **changes):  # noqa: F811
    saved = browser.put(PATH, headers=owner, json=settings(**changes))
    assert saved.status_code == 200, saved.text
    info = saved.json()
    provider.records.setdefault(info["record_name"], []).append(info["record_value"])
    checked = browser.post(PATH + "/verify", headers=owner)
    assert checked.status_code == 200, checked.text
    return checked.json()


def start(browser, domain="acme.example"):  # noqa: F811
    browser.cookies.clear()
    sent = browser.get("/v1/auth/company", params={"domain": domain})
    return {
        k: v[0] for k, v in parse_qs(urlsplit(sent.headers["location"]).query).items()
    }


def sign_in(browser, provider, who, subject=None, session=None, **changes):  # noqa: F811
    """Go through the provider and return where the browser lands."""
    asked = start(browser)
    if session:
        browser.cookies.set(COOKIE, session["Authorization"].removeprefix("Bearer "))
    now = int(time.time())
    provider.claims = {
        "iss": provider.issuer,
        "sub": subject or "id-" + who,
        "aud": asked["client_id"],
        "exp": now + 300,
        "iat": now,
        "nonce": asked["nonce"],
        "email": who,
        "email_verified": True,
    } | changes
    path = asked["redirect_uri"].removeprefix(ORIGIN + "/api")
    reply = browser.get(path, params={"code": "abc", "state": asked["state"]})
    assert reply.status_code == 303
    return reply.headers["location"].removeprefix(ORIGIN)


def test_setup_needs_an_owner_and_proof_of_the_domain(browser, provider, db):  # noqa: F811
    wid, owner = account(db, "owner")
    _, member = account(db, "member", "member")
    for call in (
        lambda h: browser.get(PATH, headers=h),
        lambda h: browser.put(PATH, headers=h, json=settings()),
        lambda h: browser.post(PATH + "/verify", headers=h),
        lambda h: browser.patch(PATH, headers=h, json={"required": True}),
        lambda h: browser.delete(PATH, headers=h),
    ):
        assert call(member).status_code == 403
    assert browser.get(PATH, headers=owner).status_code == 404
    saved = browser.put(PATH, headers=owner, json=settings())
    info = saved.json()
    assert "s:cret" not in saved.text and not info["verified"]
    assert info["callback_url"] == f"{ORIGIN}/api/v1/auth/company/{wid}/callback"
    assert info["record_name"] == "_open-prospect.acme.example"
    # Nothing works before the record is there.
    assert start(browser) == {}
    verify = PATH + "/verify"
    assert browser.post(verify, headers=owner).status_code == 409
    provider.records[info["record_name"]] = ["open-prospect-verification=other"]
    assert browser.post(verify, headers=owner).status_code == 409
    provider.records[info["record_name"]] = None
    assert browser.post(verify, headers=owner).status_code == 503
    assert not browser.get(PATH, headers=owner).json()["verified"]
    provider.records[info["record_name"]] = ["spf", info["record_value"]]
    assert browser.post(verify, headers=owner).json()["verified"]
    asked = start(browser)
    assert asked["code_challenge_method"] == "S256" and "hd" not in asked
    # The secret can stay as it is. Another domain has to be proven again.
    again = settings(client_secret=None)
    assert browser.put(PATH, headers=owner, json=again).json()["verified"]
    other = {**again, "client_id": "other"}
    assert browser.put(PATH, headers=owner, json=other).status_code == 422
    moved = browser.put(PATH, headers=owner, json={**again, "domain": "new.example"})
    assert not moved.json()["verified"]


@pytest.mark.parametrize(
    "issuer",
    [
        "http://acme.okta.example",
        "https://127.0.0.1",
        "https://login.example/common",
        "nonsense",
    ],
)
def test_only_the_companys_own_public_provider(
    browser,  # noqa: F811
    provider,
    db,
    monkeypatch,
    issuer,
):
    from shared import hooks

    _, owner = account(db, "owner")
    if "common" not in issuer:
        monkeypatch.setattr("api.company_login.fetch", hooks.request)
    refused = browser.put(PATH, headers=owner, json=settings(issuer=issuer))
    assert refused.status_code == 422
    assert db.scalar(select(CompanyLogin.domain)) is None


def test_people_join_as_members_of_that_workspace_only(browser, provider, db):  # noqa: F811
    wid, owner = account(db, "owner")
    personal, _ = account(db, "ann")
    db.execute(
        text("UPDATE users SET email='ann@acme.example' WHERE email LIKE 'ann@%'")
    )
    db.commit()
    connect(browser, provider, owner)
    assert sign_in(browser, provider, "Ann@acme.example") == "/"
    me = browser.get("/v1/me").json()
    assert me["workspace_id"] == wid and me["role"] == "member"
    # The company's provider opens the company's workspace, not Ann's own one.
    assert [w["id"] for w in browser.get("/v1/workspaces").json()] == [wid]
    switch = {"workspace_id": personal}
    assert browser.post("/v1/workspaces/switch", json=switch).status_code == 403
    assert browser.get("/v1/me").json()["workspace_id"] == wid
    method, url, body, headers = next(s for s in provider.sent if s[0] == "POST")
    assert url == ISSUER + "/token" and "cret" not in body
    assert headers["Authorization"].startswith("Basic ")
    # The provider's ID decides from now on, also after a change of address.
    assert (
        sign_in(browser, provider, "ann.b@acme.example", "id-Ann@acme.example") == "/"
    )
    assert browser.get("/v1/me").json()["user"] == me["user"]
    # Somebody else who later gets the old address does not become Ann.
    problem = "/sign-in#company-changed"
    assert sign_in(browser, provider, "ann@acme.example", "id-new") == problem
    assert browser.get("/v1/me").status_code == 401
    # Once Ann is removed, the address is free again.
    who = f"/v1/members/{me['user']['id']}"
    assert browser.delete(who, headers=owner).status_code == 204
    assert sign_in(browser, provider, "ann@acme.example", "id-new") == "/"


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"iss": "https://other.example"}, "refused"),
        ({"aud": "other"}, "refused"),
        ({"azp": "other"}, "refused"),
        ({"nonce": "other"}, "refused"),
        ({"exp": 1}, "refused"),
        ({"sub": ""}, "refused"),
        ({"email": "ann@elsewhere.example"}, "email"),
        ({"email": "ann@sub.acme.example"}, "email"),
        ({"email": None}, "email"),
        ({"email_verified": False}, "email"),
        ({"email_verified": "false"}, "email"),
    ],
)
def test_every_claim_is_checked(browser, provider, db, changes, problem):  # noqa: F811
    _, owner = account(db, "owner")
    connect(browser, provider, owner)
    landed = sign_in(browser, provider, "ann@acme.example", **changes)
    assert landed == "/sign-in#company-" + problem
    assert browser.get("/v1/me").status_code == 401
    assert len(db.scalars(select(User)).all()) == 1


def test_signature_state_and_provider_errors(browser, provider, db):  # noqa: F811
    wid, owner = account(db, "owner")
    connect(browser, provider, owner)
    provider.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    refused = "/sign-in#company-refused"
    assert sign_in(browser, provider, "ann@acme.example") == refused
    provider.key, provider.status = KEY, 401
    assert sign_in(browser, provider, "ann@acme.example") == refused
    # A reply for one workspace is never handed to another workspace's provider.
    expired = ORIGIN + "/sign-in#company-expired"
    asked = start(browser)
    before = len(provider.sent)
    reply = {"code": "abc", "state": asked["state"]}
    for path, params in (
        (f"/v1/auth/company/{wid + 1}/callback", reply),
        (f"/v1/auth/company/{wid}/callback", reply | {"state": "other"}),
    ):
        assert browser.get(path, params=params).headers["location"] == expired
        start(browser)
    browser.cookies.clear()
    gone = browser.get(f"/v1/auth/company/{wid}/callback", params=reply)
    assert gone.headers["location"] == expired
    assert len(provider.sent) == before


def test_google_must_name_the_company(browser, provider, db):  # noqa: F811
    provider.issuer = "https://accounts.google.com"
    provider.methods = {"token_endpoint_auth_methods_supported": ["client_secret_post"]}
    _, owner = account(db, "owner")
    connect(browser, provider, owner, issuer=provider.issuer)
    assert start(browser)["hd"] == "acme.example"
    problem = "/sign-in#company-email"
    ann = "ann@acme.example"
    assert sign_in(browser, provider, ann) == problem
    assert sign_in(browser, provider, ann, hd="other.example") == problem
    assert sign_in(browser, provider, ann, hd="acme.example") == "/"
    posted = [s for s in provider.sent if s[0] == "POST"][-1]
    assert "client_secret=s%3Acret%2Fvalue" in posted[2]
    assert "Authorization" not in posted[3]


def test_one_workspace_holds_a_domain(browser, provider, db):  # noqa: F811
    _, first = account(db, "first")
    _, second = account(db, "second")
    one = connect(browser, provider, first)
    two = browser.put(PATH, headers=second, json=settings()).json()
    assert two["record_value"] != one["record_value"]
    records = provider.records[one["record_name"]]
    records.append(two["record_value"])
    verify = PATH + "/verify"
    assert browser.post(verify, headers=second).status_code == 409
    # When the domain changes hands, the old record goes and the new owner gets it.
    records.remove(one["record_value"])
    assert browser.post(verify, headers=second).json()["verified"]
    assert not browser.get(PATH, headers=first).json()["verified"]
    assert browser.post(verify, headers=first).status_code == 409


def test_required_company_login(browser, provider, db, mails):  # noqa: F811
    wid, owner = account(db, "owner")
    personal, _ = account(db, "bob")
    bob = db.scalar(select(User).filter_by(email="bob@example.org"))
    db.add(Membership(workspace_id=wid, user_id=bob.id, role="member"))
    db.flush()
    by_email = {
        "Authorization": "Bearer " + issue_token(db, wid, bob.id, kind="session")
    }
    db.commit()
    connect(browser, provider, owner)
    need = {"required": True}
    # It has to have worked once.
    assert browser.patch(PATH, headers=owner, json=need).status_code == 409
    assert sign_in(browser, provider, "ann@acme.example") == "/"
    ann = {"Authorization": "Bearer " + browser.cookies[COOKIE]}
    browser.cookies.clear()
    waiting = request_link(
        browser, mails, "guest@example.org", "/v1/invites", headers=owner
    )
    assert browser.get("/v1/me", headers=by_email).is_success
    assert browser.patch(PATH, headers=owner, json=need).json()["required"]
    # Email sessions of members end. Company sessions and owners stay signed in.
    assert browser.get("/v1/me", headers=by_email).status_code == 401
    assert browser.get("/v1/me", headers=ann).is_success
    assert browser.get(PATH, headers=owner).is_success
    guest = {"email": "guest@example.org"}
    assert browser.post("/v1/invites", headers=owner, json=guest).status_code == 409
    assert browser.post(CONFIRM, json=waiting).status_code == 403
    # Bob's own workspace still opens by email, and he cannot switch from there.
    link = request_link(browser, mails, "bob@example.org")
    assert browser.post(CONFIRM, json=link).json()["workspace_id"] == personal
    switch = {"workspace_id": wid}
    assert browser.post("/v1/workspaces/switch", json=switch).status_code == 403
    # Ann has only this workspace, so email does not let her in or make her a new one.
    link = request_link(browser, mails, "ann@acme.example")
    refused = browser.post(CONFIRM, json=link)
    assert refused.status_code == 403 and "company login" in refused.text
    # The owner's way back in.
    link = request_link(browser, mails, "owner@example.org")
    assert browser.post(CONFIRM, json=link).json()["role"] == "owner"
    # New provider settings have not worked yet, so members get email back.
    changed = settings(client_id="new")
    info = browser.put(PATH, headers=owner, json=changed).json()
    assert not info["required"] and info["worked_at"] is None and info["verified"]


def test_requiring_and_removing_end_the_right_access(browser, provider, db):  # noqa: F811
    wid, owner = account(db, "owner")
    connect(browser, provider, owner)
    assert sign_in(browser, provider, "ann@acme.example") == "/"
    ann = {"Authorization": "Bearer " + browser.cookies[COOKIE]}
    people = dict(
        db.execute(
            select(Membership.role, Membership.user_id).filter_by(workspace_id=wid)
        ).all()
    )
    db.add(OAuthClient(id="agent", name="Agent", redirects=[], method="none", refresh=True))
    db.flush()
    for uid in people.values():
        db.add(
            OAuthGrant(
                workspace_id=wid,
                user_id=uid,
                client_id="agent",
                redirect_uri="https://a.example",
                resource="r",
                challenge="c",
                session_digest="d",
                expires_at=text("now() + interval '1 day'"),
            )
        )
    db.commit()
    assert browser.patch(PATH, headers=owner, json={"required": True}).is_success
    assert db.scalars(select(OAuthGrant.user_id)).all() == [people["owner"]]
    assert browser.get("/v1/me", headers=ann).is_success
    assert browser.delete(PATH, headers=owner).status_code == 204
    assert browser.get("/v1/me", headers=ann).status_code == 401
    assert browser.get(PATH, headers=owner).status_code == 404
    assert start(browser) == {}


def test_off_without_sign_in(client):
    assert client.get("/v1/auth/company").status_code == 404
    assert client.get(PATH).status_code == 404


def test_only_our_own_page_starts_a_sign_in(browser, provider, db):  # noqa: F811
    _, owner = account(db, "owner")
    connect(browser, provider, owner)
    ask = {"url": "/v1/auth/company", "params": {"domain": "acme.example"}}
    for site in ("cross-site", "same-site", "none"):
        sent = browser.get(**ask, headers={"Sec-Fetch-Site": site})
        assert sent.headers["location"] == ORIGIN + "/sign-in#company-start"
    sent = browser.get(**ask, headers={"Sec-Fetch-Site": "same-origin"})
    assert sent.headers["location"].startswith(ISSUER)


def test_an_unchecked_email_never_makes_an_owner(browser, provider, db):  # noqa: F811
    _, owner = account(db, "owner")
    _, other = account(db, "other")
    db.execute(
        text("UPDATE users SET email='boss@acme.example' WHERE email LIKE 'owner@%'")
    )
    db.commit()
    connect(browser, provider, owner)
    unchecked = {"email_verified": None}
    ann, boss = "ann@acme.example", "boss@acme.example"
    assert sign_in(browser, provider, ann, **unchecked) == "/"
    refused = "/sign-in#company-owner"
    assert sign_in(browser, provider, boss, **unchecked) == refused
    assert sign_in(browser, provider, boss, session=other, **unchecked) == refused
    assert browser.get("/v1/me").json()["user"]["email"] == "other@example.org"
    # The owner proves it once, in a browser where they are signed in by email.
    assert sign_in(browser, provider, boss, session=owner, **unchecked) == "/"
    assert sign_in(browser, provider, boss, **unchecked) == "/"
    assert browser.get("/v1/me").json()["role"] == "owner"


def test_a_slow_provider_holds_no_connection(browser, provider, db):  # noqa: F811
    from api import limits

    wid, owner = account(db, "owner")
    held = []
    provider.watch = lambda: held.append(
        (db.in_transaction(), limits.waiting[wid] + limits.returning[wid])
    )
    connect(browser, provider, owner)
    assert sign_in(browser, provider, "ann@acme.example") == "/"
    assert held == [(False, 1)] * 3
    assert not limits.waiting[wid] and not limits.returning[wid]
    # Only a few wait at once. The others are asked to try again.
    limits.waiting[wid] = limits.EACH_WORKSPACE
    limits.returning[wid] = limits.EACH_COMPANY
    try:
        busy = "/sign-in#company-busy"
        assert sign_in(browser, provider, "ann@acme.example") == busy
        assert browser.put(PATH, headers=owner, json=settings()).status_code == 429
        assert browser.post(PATH + "/verify", headers=owner).status_code == 429
    finally:
        limits.waiting.clear()
        limits.returning.clear()


def test_strangers_cannot_keep_others_busy(browser, provider, db):  # noqa: F811
    from api import limits

    wid, owner = account(db, "owner")
    connect(browser, provider, owner)
    busy = "/sign-in#company-busy"
    mine = "testclient"  # The address of the test browser.
    try:
        # Returns from a login take nothing away from previews and settings.
        limits.returning["others"] = limits.EVERY_COMPANY
        assert sign_in(browser, provider, "ann@acme.example") == busy
        assert browser.put(PATH, headers=owner, json=settings()).is_success
        assert browser.post(PATH + "/verify", headers=owner).status_code != 429
        limits.returning.clear()
        # A few people from one office can sign in at once.
        limits.visitors[mine] = 3
        assert sign_in(browser, provider, "ann@acme.example") == "/"
        # One visitor cannot use up a company's places.
        assert limits.EACH_VISITOR < limits.EACH_COMPANY
        limits.visitors[mine] = limits.EACH_VISITOR
        assert sign_in(browser, provider, "ann@acme.example") == busy
        assert not limits.returning[wid]
        limits.visitors.clear()
        limits.visitors["203.0.113.9"] = limits.EACH_VISITOR
        assert sign_in(browser, provider, "ann@acme.example") == "/"
    finally:
        limits.returning.clear()
        limits.visitors.clear()
