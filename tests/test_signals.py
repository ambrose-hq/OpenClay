from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from test_partners import auth, create, partner  # noqa: F401
from test_research import add, imported, run
from test_schedule import OPTIONS
from test_workspaces import account

from shared.models import Event, Integration, SlackDelivery, Webhook, WebhookDelivery
from shared.provider_runtime import Result
from shared.providers import Providers
from worker.engine import work_one
from worker.notifications import message
from worker.schedule import tick


def test_watched_change_queues_both_destinations(client, db, monkeypatch):
    kind = "funding"
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    wid, owner = account(db, "owner")
    _, other = account(db, "other")
    client.headers.update(owner)
    monkeypatch.setenv("OPENCLAY_PRICES", '{"pdl":0.1}')
    amounts = iter([100, 150, 150, 100, 150])

    def company(self, domain):
        return Result(
            {"match": True, "total_funding_raised": next(amounts)}, Decimal("0.1")
        )

    monkeypatch.setattr(Providers, "company", company)
    db.add_all(
        [
            Integration(
                workspace_id=wid,
                provider="slack",
                suffix="test",
                ciphertext=b"fake",
                events=["alert.raised"],
            ),
            Webhook(
                workspace_id=wid,
                url="https://example.org/hook",
                ciphertext=b"fake",
                events=["alert.raised"],
            ),
        ]
    )
    db.commit()
    t = imported(client)
    col = add(client, t, source="pdl", prompt="Total funding").json()["id"]
    root = f"/v1/tables/{t}"
    watch = [{"kind": kind, "column_id": col}]
    kinds = client.get(root).json()["columns"][0]["signals"]
    assert kinds == ["funding", "hiring", "news"]
    assert run(client, db, t)["done"] == 1
    assert client.get(root + "/alerts").json() == []
    saved = client.put(
        root + "/schedule", json={**OPTIONS, "signals": watch, "alert_if": "new > old"}
    )
    assert saved.is_success, saved.text
    assert client.get(root + "/schedule").json()["signals"] == watch
    assert client.get(root + f"/columns/{col}/dependencies").json()["scheduled"]
    now = datetime.fromisoformat(saved.json()["next_run"])
    for day in range(4):
        assert tick(db, now + timedelta(days=day, seconds=1))
        assert work_one(db)
        db.commit()
    assert client.get(root + "/alerts", headers=other).status_code == 404
    (entry,) = client.get(root + "/alerts", params={"signal": kind}).json()
    assert entry["old"] == 100 and entry["new"] == 150
    assert entry["source"]["provider"] == "pdl" and entry["source"]["url"]
    assert entry["observed_at"] and entry["signal"] == kind
    event = db.get(Event, entry["id"])
    assert db.scalars(select(SlackDelivery.event_id)).one() == event.id
    assert db.scalars(select(WebhookDelivery.event_id)).one() == event.id
    assert "source" not in event.payload and "new" not in event.payload
    assert kind.replace("_", " ") in message(event)["text"].lower()
    assert message(event)["mrkdwn"] is False


@pytest.mark.usefixtures("partner")
def test_scheduled_signal_obeys_monthly_cap(client, db, monkeypatch):
    from shared.models import Run

    customer = create(client, cap="0.10")
    client.headers.update(auth(customer["token"]))
    calls = []

    def company(self, domain):
        calls.append(domain)
        return Result({"match": True, "employee_count": 120}, Decimal("0.1"))

    monkeypatch.setattr(Providers, "company", company)
    t = imported(client)
    col = add(client, t, source="pdl").json()["id"]
    assert run(client, db, t)["done"] == 1
    saved = client.put(
        f"/v1/tables/{t}/schedule",
        json={**OPTIONS, "signals": [{"kind": "hiring", "column_id": col}]},
    )
    due = datetime.fromisoformat(saved.json()["next_run"])
    assert tick(db, due + timedelta(seconds=1)) and work_one(db)
    db.commit()
    assert (
        db.scalar(select(Run).filter_by(status="paused")).checkpoint["reason"]
        == "monthly cap"
    )
    assert len(calls) == 1 and client.get(f"/v1/tables/{t}/alerts").json() == []


def test_watch_rejects_input_and_weak_proof(client, db, monkeypatch):
    from shared.models import Workspace

    db.get(Workspace, 1).test_mode = True
    db.commit()
    t = imported(client)
    root = f"/v1/tables/{t}"
    invalid = add(client, t, source="input", input_field="count").json()["id"]

    def save(col):
        return client.put(
            root + "/schedule",
            json={
                **OPTIONS,
                "column_ids": [col],
                "signals": [{"kind": "hiring", "column_id": col}],
            },
        )

    assert save(invalid).status_code == 422
    assert client.get(root).json()["columns"][0]["signals"] == []
    col = add(client, t, name="jobs", checker=True).json()["id"]
    monkeypatch.setattr(
        "worker.research.check_quote", lambda *a, **k: {"flagged": True}
    )
    values = iter([12, 14])
    monkeypatch.setattr(
        "worker.research.collect",
        lambda *a, **k: (next(values), "https://example.org", "jobs", "test"),
    )
    run(client, db, t)
    due = datetime.fromisoformat(save(col).json()["next_run"])
    assert tick(db, due + timedelta(seconds=1))
    assert work_one(db)
    db.commit()
    assert client.get(root + "/alerts").json() == []


