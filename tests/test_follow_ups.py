import imaplib
import ssl
from datetime import UTC, timedelta

import pytest
from sqlalchemy import select
from test_email import (  # noqa: F401
    MAILBOX,
    PASSWORD,
    approve,
    clock,
    connect,
    emails,
    parsed,
    people,
    preview,
    server,
    states,
)

from shared.inbox import WHOLE
from shared.models import Email, Workspace
from worker.emails import REPLIED, WAITING, send_one

IMAP = "imap.example.org"
TWO = [
    {"wait_days": 3, "body": "Hi {{first}}, any thoughts?"},
    {"wait_days": 5, "body": "Last note about {{company}}."},
]
GMAIL = [
    b'(\\HasNoChildren) "/" "INBOX"',
    b'(\\HasChildren \\Noselect) "/" "[Gmail]"',
    b'(\\All \\HasNoChildren) "/" "[Gmail]/All Mail"',
    b'(\\HasNoChildren \\Sent) "/" "[Gmail]/Sent Mail"',
    b'(\\HasNoChildren \\Junk) "/" "[Gmail]/Spam"',
]


class FakeInbox:
    """Answers like an IMAP server. Searches return everything, as a loose match can."""

    def __init__(self):
        self.folders = [b'(\\HasNoChildren) "." INBOX', b'(\\Sent) "." Sent']
        self.mail, self.refuse, self.lose, self.log = {}, None, None, []

    def arrives(self, moment, sender, folder="INBOX", body="", **headers):
        day = moment.astimezone(UTC).strftime("%d-%b-%Y %H:%M:%S +0000")
        lines = {"From": sender} | {k.replace("_", "-"): v for k, v in headers.items()}
        raw = "".join(f"{k}: {v}\r\n" for k, v in lines.items()) + "\r\n" + body
        mail = self.mail.setdefault(folder, [])
        mail.append(
            (
                f'{len(mail) + 1} (INTERNALDATE "{day}" BODY[HEADER] {{9}}'.encode(),
                raw.encode(),
            )
        )


@pytest.fixture(autouse=True)
def inbox(monkeypatch, server):  # noqa: F811
    fake = FakeInbox()

    class Inbox:
        def __init__(self, host, port, *, ssl_context, timeout):
            assert ssl_context.check_hostname and timeout == 20
            assert ssl_context.verify_mode == ssl.CERT_REQUIRED
            fake.log.append((host, port))
            if isinstance(fake.refuse, OSError):
                raise fake.refuse

        def login(self, user, password):
            assert (user, password) == ("me@example.org", PASSWORD)
            if fake.refuse:
                raise imaplib.IMAP4.error("no " + PASSWORD)

        def list(self):
            return "OK", fake.folders

        def select(self, name, readonly):
            assert readonly
            self.name = name.strip('"')
            fake.log.append(self.name)
            return ("NO" if self.name == "Broken" else "OK"), [b"1"]

        def search(self, charset, query):
            fake.log.append(query)
            count = len(fake.mail.get(self.name, []))
            return "OK", [b" ".join(b"%d" % (i + 1) for i in range(count))]

        def fetch(self, ids, what):
            assert "PEEK" in what
            fake.log.append((ids, what))
            if fake.lose and what == WHOLE:
                raise fake.lose
            chosen = [fake.mail[self.name][int(i) - 1] for i in ids.split(",")]
            return "OK", [x for m in chosen for x in (m, b")")]

        def shutdown(self):
            fake.log.append("closed")

        logout = shutdown

    monkeypatch.setattr("shared.inbox.Inbox", Inbox)
    return fake


def start(client, *addresses, follow_ups=TWO):
    connect(client, imap_host=IMAP)
    table = people(client, *addresses)
    res = approve(client, table, follow_ups=follow_ups)
    assert res.status_code == 201, res.text
    return table


