from decimal import Decimal

import httpx
from cryptography.fernet import Fernet
from sqlalchemy import select
from test_providers import fake
from test_research import imported, run

from shared.models import Evidence, ResponseCache, Workspace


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
    from shared.providers import Providers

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
