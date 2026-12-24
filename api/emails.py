"""Preview, approve and track emails sent from the workspace's own mailbox."""

import re
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
)
from sqlalchemy import null, select, text

from api.auth import Auth, Database, origin
from api.columns import editable
from api.integrations import manage
from api.keys import KeyRoute
from api.paging import Paging
from api.signin import address
from shared.hashing import content_hash
from shared.inbox import UNREADABLE, leave, sign_in
from shared.integrations import decrypt, encrypt
from shared.mail import (
    SPACING,
    build,
    cancel,
    clock,
    footer,
    opt_out,
    read_token,
    resolve,
    transmit,
    unsubscribe_link,
)
from shared.models import Cell, CellRun, Column, Email, Mailbox, OptOut, Row, Table
from shared.sandbox import enabled
from shared.workspaces import workspace_id, workspace_scope

mailbox = APIRouter(
    prefix="/v1/mailbox", route_class=KeyRoute, dependencies=[Depends(manage)]
)
router = APIRouter(prefix="/v1")
unsubscribe = APIRouter(prefix="/v1/unsubscribe")

LINK = "[personal link, added when sent]"
PLACEHOLDER = re.compile(r"\{\{([^{}]+)\}\}")
LINE_BREAK = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def one_line(value):
    if LINE_BREAK.search(value):
        raise ValueError("Use a single line")
    return value


def plain(value):
    if CONTROL.search(value):
        raise ValueError("Use plain text")
    return value


Line = Annotated[str, AfterValidator(one_line)]
Text = Annotated[str, AfterValidator(plain)]


Host = Annotated[
    str,
    Field(
        max_length=253,
        pattern=r"(?i)^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$",
    ),
]


class MailboxSettings(BaseModel):
    host: Host
    port: Literal[465, 587]
    username: str = Field(pattern=r"^[!-~]{1,254}$")
    from_address: Annotated[str, Field(max_length=254), AfterValidator(address)]
    from_name: Line = Field(min_length=1, max_length=100)
    postal_address: Text = Field(min_length=1, max_length=500)
    daily_limit: int = Field(40, ge=1, le=200)
    # Where replies arrive, read over TLS on port 993. Follow-ups need it.
    imap_host: Host | None = None


class NewMailbox(MailboxSettings):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    password: SecretStr | None = None


class MailboxInfo(BaseModel):
    host: str
    port: int
    username: str
    from_address: str
    from_name: str
    postal_address: str
    daily_limit: int
    imap_host: str | None
    error: str | None


def connected(db, *, lock=False):
    query = select(Mailbox)
    row = db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise HTTPException(404, "Connect a mailbox first")
    return row


@mailbox.get("", response_model=MailboxInfo)
def read_mailbox(db: Database):
    return connected(db)


@mailbox.put("", response_model=MailboxInfo)
def save_mailbox(body: NewMailbox, db: Database):
    fields = body.model_dump(exclude={"password"})
    fields["host"] = body.host.lower()
    if body.imap_host:
        fields["imap_host"] = body.imap_host.lower()
    elif fields["host"] == "smtp.gmail.com":
        fields["imap_host"] = "imap.gmail.com"
    try:
        resolve(fields["host"])
        if fields["imap_host"]:
            resolve(fields["imap_host"])
    except (OSError, ValueError):
        raise HTTPException(422, "Choose a public mail server") from None
    wid = workspace_id(db)
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 1))"),
        {"key": f"{wid}:smtp"},
    )
    row = db.scalar(select(Mailbox).with_for_update())
    if body.password:
        password = body.password.get_secret_value().strip()
        if fields["host"] == "smtp.gmail.com":
            # Google shows app passwords in groups separated by spaces.
            password = "".join(password.split())
        if not re.fullmatch(r"[ -~]{1,1024}", password):
            raise HTTPException(422, "Invalid mailbox password")
        fields["ciphertext"] = encrypt(wid, "smtp", password)
    elif (
        row is None
        or any(getattr(row, key) != fields[key] for key in ("host", "port", "username"))
        or fields["imap_host"] not in (None, row.imap_host)
    ):
        # Never send a saved password to a different server.
        raise HTTPException(422, "Enter the mailbox password")
    if row is None:
        row = Mailbox(workspace_id=wid)
        db.add(row)
    elif any(
        getattr(row, key) != fields[key]
        for key in ("from_address", "from_name", "postal_address")
    ):
        cancel(db, "The sender changed after approval")
    for key, value in fields.items():
        setattr(row, key, value)
    row.error = None
    db.commit()
    return row


@mailbox.delete("", status_code=204)
def remove_mailbox(db: Database):
    row = connected(db, lock=True)
    cancel(db, "The mailbox was disconnected")
    db.delete(row)
    db.commit()