def test_follow_ups_go_out_on_time_in_one_thread(client, server, inbox, clock, db):  # noqa: F811
    connect(client, imap_host=IMAP)
    table = people(client, "ann@example.org")
    _, shown = preview(client, table, follow_ups=TWO)
    (item,) = shown["emails"]
    assert [f["wait_days"] for f in item["follow_ups"]] == [3, 5]
    assert item["follow_ups"][0]["body"].startswith("Hi Ann, any thoughts?\n\n--\n1 Main")
    assert approve(client, table, follow_ups=TWO).json() == {"queued": 3, "test_sent": 0}
    assert send_one(db) and inbox.log == []
    clock.forward(days=3, seconds=-1)
    assert not send_one(db)
    clock.forward(seconds=1)
    assert send_one(db) and states(client, table) == ["sent", "sent", "queued"]
    clock.forward(days=5, seconds=-1)
    assert not send_one(db)
    clock.forward(seconds=1)
    assert send_one(db) and states(client, table) == ["sent"] * 3
    clock.forward(days=30)
    assert not send_one(db)
    first, second, third = (parsed(raw) for *_, raw in server.sent)
    assert first["In-Reply-To"] is None and first["Subject"] == "Hello Ann"
    assert second["Subject"] == third["Subject"] == "Re: Hello Ann"
    assert second["In-Reply-To"] == second["References"] == first["Message-ID"]
    assert third["In-Reply-To"] == second["Message-ID"]
    assert third["References"].split() == [first["Message-ID"], second["Message-ID"]]
    assert "/unsubscribe/" in third.get_content() and third["List-Unsubscribe"]
    assert inbox.log.count("closed") == 2 and "Sent" not in inbox.log
    assert f'HEADER References "{first["Message-ID"]}"' in str(inbox.log)
    # Gmail takes too long for several questions in one search.
    asked = [q for q in inbox.log if "HEADER" in q or 'FROM "ann' in q]
    assert len(asked) == 3 + 4 and not any(" OR " in q for q in asked)


@pytest.mark.parametrize(
    "kind",
    [
        "from them",
        "from an assistant",
        "bounce",
        "bounce without a link",
        "bounce that names them in a header",
        "spam",
    ],
)
def test_an_answer_stops_every_email_to_that_person(
    client,
    server,  # noqa: F811
    inbox,
    clock,  # noqa: F811
    db,
    kind,
):
    table = start(client, "ann@example.org", "bob@example.org")
    assert send_one(db)
    first = parsed(server.sent[0][2])["Message-ID"]
    clock.forward(minutes=5)
    assert send_one(db)
    if kind == "from them":
        inbox.arrives(clock.now, "Ann <ANN@example.org>")
    elif kind == "from an assistant":
        inbox.arrives(clock.now, "help@example.org", References="<x@y> " + first)
    elif kind == "bounce without a link":
        text = "Your message to <Ann@example.org> could not be delivered."
        inbox.arrives(clock.now, "Mail <MAILER-DAEMON@mx.example.org>", body=text)
    elif kind == "bounce that names them in a header":
        inbox.arrives(
            clock.now, "postmaster@example.org", X_Failed_Recipients="ann@example.org"
        )
    elif kind == "bounce":
        inbox.arrives(clock.now, "mailer-daemon@example.org", In_Reply_To=first)
    else:
        inbox.folders = GMAIL
        inbox.arrives(clock.now, "ann@example.org", "[Gmail]/Spam")
    clock.forward(days=4)
    assert send_one(db)
    clock.forward(minutes=2)
    assert send_one(db)
    assert [to for _, to, _ in server.sent] == ["ann@example.org"] + ["bob@example.org"] * 2
    stopped = [e for e in emails(client, table) if e["address"] == "ann@example.org"]
    assert [e["status"] for e in stopped] == ["cancelled", "cancelled", "sent"]
    assert [e["reason"] for e in stopped[:2]] == [REPLIED] * 2
    clock.forward(days=30)
    assert send_one(db)  # Bob's last one.
    assert not send_one(db) and len(server.sent) == 4


def test_other_mail_does_not_stop_a_follow_up(client, server, inbox, clock, db):  # noqa: F811
    start(client, "ann@example.org")
    inbox.folders = GMAIL
    folder = "[Gmail]/All Mail"
    inbox.arrives(clock.now - timedelta(hours=1), "ann@example.org", folder)
    assert send_one(db)
    sent = parsed(server.sent[0][2])["Message-ID"]
    clock.forward(days=1)
    inbox.arrives(clock.now, "joann@example.org", folder)
    # Someone else's failure notice, and a person who only mentions the address.
    failed = "Could not reach joann@example.org or ann@example.org.uk"
    inbox.arrives(clock.now, "mailer-daemon@example.org", folder, failed)
    inbox.arrives(clock.now, "bob@example.org", folder, "Ask ann@example.org")
    inbox.arrives(clock.now, "Me <me@example.org>", folder, References=sent)
    clock.forward(days=2)
    assert send_one(db) and len(server.sent) == 2
    assert "INBOX" not in inbox.log and "[Gmail]/Sent Mail" not in inbox.log


