import json
import logging
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select
from test_partners import auth, create, partner  # noqa: F401
from test_providers import settings  # noqa: F401
from test_reasoning import setup
from test_research import add, imported, run
from test_scenarios import preview

from shared import page_readers, pages
from shared.credentials import READERS, seal
from shared.models import CellRun, Evidence, ProviderKey, Receipt, ResponseCache, Run
from shared.provider_runtime import Disallowed, ProviderError, Result
from shared.providers import Providers
from shared.usage import provider_for

PRICES = {
    "serper": 0.001,
    "youcom": 0.005,
    "youcom.page": 0.001,
    "firecrawl.page": 0.002,
    "zenrows.page": 0.003,
    "openai/demo/input": 1,
    "openai/demo/output": 1,
}
HOSTS = {
    "ydc-index.io": "youcom",
    "api.firecrawl.dev": "firecrawl",
    "api.zenrows.com": "zenrows",
}
PAGE = "https://news.org/story"
TEXT = "We have 430 staff."
READ = {
    "youcom": httpx.Response(200, json=[{"markdown": TEXT}]),
    "firecrawl": httpx.Response(
        200,
        json={
            "success": True,
            "data": {"markdown": TEXT, "metadata": {"statusCode": 200}},
        },
    ),
    "zenrows": httpx.Response(
        200, json={"content": TEXT, "encoding": "utf8", "credits": 5}
    ),
}
EMPTY = httpx.Response(200, json=[{"markdown": ""}])
DOWN = httpx.Response(500)


def key(name):
    return f"secret-key-of-{name}"


def crawled(status, text=TEXT):
    page = {"markdown": text, "metadata": {"statusCode": status}}
    return httpx.Response(200, json={"success": True, "data": page})


@pytest.fixture
def web(db, monkeypatch, settings):  # noqa: F811
    """Our own reader fails on every page. Each service answers from `replies`."""

    class Web:
        def __init__(self):
            self.replies = dict(READ)
            self.calls, self.sent = [], []
            self.robots = ""

        def save(self, *names):
            for name in names:
                db.add(ProviderKey(provider=name, ciphertext=seal(name, key(name))))
            db.flush()

        def prices(self, **changes):
            monkeypatch.setenv("OPENCLAY_PRICES", json.dumps({**PRICES, **changes}))

        def handle(self, req):
            if req.url.host == "google.serper.dev":
                return httpx.Response(200, json={"organic": [{"link": PAGE}]})
            if req.url.host == "api.openai.com":
                answer = {"value": 430, "source_url": PAGE, "quote": "430 staff"}
                return httpx.Response(
                    200,
                    json={
                        "choices": [{"message": {"content": json.dumps(answer)}}],
                        "usage": {"prompt_tokens": 0, "completion_tokens": 0},
                    },
                )
            if req.url.path == "/v1/search":
                return httpx.Response(200, json={"results": {}})
            name = HOSTS[req.url.host]
            self.calls.append(name)
            self.sent.append(req)
            reply = self.replies[name]
            if isinstance(reply, Exception):
                raise reply
            return reply

    fake = Web()
    fake.prices()

    def download(url, robots=False):
        if robots:
            return Result({"text": fake.robots})
        raise ProviderError("Page unavailable")

    def connect(self, session, *, transport=None):
        self.db = session
        self.transport = httpx.MockTransport(fake.handle)

    monkeypatch.setattr(pages, "download", download)
    monkeypatch.setattr(Providers, "__init__", connect)
    monkeypatch.setattr(
        pages.socket,
        "getaddrinfo",
        lambda *a, **k: [(None, None, None, None, ("1.1.1.1", 443))],
    )
    return fake


def research(client, db, table=None):
    if table is None:
        table = imported(client)
        assert add(client, table, model="demo").is_success
    result = run(client, db, table)
    costs = {r.step: r.cost for r in db.scalars(select(Receipt)) if "page" in r.step}
    return result, costs


