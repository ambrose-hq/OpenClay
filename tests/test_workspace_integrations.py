from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from test_hubspot import FakeHubSpot
from test_hubspot import client as hub_client
from test_reasoning import setup
from test_research import run
from test_salesforce import ORG, FakeOrg, org
from test_slack import HOOK
from test_workspaces import account

from integrations import hubspot, salesforce, slack
from shared.events import emit
from shared.models import Evidence
from shared.workspaces import workspace_scope


@pytest.fixture
def team(client, db, monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    monkeypatch.setenv("OPENCLAY_ENCRYPTION_KEY", Fernet.generate_key().decode())
    wid, alice = account(db, "push-a")
    _, bob = account(db, "push-b")
    client.headers.update(alice)
    t, *_ = setup(client)
    run(client, db, t)
    return wid, t, alice, bob


ROOT = "/v1/integrations"
CREDS = {
    "hubspot": {"token": "pat-test"},
    "salesforce": {
        "instance_url": ORG,
        "client_id": "sf-app-key",
        "client_secret": "sf-app-secret",
    },
    "slack": {"webhook_url": HOOK},
}


@pytest.fixture(autouse=True)
def salesforce_sign_in(monkeypatch):
    monkeypatch.setattr(salesforce, "sign_in", lambda **_: (ORG, "sf-test"))


def save(client, provider, **extra):
    r = client.put(ROOT + "/" + provider, json=CREDS[provider] | extra)
    assert r.is_success, r.text
    assert r.json()["masked"].startswith("****")
    return r


def test_scoped_credentials(client, db, team, monkeypatch):
    from shared.models import Integration

    _, t, alice, bob = team
    for name, body in CREDS.items():
        r = save(client, name)
        listed = client.get(ROOT)
        ciphertext = db.scalar(select(Integration.ciphertext).filter_by(provider=name))
        for value in body.values():
            assert (
                value not in r.text + listed.text and value.encode() not in ciphertext
            )
    assert len(client.get(ROOT).json()) == 3
    client.headers.update(bob)
    assert client.get(ROOT).json() == []
    assert client.delete(ROOT + "/slack").status_code == 404
    other, *_ = setup(client)
    for path, body in [
        ("push/hubspot", {"mapping": {"fit": "fit"}}),
        ("push/salesforce", {"mapping": {"fit": "Fit__c"}}),
        ("notify/slack", {}),
    ]:
        assert client.post(f"/v1/tables/{t}/" + path, json=body).status_code == 404
        r = client.post(f"/v1/tables/{other}/" + path, json=body)
        assert r.status_code == 422 and "credential" in r.text
    client.headers.update(alice)
    assert client.delete(ROOT + "/slack").status_code == 204


def test_push_and_notify(client, team, monkeypatch):
    _, t, *_ = team
    for p in CREDS:
        save(client, p)
    fake = FakeHubSpot()
    sf = FakeOrg([])
    posted = []
    hub = hub_client(fake)
    crm = org(sf)
    monkeypatch.setattr(hubspot, "HubSpot", lambda token: hub)
    monkeypatch.setattr(salesforce, "Salesforce", lambda instance_url, token: crm)
    monkeypatch.setattr(slack, "post", lambda url, msg: posted.append((url, msg)))
    path = f"/v1/tables/{t}"
    for provider, field in (
        ("hubspot", "numberofemployees"),
        ("salesforce", "NumberOfEmployees"),
    ):
        r = client.post(
            path + "/push/" + provider,
            json={"mapping": {"employees": field}, "only": "fit"},
        )
        assert r.is_success, r.text
        assert r.json()["created"] == 1
    assert fake.companies["100"]["numberofemployees"] == 430
    assert next(iter(sf.accounts.values()))["NumberOfEmployees"] == 430
    result = client.post(
        path + "/notify/slack", json={"only": "fit", "show": ["employees"]}
    )
    assert result.json() == {"posted": True}
    assert posted[0][0] == HOOK and "employees 430" in str(posted[0][1])

    # Once the checker rejects the proof, the same company is not sent again.
    monkeypatch.setattr(
        "api.grid.rejected", lambda db, *_: set(db.scalars(select(Evidence.id)))
    )
    fake.companies.clear()
    r = client.post(
        path + "/push/hubspot",
        json={"mapping": {"employees": "numberofemployees"}, "only": "fit"},
    )
    assert (r.json()["created"], r.json()["left_out"]) == (0, 1)
    assert not fake.companies
    client.post(path + "/notify/slack", json={"only": "fit"})
    assert "1 more left out: weak proof" in posted[1][1]["text"]


def test_secrets_never_echo(client, team, monkeypatch):
    _, t, *_ = team
    for provider, body in [
        ("slack", {"webhook_url": "https://other.example/secret-path"}),
        (
            "salesforce",
            CREDS["salesforce"]
            | {"client_secret": "sensitive", "instance_url": "https://a.b/secret-path"},
        ),
        ("hubspot", {"token": {"raw": "sensitive"}}),
    ]:
        r = client.put(ROOT + "/" + provider, json=body)
        assert r.status_code == 422
        assert "sensitive" not in r.text and "secret-path" not in r.text
    save(client, "slack")

    def fail(*args):
        raise slack.SlackError("provider echoed " + HOOK)

    monkeypatch.setattr(slack, "post", fail)
    r = client.post(f"/v1/tables/{t}/notify/slack", json={})
    assert r.status_code == 502 and HOOK not in r.text


def test_opt_in_delivery_only_for_new_matching_events(client, db, team, monkeypatch):
    from shared.models import SlackDelivery
    from worker.notifications import deliver_one

    wid, *_ = team
    posts = []
    monkeypatch.setattr(slack, "post", lambda url, msg: posts.append((url, msg)))
    assert not deliver_one(db)
    save(client, "slack", events=["run.finished", "alert.raised"])
    with workspace_scope(db, wid):
        emit(db, wid, "run.paused", {"run_id": 10})
        emit(db, wid, "run.finished", {"run_id": 11, "table_id": 2, "done": 1})
        emit(db, wid, "alert.raised", {"alert_id": 12, "table_id": 2})
        db.commit()
    assert not posts
    assert deliver_one(db) and deliver_one(db)
    assert not deliver_one(db)
    assert len(posts) == 2 and all(url == HOOK for url, _ in posts)
    assert "11" in str(posts[0]) and "12" in str(posts[1])
    with workspace_scope(db, wid):
        emit(db, wid, "alert.raised", {"alert_id": 13})
        db.commit()

    def fail(*args):
        raise slack.SlackError("unavailable")

    monkeypatch.setattr(slack, "post", fail)
    assert deliver_one(db)
    assert not deliver_one(db)
    item = db.scalar(select(SlackDelivery))
    assert item.attempts == 1
    item.next_attempt = datetime.now(UTC) - timedelta(minutes=1)
    db.flush()
    item.attempts = 4
    db.flush()
    assert deliver_one(db)
    assert db.scalar(select(SlackDelivery)) is None
    with workspace_scope(db, wid):
        emit(db, wid, "alert.raised", {"alert_id": 14})
        db.commit()
    assert client.delete(ROOT + "/slack").is_success
    assert not deliver_one(db)


def test_member_can_post_but_cannot_replace_destination(
    client, db, team, monkeypatch, caplog
):
    import logging

    import httpx

    from shared.auth import issue_token
    from shared.models import Membership, User

    wid, t, *_ = team
    save(client, "slack")
    member = User(email="member@example.org")
    db.add(member)
    db.flush()
    db.add(Membership(workspace_id=wid, user_id=member.id, role="member"))
    db.flush()
    token = issue_token(db, wid, member.id, kind="session")
    db.commit()
    client.headers.update({"Authorization": "Bearer " + token})
    assert client.put(ROOT + "/slack", json=CREDS["slack"]).status_code == 403
    assert client.delete(ROOT + "/slack").status_code == 403
    real_post = slack.post

    def respond(request):
        assert request.extensions["timeout"]["read"] == 10
        return httpx.Response(200, text="ok")

    transport = httpx.MockTransport(respond)
    monkeypatch.setattr(
        slack, "post", lambda url, payload: real_post(url, payload, transport=transport)
    )
    with caplog.at_level(logging.INFO, logger="httpx"):
        result = client.post(f"/v1/tables/{t}/notify/slack", json={})
    assert result.is_success and HOOK not in caplog.text


def test_partial_salesforce_failures_hide_credentials(client, team, monkeypatch):
    _, t, *_ = team
    save(client, "salesforce")
    monkeypatch.setattr(
        salesforce,
        "push",
        lambda *args, **kwargs: {
            "failed": [{"errors": [{"message": "sf-test " + ORG}]}]
        },
    )
    result = client.post(
        f"/v1/tables/{t}/push/salesforce", json={"mapping": {"fit": "Fit__c"}}
    )
    assert result.is_success and "[redacted]" in result.text
    assert "sf-test" not in result.text and ORG not in result.text


def test_salesforce_sign_in_is_checked_and_renewed(client, team, monkeypatch):
    _, t, *_ = team
    calls = []

    def sign_in(**fields):
        calls.append(fields)
        if fields["client_secret"] == "wrong-one":
            raise salesforce.SignInError("Not accepted")
        return ORG, f"token-{len(calls)}"

    monkeypatch.setattr(salesforce, "sign_in", sign_in)
    refused = client.put(
        ROOT + "/salesforce", json=CREDS["salesforce"] | {"client_secret": "wrong-one"}
    )
    assert refused.status_code == 422 and refused.json()["detail"] == "Not accepted"
    assert client.get(ROOT).json() == []
    save(client, "salesforce")
    used = []
    fake = FakeOrg([])
    crm = org(fake)

    def connect(url, token):
        used.append(token)
        return crm

    monkeypatch.setattr(salesforce, "Salesforce", connect)
    # The first push closes its client, so later ones only need the new token.
    monkeypatch.setattr(crm.client, "close", lambda: None)
    path = f"/v1/tables/{t}/push/salesforce"
    for _ in range(2):
        assert client.post(path, json={"mapping": {"fit": "Fit__c"}}).is_success
    assert used == ["token-3", "token-4"]

    def refuse(**_):
        raise salesforce.SignInError("Not accepted")

    monkeypatch.setattr(salesforce, "sign_in", refuse)
    failed = client.post(path, json={"mapping": {"fit": "Fit__c"}})
    assert failed.status_code == 502 and failed.json()["detail"] == "Not accepted"
