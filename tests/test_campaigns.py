"""Several mailboxes, two versions of an email, and what came of each campaign."""

from collections import Counter
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from test_email import (  # noqa: F401
    DRAFT,
    MAILBOX,
    approve,
    clock,
    connect,
    emails,
    name,
    people,
    preview,
    rows,
    server,
    states,
    teams,
)
from test_follow_ups import IMAP, TWO, inbox  # noqa: F401

from api.emails import share
from shared.models import Campaign, Email, Mailbox
from worker.emails import send_one
from worker.replies import check_one

SECOND = {"subject": "{{company}}, a question", "body": "Hello {{first}}. Quick one."}


@pytest.fixture(autouse=True)
def same_clock(monkeypatch, clock):  # noqa: F811
    monkeypatch.setattr("worker.replies.clock", clock)


def add(client, address, **changes):
    body = MAILBOX | {"from_address": address, "imap_host": IMAP} | changes
    res = client.post("/v1/mailboxes", json=body)
    assert res.status_code == 201, res.text
    return res.json()["id"]


def addresses(count):
    return [f"p{i}@example.net" for i in range(count)]


def campaigns(client, table):
    res = client.get(f"/v1/tables/{table}/campaigns")
    assert res.status_code == 200, res.text
    return res.json()


def results(client, table):
    (campaign,) = campaigns(client, table)
    keys = ("waiting", "sent", "replied", "bounced", "unsubscribed")
    return [tuple(v[k] for k in keys) for v in campaign["versions"]]


def send_all(db, clock):  # noqa: F811
    while send_one(db):
        clock.forward(seconds=61)


def test_mailboxes_are_managed_one_by_one(client, db, teams):  # noqa: F811
    (_, alice), (_, bob) = teams
    client.headers.update(alice)
    first, second = add(client, "one@example.org"), add(client, "two@example.org")
    again = client.post(
        "/v1/mailboxes", json=MAILBOX | {"from_address": "ONE@example.org"}
    )
    assert again.status_code == 409
    url = f"/v1/mailboxes/{second}"
    taken = client.put(url, json=MAILBOX | {"from_address": "one@example.org"})
    assert taken.status_code == 409
    changed = MAILBOX | {"from_address": "two@example.org", "daily_limit": 9}
    assert client.put(url, json=changed).json()["daily_limit"] == 9
    listed = client.get("/v1/mailboxes")
    assert [(b["id"], b["daily_limit"]) for b in listed.json()] == [
        (first, 40),
        (second, 9),
    ]
    assert MAILBOX["password"] not in listed.text
    assert client.post(url + "/test").json()["sent"]
    key = client.post("/v1/access-keys", json={"name": "k"}).json()["token"]
    for headers, status in ((bob, 404), ({"Authorization": "Bearer " + key}, 403)):
        client.headers.update(headers)
        assert client.put(url, json=changed).status_code == status
        assert client.post(url + "/test").status_code == status
        assert client.delete(url).status_code == status
    client.headers.update(bob)
    assert client.get("/v1/mailboxes").json() == []
    client.headers.update(alice)
    assert client.delete(url).status_code == 204
    assert [b["id"] for b in client.get("/v1/mailboxes").json()] == [first]


def test_mailboxes_share_the_sending_by_their_limits(client, server, clock, db):  # noqa: F811
    add(client, "small@example.org", daily_limit=2)
    add(client, "large@example.org", daily_limit=4)
    table = people(client, *addresses(9))
    _, shown = preview(client, table)
    assert Counter(e["from_address"] for e in shown["emails"]) == {
        "small@example.org": 3,
        "large@example.org": 6,
    }
    assert approve(client, table).status_code == 201
    # They send side by side, each with its own pause.
    assert send_one(db) and send_one(db) and not send_one(db)
    assert {sender for sender, *_ in server.sent} == {
        "small@example.org",
        "large@example.org",
    }
    clock.forward(seconds=61)
    send_all(db, clock)
    assert Counter(sender for sender, *_ in server.sent) == {
        "small@example.org": 2,
        "large@example.org": 4,
    }
    clock.forward(days=1)
    send_all(db, clock)
    assert len(server.sent) == 9