def test_stops_at_the_first_service_that_reads_the_page(client, db, web):
    web.save("serper", "openai", "youcom", *READERS)
    result, costs = research(client, db)
    assert result["done"] == 1
    assert web.calls == ["youcom", "youcom"]  # The company's own site, then the page.
    assert costs == {"page-home": Decimal("0.001"), "page-0": Decimal("0.001")}


def test_order_and_exact_cost(client, db, web):
    web.save("serper", "openai", "youcom", *READERS)
    web.replies["youcom"] = EMPTY  # Charged.
    web.replies["firecrawl"] = crawled(403)  # Free.
    result, costs = research(client, db)
    assert result["done"] == 1
    assert web.calls == ["youcom", "firecrawl", "zenrows"] * 2
    for page in ("page-home", "page-0"):
        assert costs[page] == Decimal("0.001")
        assert costs[page + "-firecrawl"] == 0
        assert costs[page + "-zenrows"] == Decimal("0.003")
    spent = Decimal("0.014")  # Two searches, then two pages at 0.004.
    fact = db.scalar(select(Evidence))
    assert fact.cost == db.scalar(select(CellRun.cost)) == spent
    assert fact.source_url == PAGE and fact.provider == "serper"
    assert Decimal(db.scalar(select(Run)).checkpoint["spent"]) == spent


def test_a_run_works_with_no_prices_set(client, db, web, monkeypatch):
    monkeypatch.setenv("OPENCLAY_PRICES", "{}")
    web.save("serper", "openai", "youcom")
    table = imported(client)
    assert add(client, table).is_success
    result, _ = research(client, db, table)
    assert result["done"] == 1
    # Serper 0.001, You.com 0.005, then two pages at 0.001. The model used no tokens.
    assert Decimal(result["spent"]) == Decimal("0.008")


@pytest.mark.parametrize("saved", [(), ("youcom",)])
def test_nothing_changes_without_the_new_keys(client, db, web, saved):
    web.save("serper", "openai", *saved)
    web.replies["youcom"] = EMPTY
    result, costs = research(client, db)
    assert result["unsupported"] == 1
    assert web.calls == ["youcom"] * 2 * len(saved)
    paid = Decimal("0.001") * len(saved)
    assert costs == {"page-home": paid, "page-0": paid}


@pytest.mark.parametrize("missing", ["key", "price"])
@pytest.mark.parametrize("reader", READERS)
def test_one_service_without_a_key_or_price(client, db, web, reader, missing):
    other = next(r for r in READERS if r != reader)
    web.save("serper", "openai", other, *([reader] if missing == "price" else []))
    if missing == "price":
        web.prices(**{reader + ".page": None})
    result, costs = research(client, db)
    assert result["done"] == 1 and web.calls == [other] * 2
    assert set(costs) == {"page-home", "page-0", f"page-home-{other}", f"page-0-{other}"}


def test_robots_are_never_bypassed(client, db, web):
    web.save("serper", "openai", "youcom", *READERS)
    web.robots = "User-agent: *\nDisallow: /"
    result, costs = research(client, db)
    assert result["unsupported"] == 1 and web.calls == []
    assert costs == {"page-home": 0, "page-0": 0}


def test_robots_refusal_survives_a_restart(db, web, client):
    from shared.models import Job
    from worker.engine import Meter

    web.save("serper", "openai", *READERS)
    web.robots = "User-agent: *\nDisallow: /"
    research(client, db)
    job = db.scalar(select(Job))
    meter = Meter(db, db.get(Run, job.run_id), job)
    with pytest.raises(Disallowed):
        meter.call("page-0", Decimal(0), lambda s: pytest.fail("Already answered"))


@pytest.mark.parametrize("reader", READERS)
@pytest.mark.parametrize(
    "url,address",
    [
        ("http://127.0.0.1/", "127.0.0.1"),
        ("https://intranet.org/", "10.0.0.5"),
        ("https://user:pass@example.org/", "1.1.1.1"),
        ("https://example.org:8443/", "1.1.1.1"),
        ("ftp://example.org/", "1.1.1.1"),
    ],
)
def test_private_addresses_are_never_sent(db, web, monkeypatch, reader, url, address):
    web.save(reader)
    monkeypatch.setattr(
        pages.socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", (address, 443))]
    )
    with pytest.raises(ProviderError) as error:
        Providers(db).read_with(reader, url)
    assert error.value.cost == 0 and web.calls == []