def test_event_identity_and_dates():
    from shared.signals import event_date, fact

    assert (
        fact("funding", "$5M Series A")
        == fact("funding", "Closed USD 5 million")
        == fact("funding", 5000000)
    )
    assert fact("funding", "€5M") != fact("funding", "$5M")
    assert fact("news", "Acme opens London office!") == fact(
        "news", "ACME opens   London office"
    )
    assert event_date("Closed May 1, 2026") == "2026-05-01"
    assert event_date("Closed 1 May 2026") == "2026-05-01"
    for text in ("undated", "May 2026", "2026-02-30", "May 1, 2026 or 2026-06-02"):
        assert event_date(text) is None


def test_funding_round_with_gaps_and_multiple_publishers(client, db, monkeypatch):
    from shared.models import Workspace
    from worker.research import Unsupported

    db.get(Workspace, 1).test_mode = True
    db.commit()
    t = imported(client)
    col = add(client, t, value_type="string", prompt="Latest round").json()["id"]
    answers = iter(
        [
            ("First $1m round", "Undated"),
            None,
            ("   ", "Unavailable"),
            ("$5M Series A", "Raised on May 1, 2026"),
            ("Raised USD 5 million", "2026-05-02"),
            ("$2M debt", "No date"),
            ("Five million ($5,000,000)", "May 3, 2026"),
            ("$5M new round", "June 1, 2026"),
        ]
    )

    def collect(*args):
        item = next(answers)
        if item is None:
            raise Unsupported
        return item[0], "https://example.org/" + item[1], item[1], "serper"

    monkeypatch.setattr("worker.research.collect", collect)
    root = f"/v1/tables/{t}"
    saved = client.put(
        root + "/schedule",
        json={**OPTIONS, "signals": [{"kind": "funding", "column_id": col}]},
    )
    due = datetime.fromisoformat(saved.json()["next_run"])
    for day, count in enumerate([0, 0, 0, 1, 1, 2, 2, 3]):
        assert tick(db, due + timedelta(days=day, seconds=1))
        assert work_one(db)
        db.commit()
        alerts = client.get(root + "/alerts").json()
        assert len(alerts) == count, alerts
    assert [a["event_date"] for a in alerts] == ["2026-06-01", None, "2026-05-01"]
    assert alerts[-1]["old"] == "First $1m round"


@pytest.mark.parametrize(
    ("kind", "answers", "count"),
    [
        ("funding", ["$1M seed", "$5M A", "$1M seed"], 1),
        (
            "news",
            [
                "Acme opens London office",
                "Acme has opened an office in London",
                "New London office for Acme",
            ],
            0,
        ),
        ("hiring", ["Hiring Jane", "Jane hired", "Welcome Jane"], 0),
    ],
)
def test_resurfacing_baseline_and_reworded_article(
    client, db, monkeypatch, kind, answers, count
):
    from shared.models import Workspace

    db.get(Workspace, 1).test_mode = True
    db.commit()
    t = imported(client)
    col = add(client, t, value_type="string", prompt="Latest update").json()["id"]
    results = iter(answers)
    monkeypatch.setattr(
        "worker.research.collect",
        lambda *args: (next(results), "https://n.com/a", "Update", "serper"),
    )
    root = f"/v1/tables/{t}"
    saved = client.put(
        root + "/schedule",
        json={**OPTIONS, "signals": [{"kind": kind, "column_id": col}]},
    )
    due = datetime.fromisoformat(saved.json()["next_run"])
    for day in range(3):
        assert tick(db, due + timedelta(days=day, seconds=1))
        assert work_one(db)
        db.commit()
    assert len(client.get(root + "/alerts").json()) == count


@pytest.mark.parametrize("first, expected", [("$5M Series A", 0), ("$1M seed", 1)])
def test_a_date_found_later_is_the_same_round(client, db, monkeypatch, first, expected):
    from shared.models import Workspace

    db.get(Workspace, 1).test_mode = True
    db.commit()
    t = imported(client)
    col = add(client, t, value_type="string", prompt="Latest round").json()["id"]
    answers = iter(
        [
            (first, "No date"),
            ("$5M Series A", "No date"),
            ("$5M Series A", "Raised on May 1, 2026"),
            ("Raised USD 5 million", "No date"),
        ]
    )

    def collect(*args):
        value, quote = next(answers)
        return value, "https://example.org/news", quote, "serper"

    monkeypatch.setattr("worker.research.collect", collect)
    root = f"/v1/tables/{t}"
    body = {**OPTIONS, "signals": [{"kind": "funding", "column_id": col}]}
    due = datetime.fromisoformat(
        client.put(root + "/schedule", json=body).json()["next_run"]
    )
    for day in range(4):
        assert tick(db, due + timedelta(days=day, seconds=1))
        assert work_one(db)
        db.commit()
    assert len(client.get(root + "/alerts").json()) == expected
