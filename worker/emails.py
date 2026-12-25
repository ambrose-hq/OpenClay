"""Send one approved email. Commit the intent first, so a crash can never repeat it."""

from datetime import timedelta

from sqlalchemy import and_, func, select, update
from sqlalchemy.orm import Session

from shared.credentials import CredentialError
from shared.inbox import UNREADABLE, answered
from shared.integrations import decrypt
from shared.mail import SPACING, UNSURE, build, cancel, clock, end_threads, transmit
from shared.models import Email, Mailbox, OptOut, Workspace
from shared.sandbox import enabled
from shared.workspaces import workspace_scope

ATTEMPTS = 4
REPLIED = "They replied, or the email bounced"
WAITING = "Your mailbox could not be opened to look for a reply. Trying again soon."


def ready(now):
    """A live mailbox with work, no email in progress, its pause over and quota left."""
    own = and_(
        Email.workspace_id == Mailbox.workspace_id,
        Email.from_address == Mailbox.from_address,
    )
    due = select(Email.id).where(
        own, Email.status == "queued", Email.next_attempt <= now
    )
    busy = select(Email.id).where(
        own,
        ~Email.test_mode,
        (Email.status == "sending") | (Email.attempted_at > now - SPACING),
    )
    used = select(func.count(Email.id)).where(
        own,
        ~Email.test_mode,
        Email.status.in_(("sending", "sent", "unknown")),
        Email.attempted_at > now - timedelta(days=1),
    )
    return (
        select(Mailbox)
        .join(Workspace, Workspace.id == Mailbox.workspace_id)
        .where(
            ~Workspace.test_mode,
            Mailbox.error.is_(None),
            Mailbox.next_send <= now,
            due.exists(),
            ~busy.exists(),
            used.scalar_subquery() < Mailbox.daily_limit,
        )
        .order_by(Mailbox.next_send, Mailbox.id)
        .limit(1)
        .with_for_update(of=Mailbox, skip_locked=True)
    )


def login_for(mailbox):
    """What a connection needs. Raises CredentialError when the password is unreadable."""
    return {
        "mailbox_id": mailbox.id,
        "workspace_id": mailbox.workspace_id,
        "host": mailbox.host,
        "port": mailbox.port,
        "imap_host": mailbox.imap_host,
        "username": mailbox.username,
        "password": decrypt(mailbox),
        "from_name": mailbox.from_name,
        "from_address": mailbox.from_address,
    }


def claim(db):
    """Return whether there was work and the details of an email now marked as sending."""
    now = clock(db)
    # A sender locks its email for the whole attempt. Without a lock, its process died.
    db.execute(
        update(Email)
        .where(
            Email.id.in_(
                select(Email.id)
                .where(Email.status == "sending", Email.attempted_at < now - SPACING)
                .with_for_update(skip_locked=True)
            )
        )
        .values(status="unknown", reason=UNSURE)
        .execution_options(synchronize_session=False)
    )
    end_threads(db)
    mailbox = db.scalar(ready(now))
    if mailbox is None:
        return False, None
    with workspace_scope(db, mailbox.workspace_id):
        if enabled(db, lock=True):
            return False, None
        email = db.scalar(
            select(Email)
            .where(
                Email.status == "queued",
                Email.next_attempt <= now,
                Email.from_address == mailbox.from_address,
            )
            .order_by(Email.next_attempt, Email.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if email is None:
            return False, None
        if db.scalar(select(OptOut.id).filter_by(address=email.address)):
            email.status, email.reason = "cancelled", "Opted out"
            db.flush()
            return True, None
        try:
            login = login_for(mailbox)
        except CredentialError:
            mailbox.error = "Enter the mailbox password again."
            db.flush()
            return True, None
        email.status, email.attempted_at = "sending", now
        mailbox.next_send = now + SPACING
        db.flush()
        return True, {"email_id": email.id, **login}


def hold(db, job, email, earlier):
    """Stop a follow-up after an answer. Without a way to know, keep it waiting."""
    try:
        stop = answered(
            job,
            email.address,
            earlier[0].attempted_at,
            [e.message_id for e in earlier],
        )
    except UNREADABLE:
        email.status, email.reason = "queued", WAITING
        email.next_attempt = clock(db) + timedelta(minutes=30)
        db.flush()
        return True
    if stop:
        email.status, email.reason = "cancelled", REPLIED
        db.flush()
        cancel(db, REPLIED, Email.address == email.address)
    return stop


def attempt(db, job):
    email = db.scalar(
        select(Email).filter_by(id=job["email_id"], status="sending").with_for_update()
    )
    if email is None:
        return None
    earlier = []
    if email.step:
        earlier = db.scalars(
            select(Email)
            .where(Email.thread_id == email.thread_id, Email.step < email.step)
            .order_by(Email.step)
        ).all()
        if hold(db, job, email, earlier):
            return None
    message = build(
        job["from_name"],
        job["from_address"],
        email.address,
        email.subject,
        email.body,
        email.unsubscribe_url,
        [e.message_id for e in earlier],
    )
    status, reason = transmit(job, email.address, message)
    now = clock(db)
    email.status, email.reason, email.attempted_at = status, reason, now
    email.message_id = message["Message-ID"]
    if status == "sent" and email.thread_id:
        following = db.scalar(
            select(Email).filter_by(
                thread_id=email.thread_id, step=email.step + 1, status="queued"
            )
        )
        if following:
            following.next_attempt = now + timedelta(days=following.wait_days)
    if status == "blocked":
        email.status = "queued"
    elif status == "retry":
        email.attempts += 1
        email.status = "queued" if email.attempts < ATTEMPTS else "failed"
        email.next_attempt = now + timedelta(minutes=5 * 2 ** (email.attempts - 1))
    db.flush()
    return reason if status == "blocked" else None


def send_one(db):
    def separate():
        return Session(db.get_bind(), join_transaction_mode="create_savepoint")

    with separate() as intent, intent.begin():
        worked, job = claim(intent)
    if job is None:
        return worked
    wid = job["workspace_id"]
    with separate() as sending, sending.begin(), workspace_scope(sending, wid):
        problem = attempt(sending, job)
    if problem:
        # Hold the remaining emails until the owner fixes or tests the mailbox.
        with workspace_scope(db, wid):
            db.execute(
                update(Mailbox)
                .where(Mailbox.id == job["mailbox_id"])
                .values(error=problem)
            )
    return True
