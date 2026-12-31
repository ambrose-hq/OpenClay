"""Opting out by replying "stop", in place of a link."""

import time
from datetime import timedelta

import pytest
from sqlalchemy import select
from test_campaigns import results, same_clock, send_all  # noqa: F401
from test_email import (  # noqa: F401
    DRAFT,
    MAILBOX,
    approve,
    clock,
    connect,
    emails,
    parsed,
    people,
    preview,
    rows,
    server,
    states,
)
from test_follow_ups import IMAP, TWO, inbox  # noqa: F401

from shared.inbox import WHOLE, asks_to_stop
from shared.models import Email, Mailbox, Workspace
from worker.emails import send_one
from worker.replies import check_one

ANN = "ann@example.net"
LINE = 'Reply "stop" and I won\'t email you again.'


def never(client):
    return {p["address"]: p["source"] for p in client.get("/v1/opt-outs").json()}


def sent(client, db, clock, *addresses, opt_out="reply", **changes):  # noqa: F811
    connect(client, imap_host=IMAP, opt_out=opt_out)
    table = people(client, *addresses)
    assert approve(client, table, **changes).status_code == 201
    send_all(db, clock)
    return table


@pytest.mark.parametrize(
    "text",
    [
        "stop",
        "STOP.",
        "\r\n  Stop!  \r\n\r\nAnn Lee\r\nCEO",
        "Hi Bob,\r\n\r\nPlease stop emailing me. Thanks",
        "Hello, unsubscribe me please",
        "Remove me from your list",
        "Please don't email me again",
        "> Reply \"stop\"\r\n\r\nstop",
        "Stop\r\n\r\nOn Tue, Zo wrote:\r\n> Are you free?",
        "Hey stop",
        "STOP STOP",
        "Stop it",
        "Please remove my email address from your list",
        "Hi please stop",
        "Hi Bob please stop",
        "Stop sending me these emails",
        "Please unsubscribe me from this list",
        "Unsubscribe me from your mailing list, thank you",
        "Not interested, please stop",
        "I'm not interested. Please stop.",
        "No thanks\r\n\r\nPlease take me off your list",
        "I want to unsubscribe",
        "I'd like you to stop emailing us",
        "How do I unsubscribe from these emails?",
        "Please stop emailing me. I already told you twice.",
    ],
)
def test_these_ask_to_stop(text):
    assert asks_to_stop(("Subject: Re: Hello\r\n\r\n" + text).encode())


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Stop by our office on Tuesday",
        "Hi Bob, stop by our office on Friday",
        "Would you stop by on Friday?",
        "Hey dont stop",
        "Hey don't stop",
        "Not interested",
        "No thanks, but ask my colleague",
        "Please don't email me, email my colleague",
        "Stop the emails to our Berlin office",
        "No. We never stop looking",
        "Don't stop, I like these",
        "Hi, don't stop",
        "We had to stop\r\nstop",
        "Yes please",
        "Can we stop the old contract first?",
        "Sounds good\r\n\r\n> Reply \"stop\" and I won't email you again.",
        "> Reply \"stop\"\r\n> stop",
    ],
)
def test_these_do_not(text):
    assert not asks_to_stop(("Subject: Re: Hello\r\n\r\n" + text).encode())


def test_a_long_line_is_read_quickly():
    line = "hi " + "please no thanks any more this email " * 1000 + "x"
    started = time.monotonic()
    assert not asks_to_stop(f"Subject: x\r\n\r\n{line}\r\nstop {line}".encode())
    assert time.monotonic() - started < 1


def test_a_reply_in_html_only_is_understood():
    head = b"Content-Type: text/html; charset=utf-8\r\n\r\n"
    style = b"<html><head><style>p {}</style><title>x</title></head><body>"
    assert asks_to_stop(head + style + b"<div>Stop</div><div>Ann</div>")
    assert asks_to_stop(head + b"Stop<div><br></div><blockquote>Hi Ann</blockquote>")
    assert not asks_to_stop(head + style + b"<p><b>Stop</b> by our office</p>")