@pytest.mark.parametrize("problem", ["password", "network", "folder", "no server"])
def test_no_follow_up_goes_out_unless_replies_can_be_checked(
    client,
    server,  # noqa: F811
    inbox,
    clock,  # noqa: F811
    db,
    problem,
):
    table = start(client, "ann@example.org", "bob@example.org")
    assert send_one(db)
    if problem == "password":
        inbox.refuse = imaplib.IMAP4.error()
    elif problem == "network":
        inbox.refuse = TimeoutError()
    elif problem == "folder":
        inbox.folders = [b'(\\All) "/" Broken']
    else:
        connect(client, imap_host=None)
    clock.forward(days=3)
    for _ in range(6):  # Bob's first email is not held up.
        send_one(db)
        clock.forward(minutes=31)
    assert [to for _, to, _ in server.sent] == ["ann@example.org", "bob@example.org"]
    waiting = next(e for e in reversed(emails(client, table)) if e["step"])
    assert (waiting["status"], waiting["reason"]) == ("queued", WAITING)
    assert waiting["address"] == "ann@example.org"
    assert PASSWORD not in str(emails(client, table))
    assert client.get("/v1/mailbox").json()["error"] is None
    inbox.refuse, inbox.folders = None, [b'() "/" Broken', b'() "/" INBOX']
    connect(client, imap_host=IMAP)
    assert send_one(db) and len(server.sent) == 3


@pytest.mark.parametrize("answer", [{"rcpt": 550}, {"data": TimeoutError()}])
def test_no_follow_up_after_an_email_that_may_not_have_arrived(
    client,
    server,  # noqa: F811
    clock,  # noqa: F811
    db,
    answer,
):
    table = start(client, "ann@example.org")
    vars(server).update(answer)
    assert send_one(db)
    assert not send_one(db)
    assert states(client, table)[1:] == ["cancelled"] * 2


def test_cancelling_and_opting_out_end_the_thread(client, server, clock, db):  # noqa: F811
    table = start(client, "ann@example.org", "bob@example.org")
    url = f"/v1/tables/{table}/emails"
    ann = [e for e in emails(client, table) if e["address"] == "ann@example.org"]
    res = client.post(url + "/cancel", json={"email_ids": [ann[1]["id"]]})
    assert res.json() == {"cancelled": 1}
    # The one before it still goes out, the one after it does not.
    after = {e["id"]: e["status"] for e in emails(client, table)}
    assert [after[e["id"]] for e in ann] == ["cancelled", "cancelled", "queued"]
    client.post("/v1/opt-outs", json={"email": "bob@example.org"})
    assert send_one(db)
    clock.forward(days=30)
    assert not send_one(db) and len(server.sent) == 1


def test_follow_ups_need_a_place_to_read_replies(client, server, inbox):  # noqa: F811
    connect(client)
    table = people(client, "ann@example.org")
    body, _ = preview(client, table)
    url = f"/v1/tables/{table}/emails/preview"
    res = client.post(url, json=body | {"follow_ups": TWO})
    assert res.status_code == 422 and "incoming mail server" in res.json()["detail"]
    for wrong in ([{"wait_days": 0, "body": "x"}], [{"wait_days": 1, "body": " "}], TWO * 3):
        assert client.post(url, json=body | {"follow_ups": wrong}).status_code == 422
    # The saved password never goes to a new server.
    again = {k: v for k, v in MAILBOX.items() if k != "password"}
    changed = client.put("/v1/mailbox", json=again | {"imap_host": IMAP})
    assert changed.status_code == 422 and "password" in changed.json()["detail"]
    server.address = "10.0.0.1"
    assert client.put("/v1/mailbox", json=MAILBOX | {"imap_host": IMAP}).status_code == 422
    server.address = "93.184.216.34"
    saved = connect(client, host="smtp.gmail.com", password="ab cd").json()
    assert saved["imap_host"] == "imap.gmail.com"


def test_a_missing_detail_in_a_follow_up_skips_the_person(client):
    connect(client, imap_host=IMAP)
    table = people(client, "ann@example.org", first="")
    late = [{"wait_days": 2, "body": "Hi {{first}}"}]
    _, shown = preview(client, table, subject="Hi", body="Hello", follow_ups=late)
    assert shown["emails"] == []
    assert shown["skipped"][0]["reason"] == "Missing value for first"


def test_the_test_email_also_checks_the_inbox(client, server, inbox, clock):  # noqa: F811
    connect(client, imap_host=IMAP)
    assert client.post("/v1/mailbox/test").json()["sent"] and inbox.log
    inbox.refuse = imaplib.IMAP4.error()
    clock.forward(minutes=2)
    res = client.post("/v1/mailbox/test")
    assert res.status_code == 502 and "incoming mail server" in res.json()["detail"]
    assert len(server.sent) == 2 and client.get("/v1/mailbox").json()["error"] is None


def test_test_mode_records_the_whole_thread(client, server, inbox, db):  # noqa: F811
    connect(client, imap_host=IMAP)
    table = people(client, "ann@example.org")
    db.get(Workspace, 1).test_mode = True
    db.commit()
    assert approve(client, table, follow_ups=TWO).json() == {"queued": 0, "test_sent": 3}
    assert not send_one(db) and server.log == inbox.log == []
    assert db.scalars(select(Email.status)).all() == ["sent"] * 3
