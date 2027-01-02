import json
from decimal import Decimal

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select
from test_providers import fake
from test_research import imported, run

from shared.models import Evidence, ResponseCache, Workspace
from shared.provider_runtime import Result
from shared.providers import Providers


def add(client, t, **options):
    return client.post(
        f"/v1/tables/{t}/contacts",
        json={
            "name": "sales",
            "input_field": "domain",
            "role": "Head of Sales",
            **options,
        },
    )


def test_contacts_work_address_and_confidence(client, db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("OPENCLAY_PRICES", '{"hunter.contacts":0.03}')

    def respond(r):
        assert (
            r.url.params["domain"] == "example.org"
            and r.url.params["job_titles"] == "Head of Sales"
        )
        person = {
            "first_name": "Jane",
            "last_name": "Doe",
            "position": "Head of Sales",
            "confidence": 92,
            "type": "personal",
        }
        return httpx.Response(
            200,
            json={
                "data": {
                    "emails": [
                        {**person, "value": "other@elsewhere.org"},
                        {
                            **person,
                            "value": "jane@example.org",
                            "phone_number": "unused",
                        },
                    ]
                }
            },
        )

    transport = fake(db, "hunter", respond).transport
    monkeypatch.setattr(
        Providers,
        "__init__",
        lambda self, db: self.__dict__.update(db=db, transport=transport),
    )
    t = imported(client)
    created = add(client, t, limit=2)
    assert created.json()["spec"]["providers"] == ["hunter"]  # Apollo only when asked for.
    assert run(client, db, t)["done"] == 1
    fact = db.scalar(select(Evidence))
    # Hunter charges for each email it returns, also one we do not keep.
    assert fact.provider == "hunter" and fact.cost == Decimal("0.06")
    (person,) = fact.value
    assert person["email"] == "jane@example.org" and person["confidence"] == 92
    assert b"unused" not in db.scalar(select(ResponseCache.response))


def test_contacts_test_mode_and_validation(client, db, monkeypatch):
    db.get(Workspace, 1).test_mode = True
    db.commit()
    monkeypatch.delenv("OPENCLAY_PRICES", raising=False)
    for provider in ("apollo", "hunter"):
        t = imported(client)
        assert add(client, t, limit=100).status_code == 422
        assert add(client, t, role=" ").status_code == 422
        assert add(client, t, providers=[provider]).is_success
        report = run(client, db, t)
        assert report["done"] == 1 and float(report["spent"]) == 0
        row = client.get(f"/v1/tables/{t}").json()["rows"][0]
        person = next(iter(row["values"].values()))[0]
        assert person["source"] == provider and person["email"].endswith(".invalid")


def test_a_contacts_column_can_be_changed(client, db):
    db.get(Workspace, 1).test_mode = True
    db.commit()
    t = imported(client)
    made = add(client, t, providers=["apollo"]).json()
    path = f"/v1/tables/{t}/contacts/{made['id']}"
    body = {
        "name": "sales",
        "input_field": "domain",
        "role": "Head of Marketing",
        "providers": ["apollo", "hunter"],
        "limit": 3,
    }
    assert run(client, db, t)["done"] == 1

    changed = client.put(path, json=body)
    assert changed.status_code == 200, changed.text
    spec = changed.json()["spec"]
    assert (spec["role"], spec["limit"]) == ("Head of Marketing", 3)
    column = client.get(f"/v1/tables/{t}").json()["columns"][0]
    assert (column["id"], column["name"]) == (made["id"], "sales")
    # The people already found stay until the next run replaces them.
    row = client.get(f"/v1/tables/{t}").json()["rows"][0]
    assert len(row["values"][str(made["id"])]) == 1
    assert run(client, db, t)["done"] == 1

    assert client.put(path, json={**body, "name": "other"}).status_code == 422
    assert client.put(path, json={**body, "input_field": "x"}).status_code == 422
    assert client.put(path + "9", json=body).status_code == 404
    other = client.put(
        f"/v1/tables/{imported(client)}/contacts/{made['id']}", json=body
    )
    assert other.status_code == 404
    # A renamed column keeps the name its earlier results were saved under.
    columns = f"/v1/tables/{t}/columns/{made['id']}"
    assert client.patch(columns, json={"name": "people"}).is_success
    again = client.put(path, json={**body, "name": "people"}).json()
    assert again["name"] == "people" and again["spec"]["fact_key"] == "sales"

    watch = {"column_id": made["id"], "kind": "job_change"}
    plan = {
        "frequency": "weekly",
        "budget": "1",
        "cell_budget": "1",
        "signals": [watch],
    }
    assert client.put(f"/v1/tables/{t}/schedule", json=plan).is_success
    alone = {**body, "name": "people", "providers": ["hunter"]}
    refused = client.put(path, json=alone)
    assert refused.status_code == 409 and "alert" in refused.text
    fact = client.post(
        f"/v1/tables/{t}/research",
        json={"name": "staff", "prompt": "Staff?", "input_field": "domain"},
    ).json()
    wrong = f"/v1/tables/{t}/contacts/{fact['id']}"
    assert client.put(wrong, json={**body, "name": "staff"}).status_code == 422


def test_apollo_requests_business_email_only(db, monkeypatch):
    import json

    monkeypatch.setenv("OPENCLAY_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("OPENCLAY_PRICES", '{"apollo.contact":0.04}')

    def handle(request):
        data = json.loads(request.content)
        if request.url.path.endswith("api_search"):
            assert data["person_titles"] == ["Director"] and data[
                "q_organization_domains_list"
            ] == ["example.org"]
            return httpx.Response(
                200,
                json={
                    "people": [
                        {"id": "abc", "has_email": True},
                        {"id": "other", "has_email": False},
                    ]
                },
            )
        assert (
            data["id"] == "abc"
            and data["reveal_personal_emails"] is False
            and data["reveal_phone_number"] is False
        )
        return httpx.Response(
            200,
            json={
                "person": {
                    "first_name": "Alex",
                    "last_name": "Doe",
                    "title": "Director",
                    "email": "alex@example.org",
                    "email_status": "verified",
                    "personal_emails": ["unused"],
                }
            },
        )

    p = fake(db, "apollo", handle)
    assert p.people("example.org", "Director", 2).data["ids"] == ["abc"]
    result = p.work_email("abc", "example.org")
    assert (
        result.cost == Decimal("0.04")
        and result.data["contact"]["confidence"] == "verified"
    )
    assert "unused" not in str(result.data)


@pytest.mark.parametrize(
    "saved,prices,asked,likely,highest",
    [
        # Only the second service has a key.
        (("apollo",), {"hunter.contacts": 0.03, "apollo.contact": 0.02}, ["apollo"], "0.04", "0.04"),
        # Both have one, but the first has no price.
        (
            ("hunter", "apollo"),
            {"hunter.contacts": None, "apollo.contact": 0.02},
            ["apollo"],
            "0.04",
            "0.04",
        ),
        # Both can be used, and the first finds nobody.
        (
            ("hunter", "apollo"),
            {"hunter.contacts": 0.03, "apollo.contact": 0.02},
            ["hunter", "apollo"],
            "0.06",
            "0.10",
        ),
    ],
)
def test_people_come_from_the_services_that_can_be_used(
    client, db, monkeypatch, saved, prices, asked, likely, highest
):
    monkeypatch.setenv("OPENCLAY_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("OPENCLAY_PRICES", json.dumps(prices))
    for provider in saved:
        fake(db, provider, None)
    seen = []
    jane = {"name": "Jane Doe", "title": "Head of Sales", "email": "jane@example.org"}

    def hunter(self, *args):
        seen.append("hunter")
        return Result({"contacts": []}, Decimal(0))

    def people(self, *args):
        seen.append("apollo")
        return Result({"ids": ["p1"]}, Decimal(0))

    monkeypatch.setattr(Providers, "hunter_contacts", hunter)
    monkeypatch.setattr(Providers, "people", people)
    monkeypatch.setattr(
        Providers, "work_email", lambda *a: Result({"contact": jane}, Decimal("0.02"))
    )
    t = imported(client)
    assert add(client, t, providers=["hunter", "apollo"], limit=2).is_success
    estimate = client.post(f"/v1/tables/{t}/runs/estimate", json={}).json()
    assert Decimal(estimate["estimated_cost"]) == Decimal(likely) * estimate["rows"]
    assert Decimal(estimate["highest_cost"]) == Decimal(highest) * estimate["rows"]
    assert run(client, db, t)["done"] == 1
    assert seen == asked and db.scalar(select(Evidence)).provider == "apollo"


@pytest.mark.parametrize("hunter_knows", [True, False])
def test_a_saved_key_is_enough_to_find_people(client, db, monkeypatch, hunter_knows):
    """With no price set on the server, as on a new one."""
    monkeypatch.setenv("OPENCLAY_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.delenv("OPENCLAY_PRICES", raising=False)
    jane = {"first_name": "Jane", "last_name": "Doe"}
    asked = []

    def respond(request):
        asked.append(request.url.path)
        provider = "hunter" if "hunter" in request.url.host else "apollo"
        assert request.headers["x-api-key"] == provider + "-secret-key"
        if provider == "hunter":
            found = {**jane, "value": "jane@example.org", "position": "Head of Sales"}
            emails = [found] if hunter_knows else []
            return httpx.Response(200, json={"data": {"emails": emails}})
        if request.url.path.endswith("api_search"):
            return httpx.Response(200, json={"people": [{"id": "p1"}]})
        person = {**jane, "title": "Head of Sales", "email": "jane@example.org"}
        return httpx.Response(200, json={"person": person})

    transport = httpx.MockTransport(respond)
    monkeypatch.setattr(
        Providers,
        "__init__",
        lambda self, db: self.__dict__.update(db=db, transport=transport),
    )
    for provider in ("hunter", "apollo"):
        body = {"provider": provider, "key": provider + "-secret-key"}
        saved = client.post("/keys", json=body)
        assert saved.status_code == 201 and saved.json()["missing_prices"] == []
    t = imported(client)
    assert add(client, t, providers=["hunter", "apollo"]).is_success
    assert run(client, db, t)["done"] == 1
    fact = db.scalar(select(Evidence))
    assert fact.value[0]["email"] == "jane@example.org"
    if hunter_knows:
        assert asked == ["/v2/domain-search"]
        assert (fact.provider, fact.cost) == ("hunter", Decimal("0.0245"))
    else:
        assert len(asked) == 3
        assert (fact.provider, fact.cost) == ("apollo", Decimal("0.026"))


def test_people_search_without_any_key_says_which_one_is_missing(client, db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv(
        "OPENCLAY_PRICES", '{"hunter.contacts":0.03,"apollo.contact":0.02}'
    )
    t = imported(client)
    assert add(client, t, providers=["hunter", "apollo"]).is_success
    run(client, db, t)
    last = client.get(f"/tables/{t}").json()["run"]["id"]
    failures = client.get(f"/v1/runs/{last}").json()["failures"]
    assert failures == {"no_key:hunter": 1}