@pytest.mark.parametrize(
    "reader,reply,cost",
    [
        ("firecrawl", crawled(404), "0.002"),
        ("firecrawl", crawled(200, " "), "0.002"),
        ("firecrawl", crawled(401), "0"),
        ("firecrawl", crawled(429), "0"),
        ("firecrawl", httpx.Response(408), "0"),
        ("firecrawl", httpx.Response(200, json={"success": False}), "0"),
        ("firecrawl", httpx.ReadTimeout("slow"), "0.002"),
        ("zenrows", httpx.Response(404), "0.003"),
        ("zenrows", httpx.Response(410), "0.003"),
        ("zenrows", httpx.Response(422), "0"),
        ("zenrows", httpx.Response(200, text="not json"), "0.003"),
        (
            "zenrows",
            httpx.Response(200, json={"content": "JVBERi0=", "encoding": "base64"}),
            "0.003",
        ),
        ("zenrows", httpx.ReadTimeout("slow"), "0.003"),
    ],
)
def test_failures_cost_what_each_service_documents(db, web, reader, reply, cost):
    web.save(reader)
    web.replies[reader] = reply
    with pytest.raises(ProviderError) as error:
        Providers(db).read_with(reader, PAGE)
    assert error.value.cost == Decimal(cost)


def test_a_lost_response_does_not_pause_the_run(client, db, web):
    web.save("serper", "openai", *READERS)
    web.replies["firecrawl"] = httpx.ReadTimeout("slow")
    result, costs = research(client, db)
    assert result["status"] == "completed" and result["done"] == 1
    assert costs["page-0-firecrawl"] == Decimal("0.002")
    assert costs["page-0-zenrows"] == Decimal("0.003")


def test_backups_leave_enough_budget_for_the_answer(client, db, web):
    web.save("serper", "openai", *READERS)
    # The answer may need 0.024 of the 1 USD cell budget.
    web.prices(**{"firecrawl.page": 0.98, "zenrows.page": 0.4})
    result, costs = research(client, db)
    assert result["done"] == 1 and web.calls == ["zenrows"] * 2
    assert "page-0-firecrawl" not in costs


def test_only_ordinary_reading_is_requested(db, web):
    web.save(*READERS)
    client = Providers(db)
    for reader in READERS:
        page = client.read_with(reader, PAGE)
        assert page.data == {"text": TEXT}
        assert client.read_with(reader, PAGE).hit
    crawl, zen = web.sent
    assert crawl.headers["authorization"] == "Bearer " + key("firecrawl")
    body = json.loads(crawl.content)
    assert body["url"] == PAGE and body["proxy"] == "basic" and body["parsers"] == []
    assert dict(zen.url.params) == {
        "url": PAGE,
        "js_render": "true",
        "premium_proxy": "false",
        "response_type": "markdown",
        "include": "credits",
        "apikey": key("zenrows"),
    }


@pytest.mark.parametrize(
    "url",
    [
        "https://example.org/report.PDF",
        "https://uk.linkedin.com/company/acme",
        "https://x.com/acme",
    ],
)
def test_firecrawl_skips_pages_with_another_price(db, web, url):
    web.save("firecrawl")
    with pytest.raises(ProviderError, match="ordinary"):
        Providers(db).read_with("firecrawl", url)
    assert web.calls == []