@mailbox.post("/test")
def test_mailbox(db: Database) -> dict:
    row = connected(db, lock=True)
    if enabled(db):
        return {"sent": False, "test_mode": True}
    now = clock(db)
    if row.next_send > now:
        raise HTTPException(409, "Wait a minute between emails, then try again")
    login = {
        "host": row.host,
        "port": row.port,
        "imap_host": row.imap_host,
        "username": row.username,
        "password": decrypt(row),
        "from_address": row.from_address,
    }
    link = unsubscribe_link(origin(), workspace_id(db), row.from_address)
    message = build(
        row.from_name,
        row.from_address,
        row.from_address,
        "Test email from Open Prospect",
        "Your mailbox is connected." + footer(row.postal_address, link),
        link,
    )
    row.next_send = now + SPACING
    db.commit()
    status, reason = transmit(login, row.from_address, message)
    if status in ("sent", "blocked"):
        row.error = reason
        db.commit()
    if status != "sent":
        raise HTTPException(502, reason)
    if row.imap_host:
        try:
            leave(sign_in(login))
        except UNREADABLE:
            raise HTTPException(
                502,
                "The test email was sent, but the incoming mail server could not be "
                "opened. Follow-ups wait until it works",
            ) from None
    return {"sent": True, "test_mode": False}


def person(auth: Auth):
    if auth and auth[1] != "session":
        raise HTTPException(403, "Only a signed-in person can approve emails")


class FollowUp(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    wait_days: int = Field(ge=1, le=60)
    body: Text = Field(min_length=1, max_length=20000)


class EmailDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    recipient_field: str | None = None
    recipient_column_id: int | None = None
    subject: Line = Field(min_length=1, max_length=300)
    body: Text = Field(min_length=1, max_length=20000)
    row_ids: list[int] = Field(min_length=1, max_length=500)
    # Sent in the same thread, each only if nobody replied to the ones before.
    follow_ups: list[FollowUp] = Field(default_factory=list, max_length=4)


class ApprovedEmails(EmailDraft):
    approval: str = Field(min_length=64, max_length=64)


class RenderedFollowUp(BaseModel):
    wait_days: int
    body: str


class RenderedEmail(BaseModel):
    row_id: int
    to: str
    subject: str
    body: str
    follow_ups: list[RenderedFollowUp]


class SkippedRow(BaseModel):
    row_id: int
    reason: str


class EmailPreview(BaseModel):
    from_name: str
    from_address: str
    test_mode: bool
    emails: list[RenderedEmail]
    skipped: list[SkippedRow]
    approval: str


def words(value):
    """Return what a placeholder shows, or an empty string if there is nothing to show."""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, list):
        parts = [words(item) for item in value]
        return ", ".join(parts) if all(parts) else ""
    if not isinstance(value, str | int | float):
        return ""
    shown = str(value).strip()
    return shown if any(c.isprintable() and not c.isspace() for c in shown) else ""


def sources(db, table, body):
    """Check the recipient source and placeholders. Return the columns to read by name."""
    columns = {
        c.name: c.id for c in db.scalars(select(Column).filter_by(table_id=table.id))
    }
    if (body.recipient_field is None) == (body.recipient_column_id is None):
        raise HTTPException(422, "Choose one recipient field or contacts column")
    allowed = {*table.input_fields, *columns}
    if body.recipient_field is None:
        if body.recipient_column_id not in columns.values():
            raise HTTPException(422, "Choose an existing contacts column")
        allowed |= {"contact.name", "contact.first_name", "contact.title"}
    elif body.recipient_field not in table.input_fields:
        raise HTTPException(422, "Choose an existing recipient field")
    template = "\n".join([body.subject, body.body, *(f.body for f in body.follow_ups)])
    names = {name.strip() for name in PLACEHOLDER.findall(template)}
    if unknown := sorted(names - allowed):
        raise HTTPException(422, "Unknown placeholder: " + unknown[0])
    rest = PLACEHOLDER.sub("", template)
    if "{{" in rest or "}}" in rest:
        raise HTTPException(422, "Finish or remove the incomplete {{placeholder}}")
    return columns, names


