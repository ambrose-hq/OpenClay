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
    model_validator,
)
from sqlalchemy import func, null, or_, select, text

from api.auth import Auth, Database, origin
from api.columns import editable
from api.grid import rejected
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
    record,
    resolve,
    transmit,
    unsubscribe_link,
)
from shared.models import (
    Campaign,
    Cell,
    CellRun,
    Column,
    Email,
    Mailbox,
    OptOut,
    Row,
    Table,
)
from shared.runs import outdated
from shared.samples import sample_date
from shared.sandbox import enabled
from shared.workspaces import workspace_id, workspace_scope

mailbox = APIRouter(prefix="/v1", route_class=KeyRoute, dependencies=[Depends(manage)])
router = APIRouter(prefix="/v1")
unsubscribe = APIRouter(prefix="/v1/unsubscribe")

MOST_MAILBOXES = 20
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
    # How people opt out: with a link in the email, or by replying "stop" to it.
    opt_out: Literal["link", "reply"] = "link"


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
    opt_out: Literal["link", "reply"]
    error: str | None


class ConnectedMailbox(MailboxInfo):
    id: int
    checked_at: datetime | None


def mailboxes(db, *, lock=False):
    """The workspace's mailboxes, the first one connected first."""
    query = select(Mailbox).order_by(Mailbox.id)
    rows = db.scalars(query.with_for_update() if lock else query).all()
    if not rows:
        raise HTTPException(404, "Connect a mailbox first")
    return rows


def one_mailbox(db, mailbox_id, *, lock=False):
    row = next((r for r in mailboxes(db, lock=lock) if r.id == mailbox_id), None)
    if row is None:
        raise HTTPException(404, "Unknown mailbox")
    return row


@mailbox.get("/mailbox", response_model=MailboxInfo)
def read_mailbox(db: Database):
    return mailboxes(db)[0]


@mailbox.get("/mailboxes", response_model=list[ConnectedMailbox])
def list_mailboxes(db: Database):
    return db.scalars(select(Mailbox).order_by(Mailbox.id)).all()


@mailbox.put("/mailbox", response_model=MailboxInfo)
def save_mailbox(body: NewMailbox, db: Database):
    return save(body, db, lambda rows: rows[0] if rows else None)


@mailbox.post("/mailboxes", status_code=201, response_model=ConnectedMailbox)
def add_mailbox(body: NewMailbox, db: Database):
    return save(body, db, lambda rows: None)


@mailbox.put("/mailboxes/{mailbox_id}", response_model=ConnectedMailbox)
def change_mailbox(mailbox_id: int, body: NewMailbox, db: Database):
    def chosen(rows):
        row = next((r for r in rows if r.id == mailbox_id), None)
        if row is None:
            raise HTTPException(404, "Unknown mailbox")
        return row

    return save(body, db, chosen)


def save(body, db, choose):
    fields = body.model_dump(exclude={"password"})
    fields["host"] = body.host.lower()
    if body.imap_host:
        fields["imap_host"] = body.imap_host.lower()
    elif fields["host"] == "smtp.gmail.com":
        fields["imap_host"] = "imap.gmail.com"
    if body.opt_out == "reply" and not fields["imap_host"]:
        raise HTTPException(
            422, "Add your incoming mail server first, so that a “stop” is seen"
        )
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
    rows = db.scalars(select(Mailbox).order_by(Mailbox.id).with_for_update()).all()
    row = choose(rows)
    if any(r is not row and r.from_address == body.from_address for r in rows):
        raise HTTPException(409, "This address is already connected")
    if row is None and len(rows) >= MOST_MAILBOXES:
        raise HTTPException(422, f"Connect at most {MOST_MAILBOXES} mailboxes")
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
        cancel(
            db,
            "The sender changed after approval",
            Email.from_address == row.from_address,
        )
    elif not fields["imap_host"]:
        cancel(
            db,
            "Nobody would see a “stop” in reply",
            Email.from_address == row.from_address,
            Email.unsubscribe_url == "",
        )
    for key, value in fields.items():
        setattr(row, key, value)
    row.error = None
    db.commit()
    return row


@mailbox.delete("/mailbox", status_code=204)
def remove_mailbox(db: Database):
    disconnect(db, mailboxes(db, lock=True)[0])


@mailbox.delete("/mailboxes/{mailbox_id}", status_code=204)
def remove_one_mailbox(mailbox_id: int, db: Database):
    disconnect(db, one_mailbox(db, mailbox_id, lock=True))


