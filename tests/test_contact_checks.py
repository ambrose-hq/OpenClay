import json
import logging
from decimal import Decimal

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_contacts import add as add_contacts
from test_providers import SECRET, fake
from test_reliability import private  # noqa: F401
from test_research import add, imported, run
from test_runs import OPTIONS as LIMITS
from test_runs import sheet

from shared import provider_runtime
from shared.contact_checks import FULLENRICH, OPTIONS
from shared.memory import domain_for
from shared.models import (
    CellRun,
    CompanyFact,
    Evidence,
    Receipt,
    ResponseCache,
    Run,
    UsageCharge,
    Workspace,
)
from shared.provider_runtime import Bucket, ProviderError, Result
from shared.providers import Providers
from shared.runs import start
from shared.usage import provider_for
from worker import engine
from worker.engine import work_one

# Hunter returns two people here, so one search costs 0.03.
PRICES = {"hunter.contacts": 0.015, "reoon": 0.001, "fullenrich.mobile": 0.4}
SEARCH = "2db5ea61-1752-42cf-8ea1-ab1da060cd0a"
PEOPLE = [("Jane", "Doe"), ("Alex", "Van Dyke")]


class Services:
    """Stands in for Hunter, Reoon and FullEnrich, and records each request."""

    def __init__(self):
        self.requests = []
        self.status = "safe"
        self.search = httpx.Response(200, json={"enrichment_id": SEARCH})
        self.result = httpx.Response(
            400, json={"code": "error.enrichment.in_progress", "message": "Wait"}
        )

    def __call__(self, request):
        host = request.url.host
        name = {"api.hunter.io": "hunter", "emailverifier.reoon.com": "reoon"}.get(
            host, "submit" if request.method == "POST" else "poll"
        )
        self.requests.append((name, request))
        if name == "hunter":
            return httpx.Response(200, json={"data": {"emails": self.people()}})
        if name == "reoon":
            if isinstance(self.status, Exception):
                raise self.status
            return httpx.Response(200, json={"status": self.status})
        answer = self.search if name == "submit" else self.result
        if isinstance(answer, Exception):
            raise answer
        return answer

    def people(self):
        return [
            {
                "first_name": first,
                "last_name": last,
                "value": f"{first.lower()}@example.org",
                "position": "Head of Sales",
                "confidence": 90,
            }
            for first, last in PEOPLE
        ]

    def finish(self, numbers, status="FINISHED", credits=None):
        self.result = httpx.Response(
            200,
            json={
                "status": status,
                "cost": {"credits": 10 * len(numbers) if credits is None else credits},
                "data": [
                    {
                        "custom": {"contact": str(i)},
                        "contact_info": {
                            "most_probable_phone": {"number": numbers[i]}
                            if i in numbers
                            else None
                        },
                    }
                    for i in range(len(PEOPLE))
                ],
            },
        )

    def count(self, name):
        return sum(n == name for n, _ in self.requests)