def render(db, table, box, body):
    test_mode = enabled(db, lock=True)
    if not test_mode:
        origin()  # Without a public address, unsubscribe links cannot work.
    if body.follow_ups and not box.imap_host:
        raise HTTPException(
            422,
            "Add your incoming mail server to the mailbox first, "
            "so follow-ups stop when someone replies",
        )
    columns, names = sources(db, table, body)
    rows = db.scalars(
        select(Row)
        .where(Row.table_id == table.id, Row.id.in_(body.row_ids))
        .order_by(Row.id)
    ).all()
    if len(rows) != len(set(body.row_ids)):
        raise HTTPException(422, "Choose rows from this table")
    label = {number: name for name, number in columns.items()}
    values = {row.id: dict(row.inputs) for row in rows}
    for row_id, column_id, value in db.execute(
        select(Cell.row_id, Cell.column_id, CellRun.value)
        .join(CellRun, CellRun.id == Cell.latest_run_id)
        .where(CellRun.table_id == table.id, Cell.row_id.in_(values))
    ):
        values[row_id][label[column_id]] = value
    opted_out = set(db.scalars(select(OptOut.address)))
    emailed = set(
        db.scalars(
            select(Email.address).where(
                Email.table_id == table.id,
                Email.message_hash == content_hash([body.subject, body.body]),
                Email.test_mode == test_mode,
                Email.status.not_in(("failed", "cancelled")),
            )
        )
    )
    emails, skipped, chosen = [], [], set()

    def one(row):
        data = values[row.id]
        if body.recipient_field is None:
            people = data.get(label[body.recipient_column_id])
            contact = people[0] if isinstance(people, list) and people else None
            contact = contact if isinstance(contact, dict) else {}
            to, name = contact.get("email"), words(contact.get("name"))
            data["contact.name"] = name
            data["contact.first_name"] = name.split()[0] if name else ""
            data["contact.title"] = contact.get("title")
        else:
            to = data.get(body.recipient_field)
        if not isinstance(to, str) or not to.strip():
            return "No email address"
        # Synthetic contacts use a reserved domain that is never valid for a live email.
        if not (test_mode and to.endswith("@example.invalid")):
            try:
                to = address(to)
            except ValueError:
                return "Invalid email address"
        if to in opted_out:
            return "Opted out"
        if to in emailed:
            return "Already emailed from this table with this message"
        if to in chosen:
            return "Another selected row has the same address"
        shown = {name: words(data.get(name)) for name in names}
        if missing := sorted(name for name in names if not shown[name]):
            return "Missing value for " + ", ".join(missing)
        subject, *messages = (
            PLACEHOLDER.sub(lambda match: shown[match[1].strip()], part)
            for part in (body.subject, body.body, *(f.body for f in body.follow_ups))
        )
        if any("{{" in part for part in (subject, *messages)):
            return "A value contains an unfilled {{placeholder}}"
        if LINE_BREAK.search(subject):
            return "A value in the subject contains a line break"
        if any(CONTROL.search(message) for message in messages):
            return "A value contains characters that are not plain text"
        if len(subject) > 300 or any(len(message) > 20000 for message in messages):
            return "The email is too long"
        chosen.add(to)
        end = footer(box.postal_address, LINK)
        emails.append(
            {
                "row_id": row.id,
                "to": to,
                "subject": subject,
                "body": messages[0] + end,
                "follow_ups": [
                    {"wait_days": follow_up.wait_days, "body": message + end}
                    for follow_up, message in zip(body.follow_ups, messages[1:])
                ],
            }
        )
        return None

    for row in rows:
        if reason := one(row):
            skipped.append({"row_id": row.id, "reason": reason})
    result = {
        "from_name": box.from_name,
        "from_address": box.from_address,
        "test_mode": test_mode,
        "emails": emails,
        "skipped": skipped,
    }
    draft = body.model_dump(exclude={"approval"})
    result["approval"] = content_hash([table.id, draft, result])
    return result


def known_table(db, table_id):
    table = db.get(Table, table_id, populate_existing=True)
    if table is None:
        raise HTTPException(404, "Unknown table")
    return table


@router.post("/tables/{table_id}/emails/preview", response_model=EmailPreview)
def preview_emails(table_id: int, body: EmailDraft, db: Database):
    return render(db, known_table(db, table_id), connected(db), body)