def disconnect(db, row):
    cancel(db, "The mailbox was disconnected", Email.from_address == row.from_address)
    db.delete(row)
    db.commit()


@mailbox.post("/mailbox/test")
def test_mailbox(db: Database) -> dict:
    return try_mailbox(db, mailboxes(db, lock=True)[0])


@mailbox.post("/mailboxes/{mailbox_id}/test")
def test_one_mailbox(mailbox_id: int, db: Database) -> dict:
    return try_mailbox(db, one_mailbox(db, mailbox_id, lock=True))


def try_mailbox(db, row):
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
    link = ""
    if row.opt_out == "link":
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


class Version(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    subject: Line = Field(min_length=1, max_length=300)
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
    # Another first email. Half the people get it instead, with the same follow-ups.
    second: Version | None = None
    # The mailboxes to share the sending between. Every working one by default.
    mailbox_ids: list[int] | None = Field(None, min_length=1, max_length=20)

    @model_validator(mode="after")
    def different(self):
        if self.second and (self.second.subject, self.second.body) == (
            self.subject,
            self.body,
        ):
            raise ValueError("Write two different versions")
        return self

    @property
    def versions(self):
        first = {"subject": self.subject, "body": self.body}
        return [first] + ([self.second.model_dump()] if self.second else [])


class ApprovedEmails(EmailDraft):
    approval: str = Field(min_length=64, max_length=64)


class RenderedFollowUp(BaseModel):
    wait_days: int
    body: str


class RenderedEmail(BaseModel):
    row_id: int
    from_name: str
    from_address: str
    version: Literal["A", "B"] | None
    to: str
    subject: str
    body: str
    follow_ups: list[RenderedFollowUp]
    opt_out: Literal["link", "reply"]
    # The columns whose answers it uses although they are out of date.
    outdated: list[str]
    # The columns whose answers it uses although the checker rejected their proof.
    weak: list[str]


class SkippedRow(BaseModel):
    row_id: int
    reason: str


class EmailPreview(BaseModel):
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
    template = "\n".join(
        [part for version in body.versions for part in version.values()]
        + [f.body for f in body.follow_ups]
    )
    names = {name.strip() for name in PLACEHOLDER.findall(template)}
    if unknown := sorted(names - allowed):
        raise HTTPException(422, "Unknown placeholder: " + unknown[0])
    rest = PLACEHOLDER.sub("", template)
    if "{{" in rest or "}}" in rest:
        raise HTTPException(422, "Finish or remove the incomplete {{placeholder}}")
    return columns, names


def chosen_mailboxes(boxes, body):
    if body.mailbox_ids is not None:
        chosen = [box for box in boxes if box.id in body.mailbox_ids]
        if len(chosen) != len(set(body.mailbox_ids)):
            raise HTTPException(422, "Choose mailboxes of this workspace")
    else:
        # A paused one would hold its share back while the others could send it.
        chosen = [box for box in boxes if not box.error] or boxes
    if body.follow_ups and not all(box.imap_host for box in chosen):
        raise HTTPException(
            422,
            "Add your incoming mail server to the mailbox first, "
            "so follow-ups stop when someone replies",
        )
    return chosen


def share(table, people, boxes, versions):
    """Give each person a version and a mailbox. The same people get the same ones.

    Half get each version, in an order that has nothing to do with the table's. Each
    mailbox takes a part of both halves, as large as its daily limit allows.
    """
    mixed = sorted(people, key=lambda to: content_hash([table.id, to]))
    used, given = dict.fromkeys(boxes, 0), {}
    for number, version in enumerate(versions):
        for to in mixed[number :: len(versions)]:
            box = min(boxes, key=lambda b: ((used[b] + 1) / b.daily_limit, b.id))
            used[box] += 1
            given[to] = version, box
    return given


def render(db, table, boxes, body):
    test_mode = enabled(db, lock=True)
    if not test_mode:
        origin()  # Without a public address, unsubscribe links cannot work.
    boxes = chosen_mailboxes(boxes, body)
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
    live, weak = {}, {}
    flagged = rejected(db, table.id, list(values))
    for row_id, column_id, value, proof, *result in db.execute(
        select(
            Cell.row_id,
            Cell.column_id,
            CellRun.value,
            CellRun.evidence_ids,
            CellRun.id,
            CellRun.change["kind"].astext,
            CellRun.recipe_version_hash,
        )
        .join(CellRun, CellRun.id == Cell.latest_run_id)
        .where(CellRun.table_id == table.id, Cell.row_id.in_(values))
    ):
        values[row_id][label[column_id]] = value
        live.setdefault(row_id, {})[column_id] = result
        if not flagged.isdisjoint(proof):
            weak.setdefault(row_id, []).append(column_id)
    old = outdated(db, table.id, rows, live, sample=bool(sample_date(db, table.id)))
    opted_out = set(db.scalars(select(OptOut.address)))
    # Someone who got one version must not get the other one later.
    same = Email.message_hash.in_(
        [content_hash([v["subject"], v["body"]]) for v in body.versions]
    )
    campaigns = select(Email.campaign_id).where(Email.table_id == table.id, same)
    emailed = set(
        db.scalars(
            select(Email.address).where(
                Email.table_id == table.id,
                or_(same, Email.campaign_id.in_(campaigns)),
                Email.step == 0,
                Email.test_mode == test_mode,
                Email.status.not_in(("failed", "cancelled")),
            )
        )
    )
    found, emails, skipped = {}, [], []

    def recipient(row):
        data = values[row.id]
        if body.recipient_field is None:
            people = data.get(label[body.recipient_column_id])
            contact = people[0] if isinstance(people, list) and people else None
            contact = contact if isinstance(contact, dict) else {}
            if contact.get("email_status") == "invalid":
                return "The address was checked and does not work"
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
        if to in found:
            return "Another selected row has the same address"
        shown = {name: words(data.get(name)) for name in names}
        if missing := sorted(name for name in names if not shown[name]):
            return "Missing value for " + ", ".join(missing)
        found[to] = row, shown
        return None

    def write(to, row, shown, version, box):
        parts = (*body.versions[version].values(), *(f.body for f in body.follow_ups))
        subject, *messages = (
            PLACEHOLDER.sub(lambda match: shown[match[1].strip()], part)
            for part in parts
        )
        if any("{{" in part for part in (subject, *messages)):
            return "A value contains an unfilled {{placeholder}}"
        if LINE_BREAK.search(subject):
            return "A value in the subject contains a line break"
        if any(CONTROL.search(message) for message in messages):
            return "A value contains characters that are not plain text"
        if len(subject) > 300 or any(len(message) > 20000 for message in messages):
            return "The email is too long"
        end = footer(box.postal_address, LINK if box.opt_out == "link" else "")
        # Not the names in the other version, which this person does not get.
        used = {name.strip() for part in parts for name in PLACEHOLDER.findall(part)}
        used.add(label.get(body.recipient_column_id))
        emails.append(
            {
                "row_id": row.id,
                "from_name": box.from_name,
                "from_address": box.from_address,
                "version": "AB"[version] if body.second else None,
                "to": to,
                "subject": subject,
                "body": messages[0] + end,
                "follow_ups": [
                    {"wait_days": follow_up.wait_days, "body": message + end}
                    for follow_up, message in zip(body.follow_ups, messages[1:])
                ],
                "opt_out": box.opt_out,
                "outdated": [
                    label[i] for i in old.get(row.id, []) if label[i] in used
                ],
                # Sorted, because the approval covers it and the cells come in any order.
                "weak": [
                    label[i] for i in sorted(weak.get(row.id, [])) if label[i] in used
                ],
            }
        )
        return None

    for row in rows:
        if reason := recipient(row):
            skipped.append({"row_id": row.id, "reason": reason})
    given = share(table, found, boxes, range(len(body.versions)))
    for to, (row, shown) in found.items():
        if reason := write(to, row, shown, *given[to]):
            skipped.append({"row_id": row.id, "reason": reason})
    result = {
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
    return render(db, known_table(db, table_id), mailboxes(db), body)


@router.post(
    "/tables/{table_id}/emails", status_code=201, dependencies=[Depends(person)]
)
def send_emails(table_id: int, body: ApprovedEmails, db: Database) -> dict:
    table = editable(db, table_id)
    # The lock also makes two approvals take turns, so neither misses the other's emails.
    result = render(db, table, mailboxes(db, lock=True), body)
    if result["approval"] != body.approval:
        raise HTTPException(409, "Something changed since the preview. Preview again")
    if not result["emails"]:
        raise HTTPException(422, "There are no emails to send")
    test_mode, wid = result["test_mode"], workspace_id(db)
    now = clock(db) if test_mode else None
    campaign = Campaign(table_id=table_id, test_mode=test_mode, versions=body.versions)
    db.add(campaign)
    db.flush()
    first_emails, following, count = [], [], 0
    for item in result["emails"]:
        linked = item["opt_out"] == "link"
        link = LINK if linked else ""
        if linked and not test_mode:
            link = unsubscribe_link(origin(), wid, item["to"])
        steps = [{"wait_days": None, "body": item["body"]}, *item["follow_ups"]]
        for step, part in enumerate(steps):
            text = body.versions[item["version"] == "B"]
            identity = [*text.values()] + ([step] if step else [])
            again = step and not item["subject"].lower().startswith("re:")
            email = Email(
                table_id=table_id,
                row_id=item["row_id"],
                message_hash=content_hash(identity),
                test_mode=test_mode,
                address=item["to"],
                subject="Re: " + item["subject"] if again else item["subject"],
                # A link is always the last thing in the body.
                body=part["body"].rsplit(LINK, 1)[0] + link + "\n"
                if linked
                else part["body"],
                unsubscribe_url=link,
                status="sent" if test_mode else "queued",
                attempted_at=now,
                step=step,
                wait_days=part["wait_days"],
                from_address=item["from_address"],
                campaign_id=campaign.id,
                version=item["version"],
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
    from_address: str
    campaign_id: int | None
    version: Literal["A", "B"] | None
    replied_at: datetime | None
    bounced_at: datetime | None
    unsubscribed_at: datetime | None


@router.get("/tables/{table_id}/emails", response_model=list[EmailInfo])
def list_emails(
    table_id: int, db: Database, page: Paging, status: Status | None = None
):
    known_table(db, table_id)
    query = select(Email).filter_by(table_id=table_id, test_mode=enabled(db))
    if status:
        query = query.filter_by(status=status)
    return page.trim(db.scalars(page.query(query.order_by(Email.id.desc()))).all())


class VersionResults(BaseModel):
    subject: str
    body: str
    waiting: int
    sent: int
    replied: int
    bounced: int
    unsubscribed: int


class CampaignInfo(BaseModel):
    id: int
    created_at: datetime
    test_mode: bool
    # Counts people, not follow-ups. A second version comes second.
    versions: list[VersionResults]
    # Whether replies and bounces can be seen, and the time up to which they were.
    replies_visible: bool
    replies_checked_at: datetime | None


@router.get("/tables/{table_id}/campaigns", response_model=list[CampaignInfo])
def list_campaigns(table_id: int, db: Database, page: Paging):
    known_table(db, table_id)
    query = select(Campaign).filter_by(table_id=table_id, test_mode=enabled(db))
    campaigns = page.trim(
        db.scalars(page.query(query.order_by(Campaign.id.desc()))).all()
    )

    def count(*conditions):
        return func.count().filter(*conditions)

    sent = Email.status == "sent"
    counts = {
        (campaign, version or "A"): numbers
        for campaign, version, *numbers in db.execute(
            select(
                Email.campaign_id,
                Email.version,
                count(Email.status.in_(("queued", "sending"))),
                count(sent),
                count(sent, Email.replied_at.is_not(None)),
                count(sent, Email.bounced_at.is_not(None)),
                count(sent, Email.unsubscribed_at.is_not(None)),
            )
            .where(Email.campaign_id.in_([c.id for c in campaigns]), Email.step == 0)
            .group_by(Email.campaign_id, Email.version)
        )
    }
    boxes = {box.from_address: box for box in db.scalars(select(Mailbox))}
    senders = {}
    for campaign, sender in db.execute(
        select(Email.campaign_id, Email.from_address)
        .where(Email.campaign_id.in_([c.id for c in campaigns]))
        .distinct()
    ):
        senders.setdefault(campaign, []).append(boxes.get(sender))

    def info(campaign):
        used = senders.get(campaign.id, [])
        visible = bool(used) and all(box and box.imap_host for box in used)
        checks = [box.checked_at for box in used] if visible else [None]
        return {
            "id": campaign.id,
            "created_at": campaign.created_at,
            "test_mode": campaign.test_mode,
            "versions": [
                version
                | dict(
                    zip(
                        ("waiting", "sent", "replied", "bounced", "unsubscribed"),
                        counts.get((campaign.id, name), [0] * 5),
                    )
                )
                for name, version in zip("AB", campaign.versions)
            ],
            "replies_visible": visible,
            "replies_checked_at": min(checks) if all(checks) else None,
        }

    return [info(campaign) for campaign in campaigns]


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
    record(db, body.email, "replied_at")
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