@pytest.fixture
def services(db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("OPENCLAY_PRICES", json.dumps(PRICES))
    monkeypatch.setattr(provider_runtime, "bucket", lambda *_: Bucket(100000))
    service = Services()
    for provider in ("hunter", "reoon", "fullenrich"):
        transport = fake(db, provider, service).transport
    monkeypatch.setattr(
        Providers,
        "__init__",
        lambda self, db: self.__dict__.update(db=db, transport=transport),
    )
    return service


@pytest.fixture
def clock(monkeypatch):
    now = [1_800_000_000.0]
    monkeypatch.setattr(engine.time, "time", lambda: now[0])
    return now


def contacts(client, db, **options):
    t = imported(client)
    result = add_contacts(client, t, providers=["hunter"], limit=2, **options)
    assert result.status_code == 201, result.text
    return t, run(client, db, t)


def finish(client, db, report):
    while work_one(db):
        pass
    return client.get(f"/runs/{report['id']}").json()


def found(db):
    return db.scalar(select(Evidence).order_by(Evidence.id.desc())).value


@pytest.mark.parametrize(
    "status,value",
    [
        ("safe", "valid"),
        ("invalid", "invalid"),
        ("disabled", "invalid"),
        ("disposable", "invalid"),
        ("spamtrap", "invalid"),
        ("catch_all", "risky"),
        ("role_account", "risky"),
        ("inbox_full", "risky"),
        ("unknown", "unknown"),
    ],
)
def test_status_mapping_and_cost(db, services, status, value):
    services.status = status
    providers = Providers(db)
    result = providers.check_email("jane@example.org")
    assert result.data == {"status": value, "detail": status}
    assert result.cost == (0 if status == "unknown" else Decimal("0.001"))
    ((_, request),) = services.requests
    assert dict(request.url.params) == {
        "email": "jane@example.org",
        "mode": "power",
        "key": SECRET,
    }
    assert providers.check_email("jane@example.org").hit and len(services.requests) == 1


def test_undocumented_status_is_a_failure(db, services):
    services.status = "error"
    with pytest.raises(ProviderError):
        Providers(db).check_email("jane@example.org")


def test_keys_and_answers_are_not_logged(db, services, caplog):
    caplog.set_level(logging.DEBUG)
    services.finish({0: "+1 202-555-0101"})
    providers = Providers(db)
    providers.check_email("jane@example.org")
    providers.start_mobiles({"0": "Jane Doe"}, "example.org")
    providers.mobiles(SEARCH)
    for private in (SECRET, "jane@example.org", "202-555"):
        assert private not in caplog.text
    cached = db.scalars(select(ResponseCache.response)).all()
    assert all(SECRET.encode() not in body for body in cached)


def test_email_column(client, db, services):
    t = client.post(
        "/tables/import",
        json={
            "csv_text": "Site,Email\nexample.org, jane@example.org\nother.org,jane@\n",
            "mapping": {"Site": "domain", "Email": "email"},
            "row_key_field": "domain",
        },
    ).json()["table_id"]
    services.status = "catch_all"
    column = add(client, t, source="reoon", input_field="email", prompt="Does it work?")
    assert column.status_code == 201 and column.json()["spec"]["value_type"] == "string"
    report = run(client, db, t)
    assert report["done"] == 2 and Decimal(report["spent"]) == Decimal("0.001")
    facts = db.scalars(select(Evidence).order_by(Evidence.id)).all()
    assert [(f.value, f.provider, f.quote) for f in facts] == [
        ("risky", "reoon", "Reoon status: catch_all"),
        ("invalid", "import", "jane@"),
    ]
    assert services.count("reoon") == 1
    # An email's domain must not become a fact about that company.
    assert db.scalar(select(func.count()).select_from(CompanyFact)) == 0
    assert domain_for(column.json()["spec"], {"email": "example.org"}) is None


def test_options_off_change_nothing(client, db, services):
    t, report = contacts(client, db)
    assert report["done"] == 1 and {n for n, _ in services.requests} == {"hunter"}
    assert set(found(db)[0]) == {
        "name",
        "title",
        "email",
        "source",
        "confidence",
        "cost",
    }
    # The hash recorded before the options existed.
    example = json.loads(open("docs/examples/contacts.json").read())
    other = imported(client)
    column = client.post(
        f"/v1/tables/{other}/contacts", json=example["request"]["body"]
    ).json()
    assert column["spec"] == example["response"]["body"]["spec"]
    assert column["version"] == example["response"]["body"]["version"]
    assert "verify_emails" not in client.get(f"/v1/tables/{t}/recipe").text


def test_contact_emails_are_checked_once(client, db, services):
    db.get(Workspace, 1).monthly_cap = None
    _, report = contacts(client, db, verify_emails=True)
    assert [c["email_status"] for c in found(db)] == ["valid", "valid"]
    assert [Decimal(c["cost"]) for c in found(db)] == [
        Decimal("0.031"),
        Decimal("0.001"),
    ]
    assert Decimal(report["spent"]) == Decimal("0.032")
    receipts = dict(db.execute(select(Receipt.step, Receipt.cost)).all())
    assert receipts == {
        "hunter.contacts": Decimal("0.03"),
        "reoon.0": Decimal("0.001"),
        "reoon.1": Decimal("0.001"),
    }
    # The same people in another table come from the cache.
    _, again = contacts(client, db, verify_emails=True)
    assert Decimal(again["spent"]) == 0 and services.count("reoon") == 2


@pytest.mark.parametrize(
    "failure,cost",
    [(httpx.ReadTimeout("slow"), "0.002"), ("error", "0")],
)
def test_failed_check_keeps_the_contact(client, db, services, failure, cost):
    services.status = failure
    _, report = contacts(client, db, verify_emails=True)
    assert report["status"] == "completed" and report["done"] == 1
    assert [c["email_status"] for c in found(db)] == ["unknown", "unknown"]
    assert found(db)[0]["email"] == "jane@example.org"
    assert Decimal(report["spent"]) == Decimal("0.03") + Decimal(cost)
    assert sum(Decimal(c["cost"]) for c in found(db)) == Decimal(report["spent"])


@pytest.mark.parametrize("option", OPTIONS)
def test_missing_price_stops_before_paying(client, db, services, monkeypatch, option):
    monkeypatch.setenv(
        "OPENCLAY_PRICES", json.dumps({"hunter.contacts": 0.03, OPTIONS[option]: None})
    )
    _, report = contacts(client, db, **{option: True})
    assert report["failed"] == 1 and services.requests == []


def test_mobiles_submit_once_and_poll(client, db, services, clock):
    _, report = contacts(client, db, verify_emails=True, mobile_numbers=True)
    # The worker is free, the job waits and the full price is held.
    assert report["status"] == "running" and report["done"] == 0
    assert Decimal(report["reserved"]) == Decimal("0.832")
    assert services.count("submit") == 1 and services.count("poll") == 0
    sent = next(r for n, r in services.requests if n == "submit")
    assert sent.headers["authorization"] == "Bearer " + SECRET
    assert json.loads(sent.content)["data"][1] == {
        "first_name": "Alex",
        "last_name": "Van Dyke",
        "domain": "example.org",
        "enrich_fields": ["contact.phones"],
        "custom": {"contact": "1"},
    }
    clock[0] += 299
    assert finish(client, db, report)["done"] == 0 and services.count("poll") == 0
    clock[0] += 2
    assert finish(client, db, report)["done"] == 0 and services.count("poll") == 1
    assert finish(client, db, report)["done"] == 0 and services.count("poll") == 1
    services.finish({1: "+1 202-555-0101"})
    clock[0] += 301
    report = finish(client, db, report)
    assert report["status"] == "completed" and report["done"] == 1
    assert Decimal(report["spent"]) == Decimal("0.432")
    assert [(c["mobile"], c["mobile_status"]) for c in found(db)] == [
        (None, "not found"),
        ("+1 202-555-0101", "found"),
    ]
    assert sum(Decimal(c["cost"]) for c in found(db)) == Decimal("0.432")
    cell, fact = db.scalar(select(CellRun)), db.scalar(select(Evidence))
    assert cell.cost == fact.cost == Decimal("0.432")
    assert services.count("hunter") == services.count("submit") == 1
    assert services.count("reoon") == 2
    assert str(services.requests[-1][1].url) == f"{FULLENRICH}/{SEARCH}"


@pytest.mark.parametrize(
    "numbers,options,spent,status",
    [
        ({}, {}, "0.03", "not found"),
        ({0: "+1 202-555-0101"}, {"credits": 0}, "0.03", "found"),
        ({}, {"status": "CREDITS_INSUFFICIENT"}, "0.03", "unknown"),
    ],
)
def test_mobile_charges(client, db, services, clock, numbers, options, spent, status):
    services.finish(numbers, **options)
    _, report = contacts(client, db, mobile_numbers=True)
    clock[0] += 301
    report = finish(client, db, report)
    assert report["done"] == 1 and Decimal(report["spent"]) == Decimal(spent)
    assert found(db)[0]["mobile_status"] == status


def test_mobile_search_gives_up_after_an_hour(client, db, services, clock):
    services.result = httpx.ConnectError("down")
    _, report = contacts(client, db, mobile_numbers=True)
    for _ in range(12):
        assert report["done"] == 0
        clock[0] += 301
        report = finish(client, db, report)
    assert report["status"] == "completed" and report["done"] == 1
    assert services.count("submit") == 1 and services.count("poll") == 12
    assert {c["mobile_status"] for c in found(db)} == {"unknown"}
    # It may still be charged, so count the full price.
    assert Decimal(report["spent"]) == Decimal("0.83")


def test_lost_mobile_submission_is_never_repeated(client, db, services, clock):
    services.search = httpx.ReadTimeout("slow")
    _, report = contacts(client, db, mobile_numbers=True)
    assert report["status"] == "paused"
    (receipt,) = report["unconfirmed"]
    assert receipt["step"] == "fullenrich.mobiles"
    url = f"/runs/{report['id']}"
    assert client.post(
        url + "/resolve", json={**receipt, "outcome": "not charged"}
    ).is_success
    assert client.post(url + "/resume").is_success
    report = finish(client, db, report)
    assert report["done"] == 1 and services.count("submit") == 1
    assert found(db)[0]["mobile_status"] == "unknown"
    assert Decimal(report["spent"]) == Decimal("0.03")


def test_waiting_survives_a_restart_and_frees_the_worker(private, clock):  # noqa: F811
    calls = []

    def execute(spec, params, fields, parents, meter):
        def submit(s):
            calls.append(("submit", fields["n"]))
            return Result({"enrichment_id": fields["n"]}, Decimal(1))

        def poll(s):
            calls.append(("poll", fields["n"]))
            return Result({"value": 1}, Decimal("0.5"))

        answer = meter.call("fullenrich.mobiles", Decimal(1), submit)
        if "enrichment_id" in answer.data:
            answer = meter.collect("fullenrich.mobiles", poll)
        return answer.data["value"], "refresh"

    def step():  # A new session each time, as after a restart.
        with Session(private) as db, db.begin():
            return work_one(db, execute)

    with Session(private) as db, db.begin():
        start(db, sheet(db, 2), LIMITS | {"budget": "2"})
    assert step() and step() and not step()
    assert calls == [("submit", 0), ("submit", 1)]
    clock[0] += 301
    assert step() and step() and not step()
    assert calls[2:] == [("poll", 0), ("poll", 1)]
    with Session(private) as db:
        run = db.scalar(select(Run))
        assert run.status == "completed" and Decimal(run.checkpoint["spent"]) == 1


def test_client_usage_is_settled(client, db, services, clock):
    parent = Workspace(name="agency")
    db.add(parent)
    db.flush()
    workspace = db.get(Workspace, 1)
    workspace.parent_id, workspace.monthly_cap = parent.id, Decimal(5)
    db.flush()
    services.finish({0: "+1 202-555-0101"})
    _, report = contacts(client, db, verify_emails=True, mobile_numbers=True)
    clock[0] += 301
    assert finish(client, db, report)["done"] == 1
    charges = db.execute(
        select(UsageCharge.provider, func.sum(UsageCharge.amount))
        .where(~UsageCharge.pending)
        .group_by(UsageCharge.provider)
    ).all()
    assert dict(charges) == {
        "hunter": Decimal("0.03"),
        "reoon": Decimal("0.002"),
        "fullenrich": Decimal("0.4"),
    }


def test_test_mode_needs_no_network(client, db, services, monkeypatch):
    monkeypatch.delenv("OPENCLAY_PRICES")
    db.get(Workspace, 1).test_mode = True
    db.commit()
    t, report = contacts(client, db, verify_emails=True, mobile_numbers=True)
    add(client, t, name="works", source="reoon", input_field="domain")
    assert report["done"] == 1 and Decimal(report["spent"]) == 0
    (person,) = found(db)
    assert person["email_status"] in {"valid", "invalid", "risky", "unknown"}
    assert person["mobile"].startswith("+1 202-555-01")
    assert services.requests == []


def test_preview_estimates_and_refresh(client, db, services):
    def preview(**options):
        t = imported(client)
        add_contacts(client, t, providers=["hunter"], limit=2, **options)
        client.post(
            f"/tables/{t}/reasoning",
            json={"name": "fit", "formula": "sales != 'none'"},
        )
        result = client.post(
            f"/tables/{t}/simulate",
            json={
                "name": "draft",
                "target_count": 1,
                "criterion": {"name": "fit", "formula": "sales != 'none'"},
            },
        )
        assert result.is_success, result.text
        return result.json()

    for options, cost in [
        ({}, "0.03"),
        ({"verify_emails": True}, "0.032"),
        ({"mobile_numbers": True}, "0.83"),
        ({"verify_emails": True, "mobile_numbers": True}, "0.832"),
    ]:
        draft = preview(**options)
        summary = draft["summary"]
        research = next(o for o in summary["options"] if o["kind"] == "research")
        assert Decimal(summary["refresh_estimate"]) == Decimal(cost)
        assert Decimal(research["cost"]) == Decimal(cost)
        assert services.count("submit") == 0
        result = client.post(f"/scenarios/{draft['id']}/refresh", json={"budget": 2})
        if "mobile_numbers" in options:
            assert result.status_code == 409 and "Run sales" in result.json()["detail"]
    assert services.count("reoon") == 2


def test_recipes_carry_the_options(client, db):
    t = imported(client)
    add_contacts(client, t, verify_emails=True, mobile_numbers=True)
    text = client.get(f"/v1/tables/{t}/recipe").text
    other = imported(client)
    assert client.post(
        f"/v1/tables/{other}/recipe", json={"yaml_text": text}
    ).is_success
    assert client.get(f"/v1/tables/{other}/recipe").text == text
    assert "verify_emails: true" in text and "mobile_numbers: true" in text


def test_names_in_usage_and_limits():
    assert provider_for("reoon", "openai") == provider_for("reoon.3", None) == "reoon"
    assert provider_for("fullenrich.mobiles", None) == "fullenrich"
    assert provider_runtime.bucket("fullenrich", 1).rate == 0.9