def test_a_thread_stays_on_the_mailbox_that_started_it(
    client, server, inbox, clock, db
):  # noqa: F811
    for address in ("one@example.org", "two@example.org"):
        add(client, address)
    table = people(client, *addresses(4))
    assert approve(client, table, follow_ups=TWO).json()["queued"] == 12
    for _ in range(3):
        send_all(db, clock)
        clock.forward(days=5)
    senders = {}
    for sender, to, _ in server.sent:
        senders.setdefault(to, []).append(sender)
    assert len(senders) == 4
    assert all(len(s) == 3 and len(set(s)) == 1 for s in senders.values())
    assert len({s[0] for s in senders.values()}) == 2


def test_one_mailbox_can_be_chosen_and_a_paused_one_is_passed_over(client, db):
    one, two = add(client, "one@example.org"), add(client, "two@example.org")
    table = people(client, *addresses(4))

    def used(**changes):
        _, shown = preview(client, table, **changes)
        return {e["from_address"] for e in shown["emails"]}

    assert len(used()) == 2 and used(mailbox_ids=[two]) == {"two@example.org"}
    db.get(Mailbox, two).error = "No"
    db.flush()
    assert used() == {"one@example.org"}
    db.get(Mailbox, one).error = "No"
    db.flush()
    assert len(used()) == 2  # They wait for the owner, as one mailbox does.
    body = {**DRAFT, "row_ids": rows(client, table), "mailbox_ids": [two, 999]}
    res = client.post(f"/v1/tables/{table}/emails/preview", json=body)
    assert res.status_code == 422


@pytest.mark.parametrize("how", ["change", "disconnect"])
def test_only_the_changed_mailbox_loses_its_queue(client, db, how):
    add(client, "one@example.org")
    two = add(client, "two@example.org")
    table = people(client, *addresses(4))
    assert approve(client, table).status_code == 201
    if how == "change":
        body = MAILBOX | {"from_address": "two@example.org", "from_name": "New"}
        assert client.put(f"/v1/mailboxes/{two}", json=body).is_success
    else:
        assert client.delete(f"/v1/mailboxes/{two}").status_code == 204
    left = {(e["from_address"], e["status"]) for e in emails(client, table)}
    assert left == {("one@example.org", "queued"), ("two@example.org", "cancelled")}


def test_two_versions_are_split_evenly_and_nobody_gets_both(client, server, clock, db):  # noqa: F811
    add(client, "one@example.org")
    add(client, "two@example.org")
    table = people(client, *addresses(12))
    _, shown = preview(client, table, second=SECOND, follow_ups=TWO)
    _, again = preview(client, table, second=SECOND, follow_ups=TWO)
    assert shown == again
    # Each mailbox sends as many of one version as of the other.
    split = Counter((e["version"], e["from_address"]) for e in shown["emails"])
    assert set(split.values()) == {3} and len(split) == 4
    for e in shown["emails"]:
        assert e["subject"].startswith("Hello" if e["version"] == "A" else "Acme")
        assert len(e["follow_ups"]) == 2
    # The halves do not follow the order of the table. The mix depends on the table's
    # number, and a few numbers give a regular order by chance, so this one is fixed.
    given = share(SimpleNamespace(id=1), addresses(12), [Mailbox(id=1, daily_limit=50)], "AB")
    order = "".join(given[to][0] for to in addresses(12))
    assert order.count("A") == 6
    assert order not in ("AB" * 6, "BA" * 6, "A" * 6 + "B" * 6, "B" * 6 + "A" * 6)
    assert approve(client, table, second=SECOND, follow_ups=TWO).json()["queued"] == 36
    send_all(db, clock)
    assert results(client, table) == [(0, 6, 0, 0, 0)] * 2
    (campaign,) = campaigns(client, table)
    assert [v["subject"] for v in campaign["versions"]] == [
        DRAFT["subject"],
        SECOND["subject"],
    ]
    for alone in ({}, SECOND):
        _, shown = preview(client, table, **alone)
        assert not shown["emails"] and len(shown["skipped"]) == 12
    clock.forward(days=3)
    send_all(db, clock)
    replies = [raw for *_, raw in server.sent if b"any thoughts?" in raw]
    assert len(replies) == 12
    assert sum(b"Subject: Re: Acme" in raw for raw in replies) == 6


