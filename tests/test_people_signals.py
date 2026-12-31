"""New hires, promotions and a question people write themselves."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from test_contacts import add as contacts
from test_research import add, imported, run
from test_schedule import OPTIONS

from shared.contacts import joined
from shared.models import CellRun, Event
from shared.provider_runtime import Result
from shared.providers import Providers
from shared.seniority import is_promotion
from worker.engine import work_one
from worker.notifications import message
from worker.schedule import tick


def ago(days):
    return (datetime.now(UTC).date() - timedelta(days=days)).isoformat()


def watch(client, table, column, kind, **changes):
    body = {
        **OPTIONS,
        "cell_budget": "1",
        "signals": [{"kind": kind, "column_id": column}],
        **changes,
    }
    saved = client.put(f"/v1/tables/{table}/schedule", json=body)
    assert saved.is_success, saved.text
    return datetime.fromisoformat(saved.json()["next_run"])


def check(client, db, table, due, day):
    assert tick(db, due + timedelta(days=day, seconds=1))
    while work_one(db):
        pass
    db.commit()
    return client.get(f"/v1/tables/{table}/alerts").json()


def value(client, table, db, column):
    query = select(CellRun.value).filter_by(column_id=column)
    return db.scalars(query.order_by(CellRun.id.desc())).first()


@pytest.fixture
def role(monkeypatch):
    """Apollo's people in one role, by id: company, first day and title."""
    monkeypatch.setenv("OPENCLAY_PRICES", '{"apollo.contact":0.04}')
    people, paid = {}, []

    def card(pid):
        return {
            "name": f"Person {pid}",
            "email": f"{pid}@example.org",
            "title": "Head of Sales",
            "source": "apollo",
        }

    def work_email(self, pid, domain):
        paid.append(pid)
        return Result({"contact": card(pid)}, Decimal("0.04"))

    def arrival(self, pid, domain):
        paid.append(pid)
        company, day = people[pid]
        job = {k: card(pid)[k] for k in ("name", "title")}
        return Result(
            {
                "job": {**job, "company": company, "person_id": pid, "event_date": day},
                "contact": card(pid),
                "joined": day,
            },
            Decimal("0.04"),
        )

    monkeypatch.setattr(
        Providers, "people", lambda s, d, r, n: Result({"ids": list(people)[:n]})
    )
    monkeypatch.setattr(Providers, "work_email", work_email)
    monkeypatch.setattr(Providers, "arrival", arrival)
    return people, paid


def test_new_hires_need_a_recent_first_day_and_come_once(client, db, role):
    people, paid = role
    people["a"] = ("example.org", ago(10))
    t = imported(client)
    col = contacts(client, t, providers=["apollo"], limit=2).json()["id"]
    assert run(client, db, t)["done"] == 1
    due = watch(client, t, col, "new_hire")
    paid.clear()
    # The first check notes who is there, without paying for it.
    assert check(client, db, t, due, 0) == [] and paid == []
    people |= {"old": ("example.org", ago(400)), "b": ("example.org", ago(20))}
    (alert,) = check(client, db, t, due, 1)
    assert paid == ["old", "b"]
    assert alert["signal"] == "new_hire" and alert["old"] is None
    assert alert["new"] == {
        "name": "Person b",
        "title": "Head of Sales",
        "company": "example.org",
    }
    assert alert["event_date"] == ago(20) and alert["source"]["url"]
    assert "Person" not in str(db.get(Event, alert["id"]).payload)
    assert "New hire signal" in message(db.get(Event, alert["id"]))["text"]
    # They join the contacts, and the person to email first stays first.
    names = [p["name"] for p in value(client, t, db, col)]
    assert names == ["Person a", "Person b"]
    # Nobody is paid for or reported twice, also after dropping out of the search.
    del people["b"]
    assert len(check(client, db, t, due, 2)) == 1
    people |= {
        "b": ("example.org", ago(20)),
        "undated": ("example.org", None),
        "gone": ("elsewhere.org", ago(5)),
        "c": ("example.org", ago(3)),
    }
    assert len(check(client, db, t, due, 3)) == 1
    assert paid == [
        "old",
        "b",
        "undated",
        "gone",
    ]  # Two at a time, as the column holds.
    assert len(check(client, db, t, due, 4)) == 2 and paid[-1] == "c"


def test_the_first_person_in_an_empty_role_is_a_new_hire(client, db, role):
    people, paid = role
    t = imported(client)
    col = contacts(client, t, providers=["apollo"]).json()["id"]
    assert run(client, db, t)["done"] == 0
    due = watch(client, t, col, "new_hire")
    assert check(client, db, t, due, 0) == []
    assert value(client, t, db, col) == []
    people["a"] = ("example.org", ago(1))
    assert len(check(client, db, t, due, 1)) == 1


def test_the_first_day_covers_every_job_at_the_company():
    def person(*starts):
        history = [{"organization_id": "o", "start_date": s} for s in starts]
        history.append({"organization_id": "x", "start_date": "2001-01-01"})
        return {"organization": {"id": "o"}, "employment_history": history}

    assert joined(person("2026-05-01", "2020-02-01")) == "2020-02-01"
    assert joined(person("2026-05-01", None)) is None
    assert joined(person()) is None
    assert joined({"organization": None}) is None