def test_the_email_offers_a_reply_and_has_no_link(client, server, clock, inbox, db):  # noqa: F811
    connect(client, imap_host=IMAP, opt_out="reply")
    table = people(client, ANN)
    _, shown = preview(client, table, follow_ups=TWO)
    (item,) = shown["emails"]
    for body in (item["body"], *(f["body"] for f in item["follow_ups"])):
        assert body.endswith(f"\n\n--\n1 Main Street\nSpringfield\n{LINE}\n")
        assert "http" not in body and "nsubscribe" not in body
    assert approve(client, table, follow_ups=TWO).status_code == 201
    assert send_one(db)
    message = parsed(server.sent[0][2])
    assert message.get_content().strip().endswith(LINE)
    assert message["List-Unsubscribe"] == "<mailto:me@example.org?subject=stop>"
    assert message["List-Unsubscribe-Post"] is None
    clock.forward(minutes=2)
    assert client.post("/v1/mailbox/test").json()["sent"]
    assert LINE in parsed(server.sent[1][2]).get_content()


def test_it_needs_a_place_to_read_replies(client, server, inbox):  # noqa: F811
    refused = client.put("/v1/mailbox", json=MAILBOX | {"opt_out": "reply"})
    assert refused.status_code == 422 and "incoming mail server" in refused.text
    connect(client)
    assert client.get("/v1/mailbox").json()["opt_out"] == "link"
    gmail = {"host": "smtp.gmail.com", "opt_out": "reply"}
    connect(client, **gmail)  # Its incoming server is known.
    assert client.get("/v1/mailbox").json()["opt_out"] == "reply"


def test_a_changed_choice_needs_a_new_preview_and_keeps_the_queue(client, db, inbox):  # noqa: F811
    connect(client, imap_host=IMAP)
    table = people(client, ANN, "bob@example.net")
    ids = rows(client, table)
    body, shown = preview(client, table, row_ids=ids[1:])
    assert approve(client, table, row_ids=ids[:1]).status_code == 201
    connect(client, imap_host=IMAP, opt_out="reply")
    late = {**body, "approval": shown["approval"]}
    assert client.post(f"/v1/tables/{table}/emails", json=late).status_code == 409
    assert approve(client, table, row_ids=ids[1:]).status_code == 201
    assert states(client, table) == ["queued", "queued"]
    # Without the incoming server nobody would see a "stop". A link still works.
    connect(client)
    assert states(client, table) == ["queued", "cancelled"]


@pytest.mark.parametrize("opt_out", ["reply", "link"])
def test_a_stop_ends_everything_to_that_person(
    client, server, clock, inbox, db, opt_out  # noqa: F811
):
    table = sent(
        client, db, clock, ANN, "bob@example.net", opt_out=opt_out, follow_ups=TWO
    )
    other = people(client, ANN)
    inbox.arrives(clock.now, "Ann <ANN@example.net>", body="Stop\r\n\r\nAnn")
    inbox.arrives(clock.now, "bob@example.net", body="Tell me more")
    assert approve(client, other, subject="Another").status_code == 201
    assert check_one(db)
    assert never(client) == {ANN: "unsubscribed"}
    # It counts as unsubscribed, not as a reply.
    assert results(client, table) == [(0, 2, 1, 0, 1)]
    assert not emails(client, table, status="queued")
    assert states(client, other) == ["cancelled"]
    _, shown = preview(client, other, subject="Third")
    assert [s["reason"] for s in shown["skipped"]] == ["Opted out"]


@pytest.mark.parametrize("auto", [{}, {"Auto_Submitted": "auto-generated"}])
def test_the_unsubscribe_button_of_a_mail_program_works(
    client, server, clock, inbox, db, auto  # noqa: F811
):
    sent(client, db, clock, ANN)
    inbox.arrives(clock.now, ANN, Subject="stop", **auto)
    assert check_one(db) and never(client) == {ANN: "unsubscribed"}


def test_an_automatic_reply_is_not_a_stop(client, server, clock, inbox, db):  # noqa: F811
    table = sent(client, db, clock, ANN)
    inbox.arrives(clock.now, ANN, body="Stop", Auto_Submitted="auto-replied")
    assert check_one(db)
    assert never(client) == {} and results(client, table) == [(0, 1, 0, 0, 0)]


def test_a_stop_after_an_earlier_reply(client, server, clock, inbox, db):  # noqa: F811
    table = sent(client, db, clock, ANN)
    inbox.arrives(clock.now, ANN, body="Who are you?")
    assert check_one(db) and results(client, table) == [(0, 1, 1, 0, 0)]
    first = db.scalar(select(Email.replied_at))
    clock.forward(days=2)
    inbox.arrives(clock.now, ANN, body="Another question")
    assert check_one(db)
    db.expire_all()
    assert db.scalar(select(Email.replied_at)) == first
    clock.forward(days=2)
    inbox.arrives(clock.now, ANN, body="Stop")
    assert check_one(db) and never(client) == {ANN: "unsubscribed"}
    assert results(client, table) == [(0, 1, 1, 0, 1)]


