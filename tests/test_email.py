import email
import email.policy
import smtplib
import socket
import ssl
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from test_reliability import private  # noqa: F401
from test_research import run
from test_workspaces import account

from shared.models import Email, Mailbox, OptOut, Workspace
from worker.emails import send_one

HOST = "smtp.example.org"
PUBLIC = "93.184.216.34"
PASSWORD = "mailbox-secret"
MAILBOX = {
    "host": HOST,
    "port": 465,
    "username": "me@example.org",
    "password": PASSWORD,
    "from_address": "me@example.org",
    "from_name": "Zoë Sender",
    "postal_address": "1 Main Street\nSpringfield",
}
DRAFT = {
    "recipient_field": "email",
    "subject": "Hello {{first}}",
    "body": "Hi {{ first }},\n\nI saw {{company}}.",
}


class FakeServer:
    """Records what a mail server would see. Set the answers to simulate failures."""

    def __init__(self):
        self.log, self.sent, self.address = [], [], PUBLIC
        self.greeting = self.mail = self.rcpt = self.data = self.quit = 250
        self.login = self.connect = None
        self.starttls = True
        self.during = None


@pytest.fixture(autouse=True)
def server(monkeypatch):
    """No test in this file can reach a real mail server."""
    fake = FakeServer()

    def answer(value):
        if isinstance(value, Exception):
            raise value
        return value, b"server says " + PASSWORD.encode()

    class SMTP(smtplib.SMTP):
        kind = "plain"

        def __init__(self, timeout, context=None):
            assert timeout == 20
            self.context, self._host = context, ""

        def connect(self, host, port):
            fake.log.append((self.kind, host, port, self._host))
            if fake.connect:
                raise fake.connect
            return 220, b""

        def starttls(self, *, context):
            if not fake.starttls:
                raise smtplib.SMTPNotSupportedError
            assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
            fake.log.append("starttls")

        def login(self, user, password):
            fake.log.append(("login", user, password))
            if fake.login:
                raise smtplib.SMTPAuthenticationError(
                    fake.login, b"no " + PASSWORD.encode()
                )

        def ehlo_or_helo_if_needed(self):
            pass

        does_esmtp = False

        def mail(self, sender, options=()):
            self.sender = sender
            return answer(fake.mail)

        def rcpt(self, to, options=()):
            self.to = to
            return answer(fake.rcpt)

        def data(self, raw):
            if fake.during:
                fake.during()
            if fake.data == 250:
                fake.sent.append((self.sender, self.to, raw))
            return answer(fake.data)

        def rset(self):
            return 250, b""

        def quit(self):
            return answer(fake.quit)

        def close(self):
            pass

    class SMTPS(SMTP):
        kind = "tls"

        def __init__(self, timeout, context):
            assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
            super().__init__(timeout, context)

    real = socket.getaddrinfo

    def lookup(host, *args, **kwargs):
        if str(host).endswith(".example.org") or str(host).endswith(".gmail.com"):
            return [(socket.AF_INET, 1, 6, "", (fake.address, 0))]
        return real(host, *args, **kwargs)

    class Inbox:
        def __init__(self, host, port, **options):
            fake.log.append(("imap", host, port))

        def login(self, user, password):
            fake.log.append(("login", user, password))

        def logout(self):
            pass

    monkeypatch.setattr("shared.inbox.Inbox", Inbox)
    monkeypatch.setattr(smtplib, "SMTP", SMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", SMTPS)
    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    monkeypatch.setenv("OPENCLAY_ORIGIN", "https://app.example.org")
    monkeypatch.setenv("OPENCLAY_ENCRYPTION_KEY", Fernet.generate_key().decode())
    return fake


class Clock:
    def __init__(self):
        self.now = datetime.now(UTC) + timedelta(seconds=5)

    def __call__(self, db):
        return self.now

    def forward(self, **amount):
        self.now += timedelta(**amount)


@pytest.fixture
def clock(monkeypatch):
    ticking = Clock()
    monkeypatch.setattr("worker.emails.clock", ticking)
    monkeypatch.setattr("api.emails.clock", ticking)
    return ticking


def people(client, *addresses, first="Ann"):
    lines = "".join(f"c{i},{a},{first},Acme {i}\n" for i, a in enumerate(addresses))
    res = client.post(
        "/tables/import",
        json={
            "csv_text": "key,email,first,company\n" + lines,
            "mapping": {k: k for k in ("key", "email", "first", "company")},
            "row_key_field": "key",
        },
    )
    assert res.is_success, res.text
    return res.json()["table_id"]


def rows(client, table):
    return [r["id"] for r in client.get(f"/v1/tables/{table}").json()["rows"]]


def connect(client, **changes):
    res = client.put("/v1/mailbox", json=MAILBOX | changes)
    assert res.is_success, res.text
    return res


def preview(client, table, **changes):
    body = {**DRAFT, "row_ids": rows(client, table), **changes}
    res = client.post(f"/v1/tables/{table}/emails/preview", json=body)
    assert res.status_code == 200, res.text
    return body, res.json()


def approve(client, table, **changes):
    body, shown = preview(client, table, **changes)
    return client.post(
        f"/v1/tables/{table}/emails", json={**body, "approval": shown["approval"]}
    )


def queue(client, *addresses, **mailbox):
    connect(client, **mailbox)
    table = people(client, *addresses)
    res = approve(client, table)
    assert res.status_code == 201, res.text
    assert res.json() == {"queued": len(addresses), "test_sent": 0}
    return table


def emails(client, table, **params):
    res = client.get(f"/v1/tables/{table}/emails", params=params)
    assert res.status_code == 200, res.text
    return res.json()


def states(client, table):
    return [e["status"] for e in reversed(emails(client, table))]


def parsed(raw):
    return email.message_from_bytes(raw, policy=email.policy.default)


@pytest.fixture
def teams(client, db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    return account(db, "mail-a"), account(db, "mail-b")


# 1. Mailbox connection


def test_mailbox_is_owner_only_and_hides_the_password(client, db, teams):
    from shared.auth import issue_token
    from shared.models import Membership, User

    (wid, alice), (_, bob) = teams
    client.headers.update(alice)
    saved = connect(client)
    assert saved.json() == {k: v for k, v in MAILBOX.items() if k != "password"} | {
        "daily_limit": 40,
        "imap_host": None,
        "opt_out": "link",
        "error": None,
    }
    assert PASSWORD not in saved.text + client.get("/v1/mailbox").text
    assert PASSWORD.encode() not in db.scalar(select(Mailbox.ciphertext))
    key = client.post("/v1/access-keys", json={"name": "k"}).json()["token"]
    user = User(email="mail-member@example.org")
    db.add(user)
    db.flush()
    db.add(Membership(workspace_id=wid, user_id=user.id, role="member"))
    db.flush()
    member = issue_token(db, wid, user.id, kind="session")
    for token in (key, member):
        client.headers["Authorization"] = "Bearer " + token
        assert client.get("/v1/mailbox").status_code == 403
        assert client.put("/v1/mailbox", json=MAILBOX).status_code == 403
        assert client.post("/v1/mailbox/test").status_code == 403
        assert client.delete("/v1/mailbox").status_code == 403
    client.headers.update(bob)
    assert client.get("/v1/mailbox").status_code == 404
    assert client.delete("/v1/mailbox").status_code == 404


@pytest.mark.parametrize(
    "change",
    [
        {"host": "127.0.0.1"},
        {"host": "localhost"},
        {"port": 25},
        {"port": 587, "daily_limit": 201},
        {"daily_limit": 0},
        {"from_address": "me@example.org\nBcc: x@example.org"},
        {"from_name": "Me\r\nBcc: x@example.org"},
        {"postal_address": "  "},
        {"password": "caf\u00e9-secret"},
        {"password": None},
    ],
)
def test_invalid_mailbox_settings(client, change):
    res = client.put("/v1/mailbox", json=MAILBOX | change)
    assert res.status_code == 422 and "secret" not in res.text


def test_private_mail_servers_are_refused_on_save_and_on_every_send(client, server):
    for address in ("127.0.0.1", "10.0.0.5", "169.254.169.254", "::1", "fd00::1"):
        server.address = address
        assert client.put("/v1/mailbox", json=MAILBOX).status_code == 422
    server.address = PUBLIC
    connect(client)
    server.address = "10.0.0.5"  # The name was changed after it was saved.
    assert client.post("/v1/mailbox/test").status_code == 502
    assert server.log == []


def test_saved_password_never_goes_to_a_different_server(client):
    connect(client)
    kept = {k: v for k, v in MAILBOX.items() if k != "password"}
    assert client.put("/v1/mailbox", json=kept | {"daily_limit": 7}).is_success
    assert client.get("/v1/mailbox").json()["daily_limit"] == 7
    for change in ({"host": "other.example.org"}, {"port": 587}, {"username": "x"}):
        assert client.put("/v1/mailbox", json=kept | change).status_code == 422


@pytest.mark.parametrize("port", [465, 587])
def test_connection_is_pinned_and_encrypted_before_login(client, server, port):
    connect(client, port=port)
    assert client.post("/v1/mailbox/test").json() == {"sent": True, "test_mode": False}
    login = ("login", "me@example.org", PASSWORD)
    first = ("tls" if port == 465 else "plain", PUBLIC, port, HOST)
    assert server.log == ([first, login] if port == 465 else [first, "starttls", login])
    ((sender, to, _),) = server.sent
    assert sender == to == "me@example.org"
    assert client.post("/v1/mailbox/test").status_code == 409  # Within a minute.
    assert len(server.sent) == 1


def test_no_login_without_starttls(client, server):
    connect(client, port=587)
    server.starttls = False
    assert client.post("/v1/mailbox/test").status_code == 502
    assert len(server.log) == 1 and not server.sent


def test_gmail_app_password_spaces_and_safe_errors(client, server, clock, caplog):
    connect(client, host="smtp.gmail.com", password="abcd efgh\u00a0ijkl mnop")
    server.login = 535
    res = client.post("/v1/mailbox/test")
    assert server.log[-1] == ("login", "me@example.org", "abcdefghijklmnop")
    assert res.status_code == 502 and "username or password" in res.text
    assert client.get("/v1/mailbox").json()["error"]
    assert PASSWORD not in res.text + caplog.text
    server.login = None
    clock.forward(seconds=61)
    assert client.post("/v1/mailbox/test").is_success
    assert client.get("/v1/mailbox").json()["error"] is None


# 2. Compose and preview


def test_preview_renders_and_explains_every_skipped_row(client, db):
    connect(client)
    table = people(
        client,
        "Ann@Example.org",
        "ann@example.org",
        "",
        "not an address",
        "gone@example.org",
        "bob@example.org",
        "cat@example.org",
    )
    ids = rows(client, table)
    url = f"/tables/{table}/rows/"
    for row, value in ((ids[5], " \u200b "), (ids[6], "{{first_name}}")):
        assert client.patch(
            url + str(row), json={"inputs": {"first": value}}
        ).is_success
    client.post("/v1/opt-outs", json={"email": "GONE@example.org"})
    _, shown = preview(client, table)
    (only,) = shown["emails"]
    assert only["row_id"] == ids[0] and only["to"] == "ann@example.org"
    assert only["subject"] == "Hello Ann"
    assert only["body"].startswith("Hi Ann,\n\nI saw Acme 0.\n\n--\n1 Main Street")
    assert [s["row_id"] for s in shown["skipped"]] == ids[1:]
    assert [s["reason"] for s in shown["skipped"]] == [
        "Another selected row has the same address",
        "No email address",
        "Invalid email address",
        "Opted out",
        "Missing value for first",
        "A value contains an unfilled {{placeholder}}",
    ]
    assert db.scalar(select(Email.id)) is None
    assert approve(client, table).json()["queued"] == 1
    _, again = preview(client, table)
    assert again["skipped"][0]["reason"].startswith("Already emailed")
    _, other = preview(client, table, subject="A different message")
    assert [e["to"] for e in other["emails"]] == ["ann@example.org"]


def test_contacts_column_values_and_names(client, db, server, clock):
    connect(client)
    table = people(client, "", "")
    column = client.post(
        f"/v1/tables/{table}/contacts",
        json={"name": "sales", "input_field": "company", "role": "Sales"},
    ).json()["id"]
    client.post(
        f"/tables/{table}/research",
        json={
            "name": "size",
            "prompt": "How many employees?",
            "source": "input",
            "input_field": "key",
            "value_type": "string",
        },
    )
    ids = rows(client, table)
    fill(db, table, ids[0], column, [person("Ann Lee"), person("Bob Ray")])
    fill(db, table, ids[1], column, [])
    body = {
        "recipient_field": None,
        "recipient_column_id": column,
        "subject": "For {{contact.first_name}}",
        "body": "{{contact.name}}, {{contact.title}} at {{company}}",
    }
    _, shown = preview(client, table, **body)
    (only,) = shown["emails"]
    assert only["to"] == "ann.lee@example.org" and only["subject"] == "For Ann"
    assert only["body"].startswith("Ann Lee, Head of Sales at Acme 0")
    assert shown["skipped"] == [{"row_id": ids[1], "reason": "No email address"}]
    _, shown = preview(client, table, **body | {"body": "Size {{size}}"})
    assert shown["skipped"][0]["reason"] == "Missing value for size"
    fill(db, table, ids[0], column + 1, ["ten", 20, True])
    _, shown = preview(client, table, **body | {"body": "Size {{size}}"})
    assert shown["emails"][0]["body"].startswith("Size ten, 20, yes\n")


def test_an_address_checked_as_invalid_is_not_emailed(client, db, server, clock):
    connect(client)
    table = people(client, "", "", "", "")
    column = client.post(
        f"/v1/tables/{table}/contacts",
        json={"name": "sales", "input_field": "company", "role": "Sales"},
    ).json()["id"]
    ids = rows(client, table)
    checked = ("valid", "invalid", "risky", "unknown")
    for number, status in enumerate(checked):
        found = person(f"Ann Lee{number}") | {"email_status": status}
        fill(db, table, ids[number], column, [found])
    _, shown = preview(client, table, recipient_field=None, recipient_column_id=column)
    assert [e["row_id"] for e in shown["emails"]] == [ids[0], ids[2], ids[3]]
    reason = "The address was checked and does not work"
    assert shown["skipped"] == [{"row_id": ids[1], "reason": reason}]


def person(name):
    return {
        "name": name,
        "title": "Head of Sales",
        "email": name.lower().replace(" ", ".") + "@example.org",
        "source": "hunter",
        "confidence": 90,
    }


def fill(db, table, row, column, value):
    from shared.models import CellRun, Column

    result = CellRun(
        table_id=table,
        row_id=row,
        column_id=column,
        recipe_version_hash=db.get(Column, column).recipe_version_hash,
        input_hash="x",
        value=value,
        mode="replay",
        cost=0,
    )
    db.add(result)
    db.flush()
    db.commit()


@pytest.mark.parametrize(
    "change",
    [
        {"subject": "Hi\r\nBcc: x@example.org"},
        {"body": "Hi {{unknown}}"},
        {"body": "Hi {{first"},
        {"body": "Hi {{ }}"},
        {"body": "Hi first}}"},
        {"body": " "},
        {"body": "a\u0000b"},
        {"recipient_field": "missing"},
        {"recipient_field": None},
        {"recipient_field": None, "recipient_column_id": 999999},
        {"body": "{{contact.name}}"},
        {"row_ids": [999999]},
        {"row_ids": []},
    ],
)
def test_invalid_drafts(client, change):
    connect(client)
    table = people(client, "ann@example.org")
    body = {**DRAFT, "row_ids": rows(client, table), **change}
    res = client.post(f"/v1/tables/{table}/emails/preview", json=body)
    assert res.status_code == 422, res.text


def test_table_values_cannot_inject_headers(client, server, clock):
    connect(client)
    table = people(client, "ann@example.org", "bob@example.org")
    first, second = rows(client, table)
    evil = "Ann\r\nBcc: victim@example.org"
    client.patch(f"/tables/{table}/rows/{first}", json={"inputs": {"first": evil}})
    client.patch(f"/tables/{table}/rows/{second}", json={"inputs": {"company": evil}})
    _, shown = preview(client, table)
    assert shown["skipped"] == [
        {"row_id": first, "reason": "A value in the subject contains a line break"}
    ]
    assert approve(client, table).is_success
    assert "victim" in emails(client, table)[0]["body"]


# 3. Approval


def test_approval_matches_exactly_what_was_previewed(client, db, server):
    connect(client)
    table = people(client, "ann@example.org", "bob@example.org")
    url = f"/v1/tables/{table}/emails"
    body, shown = preview(client, table)
    good = {**body, "approval": shown["approval"]}
    assert client.post(url, json=body).status_code == 422
    changed = [
        {**good, "approval": "0" * 64},
        {**good, "body": "Other {{first}}"},
        {**good, "row_ids": good["row_ids"][:1]},
    ]
    assert [client.post(url, json=c).status_code for c in changed] == [409] * 3
    row = f"/tables/{table}/rows/{good['row_ids'][0]}"
    client.patch(row, json={"inputs": {"company": "Changed"}})
    assert client.post(url, json=good).status_code == 409
    client.patch(row, json={"inputs": {"company": "Acme 0"}})
    connect(client, postal_address="2 Other Street")
    assert client.post(url, json=good).status_code == 409
    connect(client)
    client.post("/v1/opt-outs", json={"email": "bob@example.org"})
    assert client.post(url, json=good).status_code == 409
    assert db.scalar(select(Email.id)) is None
    body, shown = preview(client, table)
    good = {**body, "approval": shown["approval"]}
    assert client.post(url, json=good).json() == {"queued": 1, "test_sent": 0}
    assert client.post(url, json=good).status_code == 409  # A double click.
    assert states(client, table) == ["queued"] and not server.log


def test_access_keys_can_preview_but_not_send(client, teams):
    (_, alice), _ = teams
    client.headers.update(alice)
    connect(client)
    table = people(client, "ann@example.org")
    key = client.post("/v1/access-keys", json={"name": "k"}).json()["token"]
    client.headers["Authorization"] = "Bearer " + key
    assert approve(client, table).status_code == 403
    client.headers.update(alice)
    assert approve(client, table).status_code == 201


# 4. Sending


def test_a_sent_email_is_plain_text_with_one_click_unsubscribe(
    client, server, clock, db
):
    table = queue(client, "ann@example.org")
    assert send_one(db)
    ((sender, to, raw),) = server.sent
    message = parsed(raw)
    assert sender == "me@example.org" and to == message["To"] == "ann@example.org"
    assert message["From"] == "Zoë Sender <me@example.org>"
    assert message["Subject"] == "Hello Ann" and message["Bcc"] is None
    assert message.get_content_type() == "text/plain" and raw.isascii()
    link = message["List-Unsubscribe"].strip("<>")
    assert link.startswith("https://app.example.org/api/v1/unsubscribe/")
    assert f"List-Unsubscribe: <{link}>\r\n".encode() in raw
    assert message["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    body = message.get_content().replace("\r\n", "\n")
    assert body.startswith(
        "Hi Ann,\n\nI saw Acme 0.\n\n--\n1 Main Street\nSpringfield\n"
    )
    assert body.endswith(f"Unsubscribe: {link}\n") and "ann@" not in link
    assert states(client, table) == ["sent"]
    clock.forward(days=2)
    assert not send_one(db) and len(server.sent) == 1


def test_spacing_and_daily_limit(client, server, clock, db):
    table = queue(client, *(f"p{i}@example.org" for i in range(4)), daily_limit=2)
    assert send_one(db) and not send_one(db)
    clock.forward(seconds=59)
    assert not send_one(db)
    clock.forward(seconds=1)
    assert send_one(db)
    clock.forward(hours=12)
    assert not send_one(db)
    # Neither a deleted table nor a new connection resets the limit.
    client.delete(f"/tables/{table}", params={"confirm": name(client, table)})
    assert client.delete("/v1/mailbox").status_code == 204
    table = queue(client, "later@example.org", daily_limit=2)
    assert not send_one(db)
    clock.forward(hours=12)
    assert send_one(db)
    assert [to for _, to, _ in server.sent] == [
        "p0@example.org",
        "p1@example.org",
        "later@example.org",
    ]


def name(client, table):
    return client.get(f"/v1/tables/{table}").json()["name"]


def test_slow_send_still_leaves_a_minute_before_the_next(client, server, clock, db):
    queue(client, "a@example.org", "b@example.org")
    server.during = lambda: clock.forward(seconds=90)
    assert send_one(db)
    clock.forward(seconds=59)
    assert not send_one(db)
    clock.forward(seconds=2)
    assert send_one(db)


@pytest.mark.parametrize(
    "answers,status",
    [
        ({"quit": smtplib.SMTPServerDisconnected("x")}, "sent"),
        ({"quit": TimeoutError()}, "sent"),
        ({"data": smtplib.SMTPServerDisconnected("x")}, "unknown"),
        ({"data": TimeoutError()}, "unknown"),
        ({"data": -1}, "unknown"),
        ({"mail": 550}, "failed"),
        ({"rcpt": 550}, "failed"),
        ({"data": 554}, "failed"),
        ({"rcpt": 451}, "queued"),
        ({"data": 421}, "queued"),
        ({"connect": TimeoutError()}, "queued"),
        ({"login": 454}, "queued"),
    ],
)
def test_outcomes(client, server, clock, db, answers, status):
    table = queue(client, "ann@example.org")
    vars(server).update(answers)
    assert send_one(db)
    (item,) = emails(client, table)
    assert item["status"] == status
    assert (item["reason"] is None) == (status == "sent")
    assert PASSWORD not in str(item) and "server says" not in str(item)
    assert client.get("/v1/mailbox").json()["error"] is None
    count = len(server.log)
    vars(server).update(vars(FakeServer()) | {"log": server.log, "sent": server.sent})
    clock.forward(hours=2)
    # Only a clear temporary refusal is tried again.
    assert send_one(db) == (status == "queued")
    assert (len(server.log) > count) == (status == "queued")
    if status == "queued":
        assert states(client, table) == ["sent"]
    if status == "unknown":
        _, shown = preview(client, table)
        assert shown["emails"] == []


def test_temporary_refusals_stop_after_four_attempts(client, server, clock, db):
    table = queue(client, "ann@example.org")
    server.rcpt = 451
    for minutes in (5, 10, 20):
        assert send_one(db)
        clock.forward(minutes=minutes, seconds=-1)
        assert not send_one(db)
        clock.forward(seconds=1)
    assert send_one(db)
    clock.forward(days=1)
    assert not send_one(db)
    (item,) = emails(client, table)
    assert item["status"] == "failed" and item["attempts"] == 4


def test_a_refused_sign_in_pauses_the_mailbox_and_keeps_the_queue(
    client, server, clock, db
):
    table = queue(client, "a@example.org", "b@example.org")
    server.login = 535
    assert send_one(db)
    assert "username or password" in client.get("/v1/mailbox").json()["error"]
    clock.forward(hours=1)
    assert not send_one(db)
    assert states(client, table) == ["queued", "queued"]
    server.login = None
    connect(client)
    assert send_one(db)
    assert states(client, table) == ["sent", "queued"]


def test_a_crash_while_sending_is_never_repeated(client, server, clock, db):
    table = queue(client, "ann@example.org", "bob@example.org")
    server.data = KeyboardInterrupt()
    server.during = lambda: (_ for _ in ()).throw(KeyboardInterrupt)
    with pytest.raises(KeyboardInterrupt):
        send_one(db)
    # The intent was saved before the mail server was contacted.
    assert states(client, table) == ["sending", "queued"]
    server.during, server.data = None, 250
    assert not send_one(db)
    clock.forward(seconds=61)
    assert send_one(db)
    assert states(client, table) == ["unknown", "sent"]
    clock.forward(days=3)
    assert not send_one(db)
    assert [to for _, to, _ in server.sent] == ["bob@example.org"]


def fill_queue(engine, wid):
    from shared.integrations import encrypt

    with Session(engine) as db, db.begin():
        db.merge(Workspace(id=wid, name="Mail"))
        db.flush()
        settings = {k: v for k, v in MAILBOX.items() if k != "password"}
        box = Mailbox(workspace_id=wid, daily_limit=40, **settings)
        box.ciphertext = encrypt(wid, "smtp", PASSWORD)
        db.add(box)
        for i in range(3):
            db.add(
                Email(
                    workspace_id=wid,
                    table_id=1,
                    row_id=i,
                    message_hash="x",
                    test_mode=False,
                    address=f"p{i}-{wid}@example.org",
                    from_address=MAILBOX["from_address"],
                    subject="Hi",
                    body="Hi",
                    unsubscribe_url="https://app.example.org/x",
                    status="queued",
                )
            )


def test_workers_never_send_twice_or_overlap(private, server):  # noqa: F811
    fill_queue(private, 1)
    fill_queue(private, 2)
    # Both sends are in progress at once, which needs separate committed claims.
    both = Barrier(2, timeout=10)
    server.during = both.wait

    def consume(_):
        for _ in range(3):
            with Session(private) as db, db.begin():
                send_one(db)

    with ThreadPoolExecutor(6) as pool:
        list(pool.map(consume, range(6)))
    assert sorted(to for _, to, _ in server.sent) == [
        "p0-1@example.org",
        "p0-2@example.org",
    ]
    # A live attempt is locked, so another worker must not call it abandoned.
    server.during = None
    with Session(private) as db, db.begin():
        db.execute(text("UPDATE mailboxes SET next_send = now()"))
        db.execute(text("UPDATE emails SET attempted_at = now() - interval '1 hour'"))
        db.execute(text("UPDATE emails SET status = 'sending' WHERE status = 'sent'"))
    with Session(private) as live, live.begin():
        live.scalars(select(Email).filter_by(status="sending").with_for_update()).all()
        with Session(private) as db, db.begin():
            assert not send_one(db)
            assert "unknown" not in db.scalars(select(Email.status)).all()
    with Session(private) as db, db.begin():
        assert send_one(db)
        assert db.scalars(select(Email.status)).all().count("unknown") == 2


def test_cancelling_during_a_send_stops_its_retry(private, server):  # noqa: F811
    from shared.mail import cancel

    fill_queue(private, 1)
    server.data = 421

    def stop():
        with Session(private) as db, db.begin():
            db.scalar(select(Mailbox).with_for_update())  # As disconnecting does.
            return cancel(db, "Cancelled")

    with ThreadPoolExecutor(1) as pool:
        waiting = []

        def during():
            waiting.append(pool.submit(stop))
            time.sleep(0.2)
            assert not waiting[0].done()

        server.during = during
        with Session(private) as db, db.begin():
            assert send_one(db)
        assert waiting[0].result(timeout=10) == 3
    with Session(private) as db:
        assert set(db.scalars(select(Email.status))) == {"cancelled"}


# 5. Opt-outs


def test_opt_out_is_checked_again_right_before_sending(client, server, clock, db):
    table = queue(client, "ann@example.org")
    db.add(OptOut(workspace_id=1, address="ann@example.org", source="added"))
    db.commit()
    assert send_one(db)
    (item,) = emails(client, table)
    assert (item["status"], item["reason"]) == ("cancelled", "Opted out")
    assert server.log == []


def test_public_link_confirms_first_and_stays_in_its_workspace(
    client, server, clock, db, teams
):
    (first, alice), (second, bob) = teams
    client.headers.update(bob)
    other = queue(client, "ann@example.org")
    client.headers.update(alice)
    table = queue(client, "ann@example.org")
    link = db.scalar(select(Email.unsubscribe_url).filter_by(workspace_id=first))
    path = link.removeprefix("https://app.example.org/api")
    client.headers.clear()
    shown = client.get(path)
    assert shown.status_code == 200 and '<form method="post">' in shown.text
    assert "ann@" not in shown.text and "no-store" in shown.headers["cache-control"]
    assert db.scalar(select(OptOut.id)) is None  # Opening it changes nothing.
    one_click = {"List-Unsubscribe": "One-Click"}
    for _ in range(2):
        assert client.post(path, data=one_click).status_code == 200
    (saved,) = db.scalars(select(OptOut)).all()
    assert (saved.workspace_id, saved.source) == (first, "unsubscribed")
    start, token = path.rsplit("/", 1)
    forged = Fernet(Fernet.generate_key()).encrypt(b'[1,"unsubscribe","a@b.co"]')
    for bad in ("x", token[:-5] + "AAAA=", forged.decode(), "\u00e9"):
        assert client.get(f"{start}/{bad}").status_code == 404
        assert client.post(f"{start}/{bad}").status_code == 404
    assert len(db.scalars(select(OptOut)).all()) == 1
    client.headers.update(alice)
    assert states(client, table) == ["cancelled"]
    assert len(client.get("/v1/opt-outs").json()) == 1
    client.headers.update(bob)
    assert states(client, other) == ["queued"]
    assert client.get("/v1/opt-outs").json() == []
    assert client.delete(f"/v1/opt-outs/{saved.id}").status_code == 404
    assert send_one(db) and len(server.sent) == 1


def test_only_an_owner_can_undo_an_opt_out(client, db, teams):
    from shared.auth import issue_token
    from shared.models import Membership, User

    (wid, owner), _ = teams
    user = User(email="mate@example.org")
    db.add(user)
    db.flush()
    db.add(Membership(workspace_id=wid, user_id=user.id, role="member"))
    db.flush()
    member = issue_token(db, wid, user.id, kind="session")
    owner_id = db.scalar(select(Membership.user_id).filter_by(workspace_id=wid, role="owner"))
    agent = issue_token(db, wid, owner_id, kind="access", name="agent")
    db.commit()
    saved = client.post("/v1/opt-outs", headers=owner, json={"email": "ann@example.org"})
    path = f"/v1/opt-outs/{saved.json()['id']}"
    for token in (member, agent):
        headers = {"Authorization": f"Bearer {token}"}
        assert client.delete(path, headers=headers).status_code == 403
    assert client.delete(path, headers=owner).status_code == 204


def test_other_secrets_are_not_unsubscribe_tokens(client):
    from shared.integrations import encrypt

    token = encrypt(1, "smtp", "ann@example.org").decode()
    assert client.post("/v1/unsubscribe/" + token).status_code == 404


def test_opt_out_list_and_replied(client, clock, db, server):
    table = queue(client, "ann@example.org", "bob@example.org")
    added = client.post("/v1/opt-outs", json={"email": " Ann@Example.org "})
    assert added.status_code == 201 and added.json()["address"] == "ann@example.org"
    again = client.post("/v1/opt-outs", json={"email": "ann@example.org"})
    assert again.json()["id"] == added.json()["id"]
    assert client.post("/v1/opt-outs", json={"email": "nope"}).status_code == 422
    assert states(client, table) == ["cancelled", "queued"]
    res = client.post("/v1/emails/replied", json={"email": "BOB@example.org"})
    assert res.json() == {"cancelled": 1}
    assert emails(client, table)[0]["reason"] == "Replied"
    assert not send_one(db)
    assert [o["address"] for o in client.get("/v1/opt-outs").json()] == [
        "ann@example.org"
    ]
    path = f"/v1/opt-outs/{added.json()['id']}"
    assert client.delete(path).status_code == 204
    assert client.delete(path).status_code == 404
    _, shown = preview(client, table)
    assert len(shown["emails"]) == 2  # A cancelled email can be approved again.


# 6. Lists and cancelling


def test_list_and_cancel(client, server, clock, db, teams):
    (_, alice), (_, bob) = teams
    client.headers.update(alice)
    table = queue(client, *(f"p{i}@example.org" for i in range(4)))
    assert send_one(db)
    page = client.get(f"/v1/tables/{table}/emails", params={"limit": 3})
    assert len(page.json()) == 3 and page.headers["x-next-offset"] == "3"
    assert len(emails(client, table, status="queued")) == 3
    url = f"/v1/tables/{table}/emails"
    item = page.json()[0]
    client.headers.update(bob)
    assert client.get(url).status_code == 404
    assert client.post(url + "/cancel", json={}).status_code == 404
    assert (
        client.post(url + "/preview", json=DRAFT | {"row_ids": [1]}).status_code == 404
    )
    own = people(client, "x@example.org")
    res = client.post(
        f"/v1/tables/{own}/emails/cancel", json={"email_ids": [item["id"]]}
    )
    assert res.json() == {"cancelled": 0}
    client.headers.update(alice)
    res = client.post(url + "/cancel", json={"email_ids": [item["id"]]})
    assert res.json() == {"cancelled": 1}
    assert client.post(url + "/cancel", json={}).json() == {"cancelled": 2}
    assert states(client, table) == ["sent"] + ["cancelled"] * 3
    clock.forward(hours=1)
    assert not send_one(db)


@pytest.mark.parametrize("how", ["sender", "disconnect", "delete table"])
def test_changes_that_cancel_the_queue(client, server, clock, db, how):
    table = queue(client, "ann@example.org")
    if how == "sender":
        connect(client, from_address="other@example.org")
    elif how == "disconnect":
        client.delete("/v1/mailbox")
        connect(client)
    else:
        params = {"confirm": name(client, table)}
        assert client.delete(f"/tables/{table}", params=params).is_success
        saved = db.scalar(select(Email).execution_options(populate_existing=True))
        assert saved.body == saved.subject == saved.unsubscribe_url == ""
        assert "ann" not in saved.address
    assert not send_one(db)
    assert db.scalar(select(Email.status)) == "cancelled" and not server.log


# 7. Test mode


def test_test_mode_records_without_connecting(client, server, clock, db):
    connect(client)
    live = people(client, "ann@example.org")
    assert approve(client, live).json()["queued"] == 1
    body, shown = preview(client, live, subject="Second")
    db.get(Workspace, 1).test_mode = True
    db.commit()
    url = f"/v1/tables/{live}/emails"
    stale = {**body, "approval": shown["approval"]}
    assert client.post(url, json=stale).status_code == 409
    assert client.post("/v1/mailbox/test").json() == {"sent": False, "test_mode": True}
    assert emails(client, live) == []  # The live email is not mixed in.
    assert not send_one(db)
    assert approve(client, live).json() == {"queued": 0, "test_sent": 1}
    (item,) = emails(client, live)
    assert item["test_mode"] and item["status"] == "sent"
    assert server.log == []
    db.get(Workspace, 1).test_mode = False
    db.commit()
    assert [e["test_mode"] for e in emails(client, live)] == [False]
    assert send_one(db) and len(server.sent) == 1


def test_synthetic_contacts_work_only_in_test_mode(client, db, server):
    connect(client)
    table = people(client, "")
    row = client.get(f"/v1/tables/{table}").json()["rows"][0]["id"]
    client.patch(f"/tables/{table}/rows/{row}", json={"inputs": {"company": "a.org"}})
    db.get(Workspace, 1).test_mode = True
    db.commit()
    column = client.post(
        f"/v1/tables/{table}/contacts",
        json={"name": "sales", "input_field": "company", "role": "Sales"},
    ).json()["id"]
    assert run(client, db, table)["done"] == 1
    body = {
        "recipient_field": None,
        "recipient_column_id": column,
        "subject": "Hi {{contact.first_name}}",
        "body": "Hi",
    }
    _, shown = preview(client, table, **body)
    assert shown["emails"][0]["subject"] == "Hi Test"
    db.get(Workspace, 1).test_mode = False
    db.commit()
    _, shown = preview(client, table, **body)
    assert shown["skipped"][0]["reason"] == "Invalid email address"
