import json
import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import get_args

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select

from api import keys
from api.main import app
from shared import pages, provider_runtime
from shared.credentials import DEFAULT_MODEL, Provider, seal
from shared.db import get_session
from shared.models import ProviderKey, ResponseCache, Table, Workspace
from shared.provider_runtime import Bucket, ProviderError, Result, clear_expired, price
from shared.providers import Providers
from shared.targets import ResearchPrices

SECRET = "example-secret-never-send-3401"


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    monkeypatch.setenv("OPENCLAY_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv(
        "OPENCLAY_PRICES",
        json.dumps(
            {
                "openai/demo/input": 1,
                "openai/demo/output": 2,
                "anthropic/demo/input": 1,
                "anthropic/demo/output": 2,
                "adaption/demo/input": 1,
                "adaption/demo/output": 2,
                "serper": 0.002,
                "pdl": 0.10,
            }
        ),
    )
    monkeypatch.setenv("OPENCLAY_REQUESTS_PER_SECOND", "100000")
    monkeypatch.setenv("OPENCLAY_ADAPTION_REQUESTS_PER_SECOND", "100000")
    monkeypatch.setenv("OPENCLAY_OPENAI_BASE_URL", "https://api.openai.com/v1")
    provider_runtime.bucket.cache_clear()
    yield
    provider_runtime.bucket.cache_clear()


def test_keys_name_the_prices_that_are_missing(db, monkeypatch):
    app.dependency_overrides[get_session] = lambda: db
    try:
        with TestClient(app) as client:

            def missing(provider, prices):
                monkeypatch.setenv("OPENCLAY_PRICES", prices)
                (key,) = [
                    k for k in client.get("/keys").json() if k["provider"] == provider
                ]
                return key["missing_prices"]

            for provider in ("pdl", "youcom", "openai"):
                body = {"provider": provider, "key": SECRET}
                assert client.post("/keys", json=body).status_code == 201
            assert missing("pdl", "null") == missing("pdl", "5") == ["pdl"]
            assert missing("pdl", '{"pdl": null}') == ["pdl"]
            assert missing("pdl", '{"pdl": -1}') == ["pdl"]
            assert missing("pdl", '{"pdl": 0}') == []
            assert missing("youcom", '{"youcom.page": null}') == ["youcom.page"]
            absent = ["openai/MODEL/input", "openai/MODEL/output"]
            assert missing("openai", "5") == absent
            # Every service on the Keys page works with no prices set.
            for provider in ("pdl", "youcom", "openai"):
                assert missing(provider, "") == missing(provider, "{}") == []
    finally:
        app.dependency_overrides.clear()


def test_default_prices(monkeypatch):
    monkeypatch.setenv("OPENCLAY_PRICES", "{}")
    # A saved key is never used without its price, so every service needs one.
    assert not any(keys.missing_prices(name) for name in get_args(Provider))
    default = f"openai/{DEFAULT_MODEL}/input"
    assert price(default) == Decimal("0.1") and price("serper") == Decimal("0.001")
    monkeypatch.setenv("OPENCLAY_PRICES", '{"serper": 0.0003}')
    assert price("serper") == Decimal("0.0003") and price(default) == Decimal("0.1")
    with pytest.raises(ProviderError, match="price"):
        price("openai/unknown/input")


def test_credentials(db, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    app.dependency_overrides[get_session] = lambda: db
    try:
        with TestClient(app) as client:
            body = {"provider": "openai", "key": SECRET}
            responses = [client.post("/keys", json=body)]
            assert responses[0].status_code == 201
            key_id = responses[0].json()["id"]
            assert SECRET.encode() not in db.get(ProviderKey, key_id).ciphertext
            responses.append(client.get("/keys"))
            assert responses[-1].json()[0]["masked"] == "****3401"
            responses.append(client.post("/keys", json=body))
            assert responses[-1].status_code == 409
            responses.append(client.post("/keys", json={"key": SECRET}))
            assert responses[-1].status_code == 422
            monkeypatch.delenv("OPENCLAY_ENCRYPTION_KEY")
            responses.append(client.get("/keys"))
            assert responses[-1].status_code == 503
            assert client.delete(f"/keys/{key_id}").status_code == 204
            assert client.get("/keys").json() == []
            assert all(SECRET not in r.text for r in responses)
            assert SECRET not in caplog.text
    finally:
        app.dependency_overrides.pop(get_session)


def fake(db, provider, handler):
    db.add(ProviderKey(provider=provider, ciphertext=seal(provider, SECRET)))
    db.flush()
    return Providers(db, transport=httpx.MockTransport(handler))


@pytest.mark.parametrize("provider", ["openai", "anthropic", "adaption"])
def test_chat(db, provider):
    requests = []

    def handle(req):
        requests.append(req)
        if provider == "anthropic":
            assert req.headers["x-api-key"] == SECRET
            return httpx.Response(
                200,
                json={
                    "content": [{"type": "text", "text": '{"n":1}'}],
                    "usage": {"input_tokens": 100, "output_tokens": 25},
                },
            )
        assert req.headers["authorization"] == "Bearer " + SECRET
        sent = json.loads(req.content)
        assert sent["response_format"]["type"] == "json_object"
        if provider == "adaption":
            assert req.url.host == "api.prod.adaptionlabs.ai"
            assert sent["reasoning_effort"] == "none"
        else:
            assert req.url.host == "api.openai.com"
            assert "reasoning_effort" not in sent
            assert sent["max_completion_tokens"] == 1024 and "max_tokens" not in sent
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"n":1}'}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 25},
            },
        )

    client = fake(db, provider, handle)
    result = client.chat(provider, "demo", "Count")
    assert result.data == {"json": {"n": 1}, "input_tokens": 100, "output_tokens": 25}
    assert result.cost == Decimal("0.00015")
    again = client.chat(provider, "demo", "Count")
    assert again.hit and again.cost == 0 and again.data == result.data
    assert len(requests) == 1
    entry = db.scalar(select(ResponseCache).filter_by(provider=provider))
    assert entry.hits == 1 and SECRET.encode() not in entry.response
    entry.fetched_at -= timedelta(days=2)
    assert not client.chat(provider, "demo", "Count").hit
    assert len(requests) == 2