def test_keys_are_never_logged_or_stored(db, web, caplog):
    caplog.set_level(logging.DEBUG)
    web.save(*READERS)
    client = Providers(db)
    for reader in READERS:
        client.read_with(reader, PAGE)
        for reply in (DOWN, httpx.ReadTimeout(key(reader)), httpx.Response(404)):
            web.replies[reader] = reply
            with pytest.raises(ProviderError) as error:
                client.read_with(reader, PAGE + "/2")
            assert key(reader) not in str(error.value)
        assert key(reader) not in caplog.text
        web.replies[reader] = crawled(200, key(reader))
        if reader == "zenrows":
            web.replies[reader] = httpx.Response(
                200, json={"content": key(reader), "encoding": "utf8"}
            )
        with pytest.raises(ProviderError, match="Unsafe"):
            client.read_with(reader, PAGE + "/3")
    for entry in db.scalars(select(ResponseCache)):
        assert b"secret-key" not in entry.response
    assert "api.firecrawl.dev" in caplog.text  # Other requests are still logged.
    assert page_readers.ZENROWS not in caplog.text


def test_usage_names_the_service_that_was_paid(client, db, web, partner):  # noqa: F811
    web.prices()
    customer = create(client, cap="5")
    client.headers.update(auth(customer["token"]))
    for name in ("serper", "openai", "youcom", *READERS):
        body = {"provider": name, "key": key(name)}
        assert client.post("/keys", json=body).is_success
    web.replies["youcom"] = EMPTY
    web.replies["firecrawl"] = crawled(404)
    assert research(client, db)[0]["done"] == 1
    path = f"/v1/clients/{customer['id']}/usage"
    report = client.get(path, headers=partner).json()
    spent = {i["provider"]: Decimal(i["spent"]) for i in report["items"]}
    assert spent == {
        "serper": Decimal("0.001"),
        "youcom": Decimal("0.007"),  # One search and two pages.
        "firecrawl": Decimal("0.004"),
        "zenrows": Decimal("0.006"),
        "openai": 0,
    }
    assert Decimal(report["reserved"]) == 0


def test_usage_step_names():
    assert provider_for("page-3", "openai") == "youcom"
    assert provider_for("page-home", "openai") == "youcom"
    assert provider_for("page-3-firecrawl", "openai") == "firecrawl"
    assert provider_for("page-home-zenrows", "openai") == "zenrows"


def refreshed(client, budget="1"):
    table, column, *_ = setup(client)
    body = {
        "name": "employees",
        "input_field": "domain",
        "source": "web",
        "prompt": "How many employees?",
        "model": "demo",
    }
    path = f"/tables/{table}/columns/{column['id']}"
    assert client.put(path, json=body).is_success
    draft = preview(client, table)
    result = client.post(f"/scenarios/{draft['id']}/refresh", json={"budget": budget})
    assert result.is_success, result.text
    return result.json(), table


def test_preview_counts_failed_and_successful_reads(client, db, web):
    web.save("serper", "openai", "youcom", *READERS)
    web.replies["youcom"] = EMPTY
    web.replies["firecrawl"] = crawled(404)
    report, table = refreshed(client)
    assert report["rows"][0]["facts"] == {"employees": 430}
    assert web.calls == ["youcom", "firecrawl", "zenrows"] * 2
    # Two searches at 0.006, then both pages at 0.001 + 0.002 + 0.003.
    assert Decimal(report["summary"]["refresh_cost"]) == Decimal("0.018")
    row = db.scalar(select(Evidence).filter_by(table_id=table))
    assert row.cost == Decimal("0.018")


def test_preview_estimate_includes_services_in_use(client, db, web):
    web.save("serper", "openai", *READERS)
    web.replies["firecrawl"] = DOWN
    _, table = refreshed(client)
    fresh = {
        "name": "300",
        "criterion": {"name": "fit", "formula": "employees >= 300"},
        "max_age_days": 0,  # Without company memory, which would make this free.
    }
    draft = client.post(f"/tables/{table}/simulate", json=fresh).json()
    estimate = Decimal(draft["summary"]["refresh_estimate"])
    # Search and answer, plus the average ZenRows page. Firecrawl never read one.
    assert estimate == Decimal("0.004")


def test_preview_respects_robots(client, db, web):
    web.save("serper", "openai", "youcom", *READERS)
    web.robots = "User-agent: *\nDisallow: /"
    report, _ = refreshed(client)
    summary = report["summary"]
    assert (summary["refresh"], summary["unanswered"]) == (0, 1) and web.calls == []
