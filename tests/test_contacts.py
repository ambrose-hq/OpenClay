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
    assert add(client, t, providers=["hunter"]).status_code == 201
    assert run(client, db, t)["done"] == 1
    fact = db.scalar(select(Evidence))
    assert fact.provider == "hunter" and fact.cost == Decimal("0.03")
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