def test_expired_copies_are_erased_but_still_price_estimates(db):
    now = datetime.now(UTC)
    other = Workspace(name="Other")
    db.add(other)
    db.flush()

    def copy(name, age, ttl, wid=1):
        entry = ResponseCache(
            workspace_id=wid,
            request_hash=name,
            provider="openai",
            response=b'{"private": 1}',
            cost=Decimal("0.25"),
            ttl_seconds=ttl,
            fetched_at=now - timedelta(seconds=age),
        )
        db.add(entry)
        return entry

    old = [copy("a", 3601, 3600), copy("b", 90000, 86400, other.id), copy("c", 1, 0)]
    fresh = copy("d", 3000, 3600)
    db.flush()
    assert clear_expired(db)
    assert not clear_expired(db)
    db.expire_all()
    assert [entry.response for entry in old] == [b""] * 3
    assert fresh.response == b'{"private": 1}'
    assert ResearchPrices(db, None).model_rates == {"openai": Decimal("0.25")}


def test_an_erased_copy_is_fetched_again(db):
    sent = []

    def handle(req):
        sent.append(req)
        reply = {
            "choices": [{"message": {"content": "{}"}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        }
        return httpx.Response(200, json=reply)

    client = fake(db, "openai", handle)
    client.chat("openai", "demo", "Count")
    # Erasing can land while the same answer is being fetched again.
    db.scalar(select(ResponseCache)).response = b""
    assert not client.chat("openai", "demo", "Count").hit
    assert client.chat("openai", "demo", "Count").hit
    assert len(sent) == 2


def test_copies_outlive_a_deleted_table_only_until_they_expire(db, client):
    provider_runtime.cached(
        db, "serper", "/search", {"q": "acme"}, 1, lambda: Result({"found": 1}, 0)
    )
    table = Table(name="Leads", row_key_field="domain")
    db.add(table)
    db.flush()
    assert client.delete(f"/tables/{table.id}?confirm=Leads").status_code == 204
    entry = db.scalar(select(ResponseCache))
    assert not clear_expired(db) and entry.response
    entry.fetched_at -= timedelta(days=2)
    db.flush()
    assert clear_expired(db)
    db.refresh(entry)
    assert entry.response == b""


def test_request_limits_fit_the_server(db, monkeypatch):
    sent = []

    def handle(req):
        sent.append(json.loads(req.content))
        reply = {
            "choices": [{"message": {"content": "{}"}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        }
        return httpx.Response(200, json=reply)

    monkeypatch.setenv(
        "OPENCLAY_PRICES", '{"openai/gpt-6-luna/input":1,"openai/gpt-6-luna/output":1}'
    )
    client = fake(db, "openai", handle)
    client.chat("openai", "gpt-6-luna", "Count")
    assert sent[-1]["reasoning_effort"] == "none"
    monkeypatch.setenv("OPENCLAY_OPENAI_BASE_URL", "http://localhost:11434/v1")
    client.chat("openai", "gpt-6-luna", "Count")
    assert sent[-1]["max_tokens"] == 1024 and "reasoning_effort" not in sent[-1]


def test_adaption_never_uses_the_openai_address_or_key(db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_OPENAI_BASE_URL", "http://localhost:11434/v1")
    client = fake(db, "openai", lambda req: pytest.fail("No request may be sent"))
    with pytest.raises(ProviderError, match="Missing provider credential"):
        client.chat("adaption", "demo", "Count")


def test_search_backoff_and_cache(db, monkeypatch):
    delays = []
    # Exercise HTTP retry timing independently of the separately tested token clock.
    monkeypatch.setattr(Bucket, "take", lambda self: None)
    monkeypatch.setattr(provider_runtime.time, "sleep", delays.append)
    replies = [
        httpx.Response(429, headers={"Retry-After": "2"}),
        httpx.Response(429),
        httpx.Response(
            200,
            json={
                "organic": [
                    {"link": "https://www.google.com/goto?url=CAES1Q"},
                    {"link": "https://example.org", "snippet": "hello"},
                ]
            },
        ),
    ]
    client = fake(db, "serper", lambda req: replies.pop(0))
    result = client.search(" test  company ")
    assert result.data["results"][0]["snippet"] == "hello"
    assert result.cost == Decimal("0.002")
    assert client.search("test company").hit
    assert delays == [2, 2]


def test_enrichment(db):
    def handle(req):
        assert req.headers["x-api-key"] == SECRET
        if req.url.params["website"] == "missing.org":
            return httpx.Response(404)
        return httpx.Response(
            200, json={"id": "company", "employee_count": 300, "industry": "software"}
        )

    client = fake(db, "pdl", handle)
    no = client.company("missing.org")
    assert not no.data["match"] and no.cost == 0
    yes = client.company("www.Example.org/")
    assert yes.data["employee_count"] == 300 and yes.cost == Decimal("0.1")
    assert client.company("example.org").hit


def test_failure_is_private(db, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    calls = []

    def handle(req):
        calls.append(1)
        return httpx.Response(400, text=SECRET)

    client = fake(db, "serper", handle)
    with pytest.raises(ProviderError) as exc:
        client.search("test")
    assert SECRET not in str(exc.value) and SECRET not in caplog.text
    monkeypatch.setenv("OPENCLAY_PRICES", '{"serper":null}')
    with pytest.raises(ProviderError, match="price"):
        client.search("test")
    assert calls == [1]


def test_adaption_has_its_own_rate(monkeypatch):
    monkeypatch.delenv("OPENCLAY_ADAPTION_REQUESTS_PER_SECOND")
    assert provider_runtime.bucket("adaption", 1).rate == 0.4
    assert provider_runtime.bucket("openai", 1).rate == 100000


def test_token_bucket(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(provider_runtime.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(
        provider_runtime.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s)
    )
    first, second = Bucket(2), Bucket(2)
    first.take()
    second.take()
    assert clock[0] == 0
    first.take()
    assert clock[0] == 0.5


def test_robots_and_page_cache(db, monkeypatch):
    calls = []

    def download(url, robots=False):
        calls.append(url)
        return Result(
            {"text": "User-agent: *\nDisallow: /private" if robots else "About us"}
        )

    monkeypatch.setattr(pages, "download", download)
    api = Providers(db)
    with pytest.raises(ProviderError, match="robots"):
        api.fetch("https://example.org/private")
    assert api.fetch("https://example.org/public").data["text"] == "About us"
    assert api.fetch("https://example.org/public#anchor").hit
    assert len(calls) == 2


def test_reject_localhost():
    with pytest.raises(ProviderError, match="public"):
        pages.download("http://127.0.0.1/")


def test_local_model_does_not_receive_cloud_secret(db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_OPENAI_BASE_URL", "http://localhost:11434/v1")

    def handle(req):
        assert "authorization" not in req.headers
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "invalid"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            },
        )

    client = fake(db, "openai", handle)
    with pytest.raises(ProviderError):
        client.chat("openai", "demo", "question")


@pytest.mark.parametrize(
    "body,reason",
    [
        (b"<html><script>render()</script></html>", "Unfetchable"),
        (b"large" * 40, "limits"),
    ],
)
def test_bounded_static_reader(monkeypatch, body, reason):
    from contextlib import nullcontext
    from io import BytesIO

    monkeypatch.setattr(pages, "LIMIT", 100)
    monkeypatch.setattr(
        pages.socket,
        "getaddrinfo",
        lambda *a, **kw: [(None, None, None, None, ("1.1.1.1", 443))],
    )

    class Pool:
        def urlopen(self, method, target, **options):
            assert not options["redirect"]
            assert options["headers"]["Host"] == "example.org"
            return pages.urllib3.HTTPResponse(
                body=BytesIO(body),
                status=200,
                preload_content=False,
                headers={"Content-Type": "text/html"},
            )

    def pool(ip, **options):
        assert ip == "1.1.1.1"
        assert options["assert_hostname"] == "example.org"
        return nullcontext(Pool())

    monkeypatch.setattr(pages.urllib3, "HTTPSConnectionPool", pool)
    with pytest.raises(ProviderError, match=reason):
        pages.download("https://example.org/path")
