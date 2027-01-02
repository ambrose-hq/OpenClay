import logging
from decimal import Decimal

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select
from test_providers import SECRET, fake
from test_research import imported, run

from shared.models import Evidence, Receipt, Workspace
from shared.provider_runtime import Result
from shared.providers import Providers


@pytest.fixture(autouse=True)
def config(monkeypatch):
    monkeypatch.setenv("OPENCLAY_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("OPENCLAY_PRICES", '{"apollo":0.03,"hunter":0.02,"pdl":0.05}')


def column(client, t, **args):
    return client.post(
        f"/v1/tables/{t}/research",
        json={
            "name": "employees",
            "prompt": "Employee count",
            "input_field": "domain",
            **args,
        },
    )


@pytest.mark.parametrize(
    "provider,data",
    [
        ("apollo", {"organization": {"estimated_num_employees": 43}}),
        ("hunter", {"data": {"metrics": {"employeesCount": 43}}}),
    ],
)
def test_enrichment_cache_and_secret(db, provider, data, caplog):
    caplog.set_level(logging.INFO)
    seen = []

    def request(r):
        assert (
            r.headers["x-api-key"] == SECRET and r.url.params["domain"] == "example.org"
        )
        assert r.method == "GET" and SECRET not in str(r.url)
        seen.append(r)
        return httpx.Response(200, json=data)

    p = fake(db, provider, request)
    answer = p.enrich(provider, "www.example.org")
    assert answer.data["employee_count"] == 43 and answer.cost > 0
    assert p.enrich(provider, "example.org").hit
    assert len(seen) == 1 and SECRET not in caplog.text


def test_first_typed_result_wins_and_all_attempts_count(client, db, monkeypatch):
    seen = []

    def answer(self, provider, domain):
        seen.append(provider)
        return Result(
            {"match": True, "employee_count": None if provider == "apollo" else 0},
            Decimal("0.01"),
        )

    monkeypatch.setattr(Providers, "enrich", answer)
    monkeypatch.setattr(Providers, "company", lambda *_: pytest.fail("past winner"))
    t = imported(client)
    assert column(client, t, waterfall=["apollo", "hunter", "pdl"]).is_success
    report = run(client, db, t)
    assert seen == ["apollo", "hunter"] and report["done"] == 1
    assert set(db.scalars(select(Receipt.step))) == {"apollo", "hunter"}
    fact = db.scalar(select(Evidence))
    assert (
        fact.provider == "hunter" and fact.value == 0 and fact.cost == Decimal("0.02")
    )


def test_waterfall_validation_and_synthetic_mode(client, db, monkeypatch):
    t = imported(client)
    for providers in ([], ["hunter", "hunter"], ["other"]):
        assert column(client, t, waterfall=providers).status_code == 422
    db.get(Workspace, 1).test_mode = True
    db.commit()
    monkeypatch.delenv("OPENCLAY_PRICES")
    assert column(client, t, waterfall=["hunter", "apollo"]).is_success
    result = run(client, db, t)
    assert result["done"] == 1 and Decimal(result["spent"]) == 0
    assert db.scalar(select(Evidence.provider)) == "test:hunter"


def test_waterfall_skips_providers_without_a_key_or_price(client, db, monkeypatch):
    seen = []

    def answer(self, provider, domain):
        seen.append(provider)
        return Result({"match": True, "employee_count": 7}, Decimal("0.01"))

    monkeypatch.setattr(Providers, "enrich", answer)
    monkeypatch.setattr(Providers, "company", lambda s, d: answer(s, "pdl", d))
    monkeypatch.setenv("OPENCLAY_PRICES", '{"apollo":0.03,"pdl":0.05,"hunter":null}')
    fake(db, "hunter", None)  # A saved key, but no price.
    fake(db, "pdl", None)
    t = imported(client)
    assert column(client, t, waterfall=["apollo", "hunter", "pdl"]).is_success
    assert run(client, db, t)["done"] == 1
    assert seen == ["pdl"]


@pytest.mark.parametrize(
    "saved,likely,highest", [((), "0.001", "0.001"), (("pdl",), "0.05", "0.051")]
)
def test_the_estimate_follows_the_run(client, db, monkeypatch, saved, likely, highest):
    from datetime import UTC, datetime

    from shared.models import ResponseCache

    monkeypatch.setenv("OPENCLAY_PRICES", '{"pdl":0.05,"serper":0.001}')
    db.add(
        ResponseCache(
            model="demo",
            request_hash="a" * 64,
            provider="openai",
            cost=Decimal(0),
            response=b"",
            ttl_seconds=60,
            fetched_at=datetime.now(UTC),
        )
    )
    for provider in ("serper", *saved):
        fake(db, provider, None)
    t = imported(client)
    assert column(client, t, waterfall=["pdl", "web"], model="demo").is_success
    estimate = client.post(f"/v1/tables/{t}/runs/estimate", json={}).json()
    # The run stops at the first service that answers. The rest may never be needed.
    assert Decimal(estimate["estimated_cost"]) == Decimal(likely) * estimate["rows"]
    assert Decimal(estimate["highest_cost"]) == Decimal(highest) * estimate["rows"]