@pytest.mark.parametrize(
    "old, new, day, company, fires",
    [
        ("Sales Manager", "Director of Sales", ago(9), "example.org", True),
        ("Sales Manager", "Director of Sales", None, "example.org", True),
        ("Sales Manager", "Director of Sales", ago(500), "example.org", False),
        ("Sales Manager", "Director of Sales", ago(9), "new.org", False),
        ("Sales Manager", "Manager, Sales", ago(9), "example.org", False),
        ("Director of Sales", "Sales Manager", ago(9), "example.org", False),
    ],
)
def test_promotions(client, db, monkeypatch, role, old, new, day, company, fires):
    people, _ = role
    people["a"] = ("example.org", None)
    titles = iter([old, new, new])

    def employment(self, name, domain, pid):
        title = next(titles)
        dated = day if title == new else None
        where = company if title == new else domain
        job = {"name": name, "title": title, "company": where, "event_date": dated}
        return Result({"job": job}, Decimal("0.04"))

    monkeypatch.setattr(Providers, "employment", employment)
    t = imported(client)
    col = contacts(client, t, providers=["apollo"]).json()["id"]
    assert run(client, db, t)["done"] == 1
    due = watch(client, t, col, "promotion")
    check(client, db, t, due, 0)
    before = len(client.get(f"/v1/tables/{t}/alerts").json())
    for n in (1, 2):
        alerts = check(client, db, t, due, n)
        assert len(alerts) - before == fires
    if fires:
        assert alerts[0]["signal"] == "promotion" and alerts[0]["event_date"] == day
        assert (alerts[0]["old"]["title"], alerts[0]["new"]["title"]) == (old, new)


@pytest.mark.parametrize(
    "old, new, up",
    [
        ("Engineer", "Senior Engineer", True),
        ("Senior Engineer", "Staff Engineer", True),
        ("Associate Director", "Director", True),
        ("Director", "Senior Director", True),
        ("VP of Sales", "Chief Revenue Officer", True),
        ("Assistant Manager", "Manager", True),
        ("Vice President", "S.V.P. Sales", True),
        ("Intern", "Analyst", True),
        ("Analyst", "Engineer", False),
        ("Account Executive", "Account Manager", False),
        ("Analyst", "Assistant to the CEO", False),
        ("Analyst", "Lead Generation Specialist", False),
        ("Director", "Chief of Staff", False),
        ("CEO", "Vice President", False),
        ("Leiter Vertrieb", "Geschäftsführer", False),
    ],
)
def test_seniority(old, new, up):
    assert is_promotion(old, new) == up
    assert not (up and is_promotion(new, old))


def test_a_question_alerts_once_when_the_answer_becomes_yes(client, db, monkeypatch):
    t = imported(client)
    question = "Has this company opened a new office?"
    col = add(client, t, prompt=question, value_type="bool").json()["id"]
    text = add(client, t, name="other", value_type="string").json()["id"]
    columns = client.get(f"/v1/tables/{t}").json()["columns"]
    assert "question" in columns[0]["signals"]
    assert "question" not in columns[1]["signals"]
    bad = {**OPTIONS, "signals": [{"kind": "question", "column_id": text}]}
    assert client.put(f"/v1/tables/{t}/schedule", json=bad).status_code == 422
    a, b, c = (f"https://example.org/{page}" for page in "abc")
    answers = iter(
        [
            None,  # The first check finds nothing.
            (True, a, "They opened an office on 2019-02-03"),  # Old news.
            (False, b, "They have one office"),
            (True, b, f"They opened an office on {ago(4)}"),
            (True, c, f"They opened an office on {ago(3)}"),  # Still yes.
            (False, b, "They have one office"),
            (True, c, "They opened an office"),  # It can be the same one.
        ]
    )

    def collect(spec, params, fields, meter):
        from worker.research import Unsupported

        found = next(answers)
        if found is None:
            raise Unsupported
        return *found, "youcom"

    monkeypatch.setattr("worker.research.collect", collect)
    monkeypatch.setattr("worker.research.usable_sources", lambda s, saved, test_mode: s)
    due = watch(client, t, col, "question", column_ids=[col])
    counts = [len(check(client, db, t, due, day)) for day in range(7)]
    assert counts == [0, 0, 0, 1, 1, 1, 1]
    (alert,) = client.get(f"/v1/tables/{t}/alerts?signal=question").json()
    assert (alert["old"], alert["new"]) == (False, True)
    assert alert["source"]["url"] == b and alert["event_date"] == ago(4)
    assert "answered with yes" in message(db.get(Event, alert["id"]))["text"]


@pytest.mark.parametrize("looked_before", [True, False])
def test_a_first_yes_counts_only_after_a_check(client, db, monkeypatch, looked_before):
    from worker.research import Unsupported

    t = imported(client)
    col = add(client, t, prompt="Is it hiring?", value_type="bool").json()["id"]
    answers = iter([None] * looked_before + [True, True])

    def collect(spec, params, fields, meter):
        if (found := next(answers)) is None:
            raise Unsupported
        return found, "https://example.org/jobs", "We are hiring", "youcom"

    monkeypatch.setattr("worker.research.collect", collect)
    monkeypatch.setattr("worker.research.usable_sources", lambda s, saved, test_mode: s)
    due = watch(client, t, col, "question")
    counts = [len(check(client, db, t, due, day)) for day in range(2)]
    assert counts == [0, int(looked_before)]
    if looked_before:
        (alert,) = client.get(f"/v1/tables/{t}/alerts").json()
        assert alert["old"] is None and alert["new"] is True