@router.post(
    "/tables/{table_id}/emails", status_code=201, dependencies=[Depends(person)]
)
def send_emails(table_id: int, body: ApprovedEmails, db: Database) -> dict:
    table = editable(db, table_id)
    # The lock also makes two approvals take turns, so neither misses the other's emails.
    box = connected(db, lock=True)
    result = render(db, table, box, body)
    if result["approval"] != body.approval:
        raise HTTPException(409, "Something changed since the preview. Preview again")
    if not result["emails"]:
        raise HTTPException(422, "There are no emails to send")
    test_mode, wid = result["test_mode"], workspace_id(db)
    now = clock(db) if test_mode else None
    first_emails, following, count = [], [], 0
    for item in result["emails"]:
        link = LINK if test_mode else unsubscribe_link(origin(), wid, item["to"])
        steps = [{"wait_days": None, "body": item["body"]}, *item["follow_ups"]]
        for step, part in enumerate(steps):
            identity = [body.subject, body.body] + ([step] if step else [])
            again = step and not item["subject"].lower().startswith("re:")
            email = Email(
                table_id=table_id,
                row_id=item["row_id"],
                message_hash=content_hash(identity),
                test_mode=test_mode,
                address=item["to"],
                subject="Re: " + item["subject"] if again else item["subject"],
                # The link is always the last thing in the body.
                body=part["body"].rsplit(LINK, 1)[0] + link + "\n",
                unsubscribe_url=link,
                status="sent" if test_mode else "queued",
                attempted_at=now,
                step=step,
                wait_days=part["wait_days"],
            )
            if step:
                email.next_attempt = null()  # None would mean the default, now.
                following.append((first_emails[-1], email))
            else:
                first_emails.append(email)
            count += 1
    db.add_all(first_emails)
    db.flush()
    for first, email in following:
        first.thread_id = email.thread_id = first.id
        db.add(email)
    db.commit()
    return {
        "queued": 0 if test_mode else count,
        "test_sent": count if test_mode else 0,
    }


Status = Literal["queued", "sending", "sent", "unknown", "failed", "cancelled"]


class EmailInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    row_id: int
    address: str
    subject: str
    body: str
    status: Status
    reason: str | None
    test_mode: bool
    attempts: int
    created_at: datetime
    attempted_at: datetime | None
    next_attempt: datetime | None
    step: int
    wait_days: int | None


@router.get("/tables/{table_id}/emails", response_model=list[EmailInfo])
def list_emails(
    table_id: int, db: Database, page: Paging, status: Status | None = None
):
    known_table(db, table_id)
    query = select(Email).filter_by(table_id=table_id, test_mode=enabled(db))
    if status:
        query = query.filter_by(status=status)
    return page.trim(db.scalars(page.query(query.order_by(Email.id.desc()))).all())


class CancelEmails(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email_ids: list[int] | None = Field(None, min_length=1, max_length=500)


@router.post("/tables/{table_id}/emails/cancel")
def cancel_emails(table_id: int, body: CancelEmails, db: Database) -> dict:
    known_table(db, table_id)
    chosen = [Email.table_id == table_id]
    if body.email_ids is not None:
        chosen.append(Email.id.in_(body.email_ids))
    count = cancel(db, "Cancelled", *chosen)
    db.commit()
    return {"cancelled": count}


class EmailAddress(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: Annotated[str, Field(max_length=254), AfterValidator(address)]


@router.post("/emails/replied")
def mark_replied(body: EmailAddress, db: Database) -> dict:
    count = cancel(db, "Replied", Email.address == body.email)
    db.commit()
    return {"cancelled": count}


class OptOutInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    address: str
    source: str
    created_at: datetime


@router.get("/opt-outs", response_model=list[OptOutInfo])
def list_opt_outs(db: Database, page: Paging):
    return page.trim(
        db.scalars(page.query(select(OptOut).order_by(OptOut.id.desc()))).all()
    )


@router.post("/opt-outs", status_code=201, response_model=OptOutInfo)
def add_opt_out(body: EmailAddress, db: Database):
    opt_out(db, body.email, "added")
    return db.scalar(select(OptOut).filter_by(address=body.email))


@router.delete(
    "/opt-outs/{opt_out_id}", status_code=204, dependencies=[Depends(manage)]
)
def remove_opt_out(opt_out_id: int, db: Database):
    row = db.get(OptOut, opt_out_id, populate_existing=True)
    if row is None:
        raise HTTPException(404, "Unknown opt-out")
    db.delete(row)
    db.commit()


def page(content, status=200):
    return HTMLResponse(
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width"><title>Unsubscribe</title>'
        '<body style="font:18px sans-serif;max-width:30rem;margin:4rem auto;padding:0 1rem">'
        + content,
        status,
        headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "X-Robots-Tag": "noindex",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'",
        },
    )


INVALID = "<p>This unsubscribe link is not valid.</p>"


@unsubscribe.get("/{token}", response_class=HTMLResponse)
def unsubscribe_page(token: str):
    # Mail scanners open links, so opening one must not unsubscribe anybody.
    if read_token(token) is None:
        return page(INVALID, 404)
    return page(
        "<p>Stop receiving emails from this sender?</p>"
        '<form method="post"><button>Unsubscribe</button></form>'
    )


@unsubscribe.post("/{token}", response_class=HTMLResponse)
def confirm_unsubscribe(token: str, db: Database):
    found = read_token(token)
    if found is None:
        return page(INVALID, 404)
    wid, person_address = found
    with workspace_scope(db, wid):
        opt_out(db, person_address, "unsubscribed")
    return page("<p>You are unsubscribed. You will not get more emails.</p>")
