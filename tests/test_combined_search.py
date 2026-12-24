from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select
from test_providers import SECRET, fake, settings  # noqa: F401
from test_research import add, imported, run

from shared import providers as module
from shared.models import Evidence, Receipt
from shared.provider_runtime import Disallowed, ProviderError, Result
from shared.providers import Providers, hidden
from worker.research import excerpt, merge

PRICES = (
    '{"serper":0.001,"youcom":0.005,"youcom.page":0.001,'
    '"openai/demo/input":1,"openai/demo/output":1}'
)


def test_hidden_links():
    for link in (
        "https://www.google.com/goto?url=a",
        "https://google.de/goto?url=a",
        "/goto?url=a",
    ):
        assert hidden(link)
    for link in ("https://example.org/goto?x=1", "https://www.google.com/about"):
        assert not hidden(link)


def test_merge_prefers_agreement_and_own_site():
    pages = merge(
        {
            "serper": [
                {"url": "https://a.com/1"},
                {"url": "https://both.com/x/"},
                {"url": "https://a.com/2"},
                {"url": "https://a.com/3"},
            ],
            "youcom": [
                {"url": "https://www.clay.com/dossier/acme"},
                {"url": "https://www.both.com/x"},
                {"url": "https://acme.com/about"},
            ],
        },
        "acme.com",
    )
    urls = [p["url"] for p in pages]
    assert set(urls[:2]) == {"https://both.com/x/", "https://acme.com/about"}
    assert urls[-1] == "https://a.com/3"
    assert not any("clay.com" in u for u in urls)
    own = merge({"serper": [{"url": "https://clay.com/about"}]}, "clay.com")
    assert [p["url"] for p in own] == ["https://clay.com/about"]


def test_excerpt_finds_the_answer_deep_in_a_page():
    text = "Intro\n" + "filler words here\n" * 2000 + "We have 430 employees.\n" + "x\n" * 900
    short = excerpt(text, "How many employees does the company have?")
    assert "We have 430 employees." in short and len(short) <= 6100
    assert excerpt("short", "anything") == "short"


def test_youcom_search_and_page(db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_PRICES", PRICES)
    seen = []

    def handle(req):
        seen.append(req.url.path)
        assert req.headers["x-api-key"] == SECRET
        if req.url.path == "/v1/search":
            return httpx.Response(
                200,
                json={"results": {"web": [{"url": "https://a.org", "snippets": ["hi"]}]}},
            )
        return httpx.Response(200, json=[{"url": "https://a.org", "markdown": "Text"}])

    client = fake(db, "youcom", handle)
    found = client.search_youcom("a")
    assert found.data["results"][0]["url"] == "https://a.org"
    assert found.cost == Decimal("0.005")

    def blocked(*_):
        raise ProviderError("Page unavailable")

    monkeypatch.setattr(module, "fetch_page", blocked)
    with pytest.raises(ProviderError):
        client.fetch("http://127.0.0.1/admin")
    assert seen == ["/v1/search"]  # A private address never leaves our server.
    monkeypatch.setattr(module, "public_address", lambda _: None)
    page = client.fetch("https://a.org")
    assert page.data["text"] == "Text" and page.cost == Decimal("0.001")

    def refused(*_):
        raise Disallowed("Disallowed by robots.txt")

    monkeypatch.setattr(module, "fetch_page", refused)
    with pytest.raises(Disallowed):
        client.fetch("https://a.org/private")
    assert seen == ["/v1/search", "/v1/contents"]


def patch(monkeypatch, answers, *, serper=None, youcom=None):
    monkeypatch.setenv("OPENCLAY_PRICES", PRICES)
    opened = []

    def search(name, urls):
        def call(self, query):
            if urls is None:
                raise ProviderError("Down")
            return Result({"results": [{"url": u} for u in urls]}, Decimal("0.001"))

        monkeypatch.setattr(Providers, name, call)

    search("search", serper)
    search("search_youcom", youcom)
    monkeypatch.setattr(
        Providers,
        "fetch",
        lambda s, url: opened.append(url) or Result({"text": "We have 430 staff."}),
    )
    replies = iter(answers)
    monkeypatch.setattr(Providers, "chat", lambda *_: Result({"json": next(replies)}))
    return opened


GOOD = {"value": 430, "source_url": "x", "quote": "430 staff"}
BLANK = {"value": None, "source_url": None, "quote": None}


@pytest.mark.parametrize(
    ("keys", "expected"),
    [
        (["serper"], "0.021"),
        (["serper", "youcom"], "0.026"),
        (["youcom"], "0.025"),
    ],
)
def test_run_and_preview_count_configured_search_keys(
    client, db, monkeypatch, keys, expected
):
    from datetime import UTC, datetime

    from shared.models import ResponseCache

    monkeypatch.setenv("OPENCLAY_PRICES", PRICES)
    t = imported(client)
    assert add(client, t, model="demo").is_success
    criterion = {"name": "fit", "formula": "employees >= 200"}
    assert client.post(f"/tables/{t}/reasoning", json=criterion).is_success
    db.add(
        ResponseCache(
            model="demo",
            request_hash="a" * 64,
            provider="openai",
            cost=Decimal("0.02"),
            response=b"",
            ttl_seconds=60,
            fetched_at=datetime.now(UTC),
        )
    )
    for key in keys:
        fake(db, key, None)
    db.commit()
    base = f"/v1/tables/{t}"
    estimate = client.post(base + "/runs/estimate", json={}).json()
    preview = client.post(
        base + "/simulate", json={"name": "draft", "criterion": criterion}
    ).json()
    assert Decimal(estimate["estimated_cost"]) == Decimal(expected)
    assert Decimal(preview["summary"]["refresh_estimate"]) == Decimal(expected)


def test_second_look_and_provider(client, db, monkeypatch):
    urls = [f"https://s{i}.com/" for i in range(5)]
    opened = patch(monkeypatch, [BLANK, GOOD], serper=None, youcom=urls)
    t = imported(client)
    add(client, t, model="demo")
    assert run(client, db, t)["done"] == 1
    assert opened == ["https://example.org/"] + urls
    fact = db.scalar(select(Evidence).filter_by(table_id=t))
    assert fact.provider == "youcom" and fact.source_url == urls[3]
    assert {"search", "search-youcom", "chat", "chat-2"} <= set(
        db.scalars(select(Receipt.step))
    )


def test_blank_after_two_looks(client, db, monkeypatch):
    urls = [f"https://s{i}.com/" for i in range(9)]
    opened = patch(monkeypatch, [BLANK, BLANK], serper=urls, youcom=None)
    t = imported(client)
    add(client, t, model="demo")
    assert run(client, db, t)["unsupported"] == 1 and len(opened) == 7


def test_both_searches_down_is_a_failure(client, db, monkeypatch):
    patch(monkeypatch, [], serper=None, youcom=None)
    t = imported(client)
    add(client, t, model="demo")
    assert run(client, db, t)["failed"] == 1