def test_versions_must_differ_and_both_need_their_details(client):
    connect(client)
    table = people(client, "ann@example.net")
    same = {k: DRAFT[k] for k in ("subject", "body")}
    for second in (same, {**SECOND, "body": "{{nothing}}"}, {**SECOND, "subject": ""}):
        body = {**DRAFT, "row_ids": rows(client, table), "second": second}
        res = client.post(f"/v1/tables/{table}/emails/preview", json=body)
        assert res.status_code == 422
    # A person who lacks a detail of either version is left out of the comparison.
    row = rows(client, table)[0]
    client.patch(f"/tables/{table}/rows/{row}", json={"inputs": {"company": ""}})
    plain = {"subject": "Hello", "body": "Hi {{first}}"}
    _, shown = preview(client, table, **plain)
    assert len(shown["emails"]) == 1
    _, shown = preview(client, table, **plain, second=SECOND)
    assert shown["skipped"][0]["reason"] == "Missing value for company"


def bounce(status="failed", to="p1@example.net"):
    return {
        "body": (
            "--x\r\nContent-Type: text/plain\r\n\r\nAbout " + to + "\r\n"
            "--x\r\nContent-Type: message/delivery-status\r\n\r\n"
            f"Final-Recipient: rfc822; {to}\r\nAction: {status}\r\n\r\n--x--\r\n"
        ),
        "Content_Type": 'multipart/report; boundary="x"',
        "Auto_Submitted": "auto-replied",
    }


def test_results_come_from_the_mailbox(client, server, inbox, clock, db):  # noqa: F811
    connect(client, imap_host=IMAP)
    table = people(client, *addresses(6))
    assert approve(client, table, follow_ups=TWO).status_code == 201
    assert not check_one(db)  # Nothing was sent yet.
    send_all(db, clock)
    ids = dict(
        db.execute(select(Email.address, Email.message_id).filter_by(step=0)).all()
    )
    before = clock.now - timedelta(days=2)
    inbox.arrives(before, "p5@example.net")  # Written before our email.
    now = clock.now
    # Someone answers from another address, which links to the thread.
    inbox.arrives(now, "Boss <boss@example.net>", In_Reply_To=ids["p0@example.net"])
    inbox.arrives(now, "Mail <mailer-daemon@example.org>", **bounce())
    inbox.arrives(now, "postmaster@example.org", **bounce("delayed", "p2@example.net"))
    inbox.arrives(now, "p3@example.net", Auto_Submitted="auto-replied")
    inbox.arrives(now, "me@example.org", In_Reply_To=ids["p4@example.net"])
    link = next(e for e in emails(client, table) if e["address"] == "p4@example.net")
    token = link["body"].strip().rsplit("/", 1)[1]
    assert client.post(f"/v1/unsubscribe/{token}").is_success
    assert check_one(db)
    assert results(client, table) == [(0, 6, 1, 1, 1)]
    (campaign,) = campaigns(client, table)
    assert campaign["replies_visible"] and campaign["replies_checked_at"]
    # Their follow-ups are cancelled at once. The others still wait.
    waiting = Counter(e["address"][:2] for e in emails(client, table, status="queued"))
    assert waiting == {"p2": 2, "p3": 2, "p5": 2}
    # Only headers are read, except for a mail server's notices.
    assert not check_one(db)
    clock.forward(minutes=30)
    inbox.arrives(clock.now, "P2@example.net")
    assert check_one(db)
    assert results(client, table) == [(0, 6, 2, 1, 1)]


