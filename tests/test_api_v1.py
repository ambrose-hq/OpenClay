import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select
from test_partners import auth, create
from test_workspaces import account

from shared.events import emit
from shared.workspaces import workspace_scope
from worker.engine import work_one


@pytest.fixture
def access(client, db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    monkeypatch.setenv("OPENCLAY_ENCRYPTION_KEY", Fernet.generate_key().decode())
    wid, owner = account(db, "partner")
    key = client.post("/v1/access-keys", headers=owner, json={"name": "test"}).json()[
        "token"
    ]
    client.headers.update(auth(key))
    return wid


def test_spec_matches_served_api(client):
    spec = client.get("/openapi.json").json()
    assert "/v1/tables" in spec["paths"] and "/tables" not in spec["paths"]
    ids = set()
    for path, methods in spec["paths"].items():
        for verb, operation in methods.items():
            assert operation["description"] and operation["summary"], path
            assert operation["operationId"] not in ids
            ids.add(operation["operationId"])
            if (
                path.startswith("/v1/")
                and verb in ("post", "put", "patch", "delete")
                and operation.get("security")
            ):
                assert any(
                    p["name"] == "Idempotency-Key"
                    for p in operation.get("parameters", [])
                ), path
    assert json.loads(Path("openapi.json").read_text()) == spec


def test_write_replay_paging_and_errors(client, access):
    path = "/v1/tables"
    headers = {"Idempotency-Key": "first"}
    body = {"name": "A", "row_key_field": "domain"}
    first = client.post(path, headers=headers, json=body)
    assert first.status_code == 201, first.text
    second = client.post(path, headers=headers, json=body)
    assert second.content == first.content and second.status_code == 201
    bad = client.post(path, headers=headers, json={**body, "name": "B"})
    assert bad.status_code == 409 and bad.json()["code"] == "conflict"
    assert client.post(path, json={**body, "name": "B"}).is_success
    page = client.get(path + "?limit=1")
    assert len(page.json()) == 1 and page.headers["x-next-offset"] == "1"
    assert client.get(path + "?limit=1&offset=1").json()[0]["name"] == "A"
    assert len(client.get("/tables").json()) == 2
    for response in [
        client.get(path + "/9999999"),
        client.get(path + "?limit=0"),
        client.post(path, json={}),
        client.get(path, headers=auth("bad")),
    ]:
        assert response.status_code >= 400
        assert response.json()["code"] and isinstance(response.json()["message"], str)
    delete = path + "/" + str(first.json()["table_id"]) + "?confirm=A"
    for _ in range(2):
        assert (
            client.delete(delete, headers={"Idempotency-Key": "remove"}).status_code
            == 204
        )


def test_key_limits_and_independent_namespaces(client, access, monkeypatch):
    child = create(client)
    monkeypatch.setenv("OPENCLAY_KEY_RPM", "2")
    assert client.get("/tables").is_success
    limit = client.get("/v1/me")
    assert limit.status_code == 429 and limit.headers["retry-after"]
    assert client.get("/v1/me", headers=auth(child["token"])).is_success


def test_access_key_to_signed_webhook(client, db, access, monkeypatch):
    from worker import webhooks

    monkeypatch.delenv("OPENCLAY_PRICES", raising=False)
    child = create(client, cap=0)
    client.headers.update(auth(child["token"]))
    assert client.put("/v1/settings", json={"test_mode": True}).is_success
    hook = client.post(
        "/v1/webhooks",
        json={"url": "https://partner.example/events", "events": ["run.finished"]},
    )
    assert hook.status_code == 201, hook.text
    secret = hook.json()["secret"]
    assert secret not in client.get("/v1/webhooks").text
    sent = []
    previous = None

    def send(url, body, headers):
        sent.append((url, body, headers))
        return 204

    monkeypatch.setattr(webhooks, "post", send)
    for _ in range(2):
        t = client.post(
            "/v1/tables/import",
            json={
                "csv_text": "Site\nexample.org\n",
                "mapping": {"Site": "domain"},
                "row_key_field": "domain",
            },
        ).json()["table_id"]
        path = f"/v1/tables/{t}"
        for name, source in [("employees", "pdl"), ("size", "web")]:
            assert client.post(
                path + "/research",
                json={
                    "name": name,
                    "prompt": "How many employees?",
                    "input_field": "domain",
                    "source": source,
                },
            ).is_success
        assert client.post(
            path + "/reasoning",
            json={"name": "fit", "prompt": "Good fit?", "depends_on": ["size"]},
        ).is_success
        run = client.post(path + "/runs", json={"budget": 0, "cell_budget": 0}).json()
        while work_one(db):
            pass
        status = client.get(f"/v1/runs/{run['id']}").json()
        assert status["done"] == 3 and float(status["spent"]) == 0, status
        values = sorted(
            client.get(path).json()["rows"][0]["values"].items(),
            key=lambda pair: int(pair[0]),
        )
        values = [v for k, v in values]
        if sent:
            assert values == previous
        previous = values
        assert webhooks.deliver_one(db)
        url, body, headers = sent[-1]
        assert url == "https://partner.example/events"
        event = json.loads(body)
        assert (
            event["type"] == "run.finished" and event["payload"]["run_id"] == run["id"]
        )
        expected = hmac.new(
            secret.encode(),
            headers["X-OpenClay-Timestamp"].encode() + b"." + body,
            hashlib.sha256,
        ).hexdigest()
        assert hmac.compare_digest(
            headers["X-OpenClay-Signature"], "sha256=" + expected
        )
    assert len(sent) == 2


def test_webhook_backoff_isolation_replay(client, db, access, monkeypatch):
    from shared.models import WebhookDelivery
    from worker import webhooks

    for url in (
        "http://partner.example",
        "https://127.0.0.1/a",
        "https://user@partner.example",
        "https://[::1]",
    ):
        assert (
            client.post(
                "/v1/webhooks", json={"url": url, "events": ["run.paused"]}
            ).status_code
            == 422
        )
    endpoint = client.post(
        "/v1/webhooks",
        json={
            "url": "https://partner.example/events",
            "events": ["alert.raised", "run.paused"],
        },
    ).json()["id"]
    with workspace_scope(db, access):
        emit(db, access, "run.finished", {})
        emit(db, access, "alert.raised", {"alert_id": 1})
        db.commit()
    monkeypatch.setattr(webhooks, "post", lambda *_: 503)
    assert webhooks.deliver_one(db) and not webhooks.deliver_one(db)
    path = f"/v1/webhooks/{endpoint}/deliveries"
    log = client.get(path).json()
    assert len(log) == 1 and log[0]["attempts"] == 1 and log[0]["status_code"] == 503
    replay = path + f"/{log[0]['id']}/replay"
    other = auth(create(client)["token"])
    assert client.get(path, headers=other).status_code == 404
    assert client.post(replay, headers=other).status_code == 404
    row = db.scalar(select(WebhookDelivery))
    row.next_attempt = datetime.now(UTC) - timedelta(seconds=1)
    db.flush()
    monkeypatch.setattr(webhooks, "post", lambda *_: 200)
    assert webhooks.deliver_one(db)
    assert client.post(replay).is_success and webhooks.deliver_one(db)
    assert len(client.get(path).json()) == 2


def test_delivery_pins_public_ip_and_disallows_mixed_dns(monkeypatch):
    from shared import hooks

    calls = []

    class Pool:
        def __init__(self, ip, **options):
            calls.append((ip, options))

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def urlopen(self, method, path, **options):
            assert path == "/events?x=1" and method == "POST"
            assert not options["redirect"] and not options["retries"]
            assert options["headers"]["Host"] == "partner.example"
            self.status = 302
            return self

    addresses = ["8.8.8.8"]
    monkeypatch.setattr(
        hooks.socket,
        "getaddrinfo",
        lambda *a, **kw: [(None, None, None, None, (ip, 443)) for ip in addresses],
    )
    monkeypatch.setattr(hooks.urllib3, "HTTPSConnectionPool", Pool)
    url = "https://partner.example/events?x=1"
    assert hooks.post(url, b"{}", {}) == 302
    assert calls == [
        (
            "8.8.8.8",
            {
                "server_hostname": "partner.example",
                "assert_hostname": "partner.example",
            },
        )
    ]
    addresses.append("127.0.0.1")
    with pytest.raises(ValueError):
        hooks.post(url, b"{}", {})
    assert len(calls) == 1


def test_retry_secret_encryption_and_key_isolation(client, access, db):
    from shared.models import WriteRequest

    child = create(client)
    path = "/v1/webhooks"
    headers = {"Idempotency-Key": "register"}
    body = {"url": "https://partner.example/events", "events": ["run.finished"]}
    original = client.post(path, json=body, headers=headers)
    again = client.post(path, json=body, headers=headers)
    assert original.status_code == 201 and again.json() == original.json()
    assert original.json()["secret"].encode() not in db.scalar(
        select(WriteRequest.response)
    )
    other = client.post(path, json=body, headers={**headers, **auth(child["token"])})
    assert (
        other.status_code == 201 and other.json()["secret"] != original.json()["secret"]
    )


def test_test_mode_switch_cannot_reuse_synthetic_facts(client, access, db, monkeypatch):
    from decimal import Decimal

    from test_research import add, imported, run

    from shared.provider_runtime import Result
    from shared.providers import Providers

    assert client.put("/v1/settings", json={"test_mode": True}).is_success
    t = imported(client)
    assert add(client, t, source="pdl").is_success
    assert run(client, db, t)["done"] == 1
    assert client.post(f"/v1/tables/{t}/notify/slack", json={}).json()["test_mode"]
    assert client.put("/v1/settings", json={"test_mode": False}).is_success
    monkeypatch.setenv("OPENCLAY_PRICES", '{"pdl":0.1}')
    monkeypatch.setattr(
        Providers,
        "company",
        lambda *_: Result({"match": True, "employee_count": 12345}, Decimal("0.1")),
    )
    result = run(client, db, t)
    assert result["done"] == 1 and Decimal(result["spent"]) == Decimal("0.1")


def test_work_in_progress_blocks_duplicate_write(client, access, db):
    from shared.models import WriteRequest

    path = "/v1/tables"
    data = {"name": "only once", "row_key_field": "domain"}
    headers = {"Idempotency-Key": "wait"}
    assert client.post(path, headers=headers, json=data).is_success
    db.scalar(select(WriteRequest)).response = None
    db.commit()
    assert client.post(path, headers=headers, json=data).status_code == 409
    assert len(client.get(path).json()) == 1


def test_webhook_limit_per_workspace(client, db, access):
    def add(i, headers=None):
        return client.post(
            "/v1/webhooks",
            headers=headers,
            json={"url": f"https://partner.example/{i}", "events": ["run.finished"]},
        )

    for i in range(10):
        assert add(i).is_success
    assert add(10).status_code == 409
    _, other = account(db, "other")
    assert add(10, other).is_success
    first = client.get("/v1/webhooks").json()[0]
    assert client.delete("/v1/webhooks/" + str(first["id"])).is_success
    assert add(10).is_success