def test_a_later_reply_does_not_cancel_a_newer_email(client, server, clock, inbox, db):  # noqa: F811
    sent(client, db, clock, ANN)
    inbox.arrives(clock.now, ANN, body="Write to me again in May")
    assert check_one(db)
    other = people(client, ANN)
    clock.forward(minutes=31)
    assert approve(client, other, subject="It is May").status_code == 201
    inbox.arrives(clock.now, ANN, body="Thanks")
    assert check_one(db) and states(client, other) == ["queued"]


def test_a_stop_counts_for_thirty_days_after_the_last_follow_up(
    client, server, clock, inbox, db  # noqa: F811
):
    table = sent(client, db, clock, ANN, follow_ups=[{"wait_days": 60, "body": "Hi"}])
    clock.forward(days=60)
    send_all(db, clock)
    assert states(client, table) == ["sent", "sent"]
    clock.forward(days=29)
    inbox.arrives(clock.now, ANN, body="Stop")
    assert check_one(db) and never(client) == {ANN: "unsubscribed"}
    clock.forward(days=31)
    assert not check_one(db)


def test_a_stop_still_counts_when_the_row_or_table_is_gone(
    client, server, clock, inbox, db  # noqa: F811
):
    table = sent(client, db, clock, ANN, "bob@example.net")
    ids = dict(db.execute(select(Email.address, Email.message_id)).all())
    row = rows(client, table)[0]
    gone = {"row_ids": [row], "permanent": True}
    assert client.post(f"/v1/tables/{table}/rows/delete", json=gone).is_success
    inbox.arrives(clock.now, ANN, body="Stop", In_Reply_To=ids[ANN])
    assert check_one(db) and never(client) == {ANN: "unsubscribed"}
    name = client.get(f"/v1/tables/{table}").json()["name"]
    assert client.delete(f"/v1/tables/{table}", params={"confirm": name}).is_success
    clock.forward(minutes=31)
    bob = "bob@example.net"
    inbox.arrives(clock.now, bob, body="Stop", In_Reply_To=ids[bob])
    assert check_one(db) and set(never(client)) == {ANN, bob}


def test_someone_who_answers_for_them_stops_both(client, server, clock, inbox, db):  # noqa: F811
    sent(client, db, clock, ANN)
    first = db.scalar(select(Email.message_id))
    inbox.arrives(clock.now, "help@example.net", body="Stop", In_Reply_To=first)
    assert check_one(db) and set(never(client)) == {ANN, "help@example.net"}


def test_a_lost_connection_does_not_lose_the_stop(client, server, clock, inbox, db):  # noqa: F811
    table = sent(client, db, clock, ANN)
    inbox.arrives(clock.now, ANN, body="Stop")
    inbox.lose = OSError()
    assert check_one(db)
    assert never(client) == {} and results(client, table) == [(0, 1, 0, 0, 0)]
    inbox.lose = None
    clock.forward(minutes=31)
    assert check_one(db) and never(client) == {ANN: "unsubscribed"}


def test_only_answers_are_read_whole(client, server, clock, inbox, db):  # noqa: F811
    sent(client, db, clock, ANN)
    inbox.arrives(clock.now - timedelta(days=1), ANN, body="Stop")  # Before our email.
    inbox.arrives(clock.now, "friend@example.net", body="Stop")
    inbox.arrives(clock.now, ANN, body="Stop")
    assert check_one(db) and never(client) == {ANN: "unsubscribed"}
    whole = [i[0] for i in inbox.log if isinstance(i, tuple) and i[1] == WHOLE]
    assert "3" in whole and "1" not in whole and "2" not in whole


def test_test_mode_shows_the_same_words(client, server, db):  # noqa: F811
    connect(client, imap_host=IMAP, opt_out="reply")
    db.get(Workspace, 1).test_mode = True
    db.commit()
    table = people(client, ANN)
    assert approve(client, table).json()["test_sent"] == 1
    (email,) = emails(client, table)
    assert email["body"].endswith(LINE + "\n")
    assert db.scalar(select(Mailbox.opt_out)) == "reply" and not server.sent
