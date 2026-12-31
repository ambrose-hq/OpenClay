import json
from datetime import datetime, timedelta
from decimal import Decimal

import httpx
from cryptography.fernet import Fernet
from test_contacts import add
from test_providers import fake
from test_research import imported, run
from test_schedule import OPTIONS

from shared.models import Event, Run
from shared.provider_runtime import Result
from shared.providers import Providers
from worker.engine import work_one
from worker.schedule import tick


def test_uses_named_contact_and_only_shares_role_changes(client, db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv(
        "OPENCLAY_PRICES", '{"hunter.contacts":0.01,"apollo.contact":0.04}'
    )

    def discover(self, domain, role, limit):
        return Result(
            {
                "contacts": [
                    {
                        "name": "Jane Doe",
                        "title": "Director",
                        "source": "hunter",
                        "email": "jane@example.org",
                        "mobile": "unlisted",
                    }
                ]
            },
            Decimal("0.01"),
        )

    monkeypatch.setattr(Providers, "hunter_contacts", discover)
    calls = []

    def lookup(request):
        data = json.loads(request.content)
        calls.append(data)
        assert not data["reveal_phone_number"] and not data["reveal_personal_emails"]
        if len(calls) <= 2:
            assert data["name"] == "Jane Doe" and data["domain"] == "example.org"
        else:
            assert data["id"] == "p123"
        org = "example.org" if len(calls) <= 2 else "new.org"
        return httpx.Response(
            200,
            json={
                "person": {
                    "name": "Someone Else" if len(calls) == 1 else "Jane Doe",
                    "id": "p123",
                    "title": "VP",
                    "email": "private@elsewhere.org",
                    "organization": {"id": "o", "primary_domain": org},
                    "employment_history": [
                        {
                            "organization_id": "o",
                            "title": "VP",
                            "current": True,
                            "start_date": "2026-05-04",
                        }
                    ]
                    if len(calls) == 2
                    else [],
                }
            },
        )

    fake(db, "hunter", None)
    transport = fake(db, "apollo", lookup).transport
    monkeypatch.setattr(
        Providers,
        "__init__",
        lambda self, db: self.__dict__.update(db=db, transport=transport),
    )
    t = imported(client)
    root = f"/v1/tables/{t}"
    col = add(client, t, providers=["hunter", "apollo"]).json()["id"]
    assert run(client, db, t)["done"] == 1
    saved = client.put(
        root + "/schedule",
        json={**OPTIONS, "signals": [{"kind": "job_change", "column_id": col}]},
    )
    assert saved.is_success, saved.text
    due = datetime.fromisoformat(saved.json()["next_run"])
    for day, expected in enumerate([0, 1, 2, 2]):
        assert tick(db, due + timedelta(days=day, seconds=1))
        assert work_one(db)
        db.commit()
        alerts = client.get(root + "/alerts?signal=job_change")
        assert len(alerts.json()) == expected, (alerts.text, calls)
        assert "email" not in alerts.text and "mobile" not in alerts.text
    move, promotion = alerts.json()
    assert (
        promotion["event_date"] == "2026-05-04"
        and promotion["old"]["title"] == "Director"
    )
    assert move["old"]["company"] == "example.org" and move["new"] == {
        "name": "Jane Doe",
        "title": "VP",
        "company": "new.org",
    }
    assert move["event_date"] is None and move["source"]["url"].startswith("https://")
    assert "Jane" not in str(db.get(Event, move["id"]).payload)
    assert "jane@example.org" not in client.get(root).text
    assert Decimal(str(db.get(Run, move["run_id"]).checkpoint["spent"])) == Decimal(
        "0.04"
    )


def test_job_watch_requires_apollo_contacts(client):
    t = imported(client)
    col = add(client, t, providers=["hunter"]).json()["id"]
    result = client.put(
        f"/v1/tables/{t}/schedule",
        json={**OPTIONS, "signals": [{"kind": "job_change", "column_id": col}]},
    )
    assert result.status_code == 422


def test_job_changes_stay_inside_cell_budget(client, db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_PRICES", '{"apollo.contact":0.04}')
    monkeypatch.setattr(Providers, "people", lambda *args: Result({"ids": ["1", "2"]}))

    def contact(self, pid, domain):
        return Result(
            {
                "contact": {
                    "name": "Person " + pid,
                    "email": pid + "@example.org",
                    "title": "Director",
                    "source": "apollo",
                }
            },
            Decimal("0.04"),
        )

    monkeypatch.setattr(Providers, "work_email", contact)
    calls = []

    def employment(self, name, domain, pid):
        calls.append(name)
        return Result(
            {"job": {"name": name, "title": "VP", "company": domain}}, Decimal("0.04")
        )

    monkeypatch.setattr(Providers, "employment", employment)
    t = imported(client)
    col = add(client, t, providers=["apollo"], limit=2).json()["id"]
    assert run(client, db, t)["done"] == 1
    root = f"/v1/tables/{t}"
    saved = client.put(
        root + "/schedule",
        json={
            **OPTIONS,
            "cell_budget": "0.05",
            "signals": [{"kind": "job_change", "column_id": col}],
        },
    )
    due = datetime.fromisoformat(saved.json()["next_run"])
    assert tick(db, due + timedelta(seconds=1)) and work_one(db)
    db.commit()
    assert calls == ["Person 1"]
    assert client.get(root + "/alerts").json() == []