def test_an_email_that_cannot_be_read_hides_no_other(
    client, server, inbox, clock, db
):  # noqa: F811
    connect(client, imap_host=IMAP)
    table = people(client, *addresses(3))
    assert approve(client, table).status_code == 201
    send_all(db, clock)
    now = clock.now
    inbox.arrives(now, "x@example.net", Auto_Submitted="n\xf6")
    inbox.arrives(now, ":" * 5000)
    inbox.arrives(now, "postmaster@example.org", Content_Type="message/rfc822" * 9)
    # A notice that the email arrived is no bounce.
    for status in ("delivered", "relayed"):
        arrived = bounce(status, "p2@example.net")
        inbox.arrives(now, "postmaster@example.org", **arrived)
    inbox.arrives(now, "p0@example.net")
    assert check_one(db)
    assert results(client, table) == [(0, 3, 1, 0, 0)]


def test_an_answer_counts_for_the_last_campaign_before_it(
    client, server, inbox, clock, db
):  # noqa: F811
    connect(client, imap_host=IMAP)
    table = people(client, "p0@example.net")
    for subject in ("First", "Second"):
        assert approve(client, table, subject=subject).status_code == 201
        send_all(db, clock)
        clock.forward(days=1)
    inbox.arrives(clock.now, "p0@example.net")
    assert check_one(db)
    counts = [c["versions"][0]["replied"] for c in campaigns(client, table)]
    assert counts == [1, 0]


def test_a_closed_mailbox_is_read_from_where_it_stopped(
    client, server, inbox, clock, db
):  # noqa: F811
    connect(client, imap_host=IMAP)
    table = people(client, *addresses(2))
    assert approve(client, table).status_code == 201
    send_all(db, clock)
    assert check_one(db)
    checked = campaigns(client, table)[0]["replies_checked_at"]
    clock.forward(minutes=30)
    inbox.arrives(clock.now, "p0@example.net")
    inbox.refuse = OSError()
    clock.forward(minutes=5)
    assert check_one(db) and results(client, table) == [(0, 2, 0, 0, 0)]
    assert campaigns(client, table)[0]["replies_checked_at"] == checked
    inbox.refuse = None
    clock.forward(hours=5)
    assert check_one(db) and results(client, table) == [(0, 2, 1, 0, 0)]
    assert campaigns(client, table)[0]["replies_checked_at"] > checked


def test_another_workspace_sees_nothing(client, server, clock, db, teams):  # noqa: F811
    (_, alice), (_, bob) = teams
    client.headers.update(alice)
    connect(client)
    table = people(client, *addresses(2))
    assert approve(client, table).status_code == 201
    send_all(db, clock)
    client.headers.update(bob)
    assert client.get(f"/v1/tables/{table}/campaigns").status_code == 404
    client.post("/v1/emails/replied", json={"email": "p1@example.net"})
    client.headers.update(alice)
    assert results(client, table) == [(0, 2, 0, 0, 0)]


def test_marking_a_reply_and_deleting_the_table(client, server, clock, db):  # noqa: F811
    connect(client)
    table = people(client, *addresses(2))
    assert approve(client, table).status_code == 201
    send_all(db, clock)
    (campaign,) = campaigns(client, table)
    assert not campaign["replies_visible"] and campaign["replies_checked_at"] is None
    assert not check_one(db)
    client.post("/v1/emails/replied", json={"email": "p1@example.net"})
    assert results(client, table) == [(0, 2, 1, 0, 0)]
    params = {"confirm": name(client, table)}
    assert client.delete(f"/tables/{table}", params=params).is_success
    assert db.scalar(select(Campaign.id)) is None
    assert set(db.scalars(select(Email.campaign_id))) == {None}
