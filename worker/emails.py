"""Send one approved email. Commit the intent first, so a crash can never repeat it."""

from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from shared.credentials import CredentialError
from shared.integrations import decrypt
from shared.mail import SPACING, UNSURE, build, clock, transmit
from shared.models import Email, Mailbox, OptOut, Workspace
from shared.sandbox import enabled
from shared.workspaces import workspace_scope

ATTEMPTS = 4


def ready(now):
    """A live mailbox with work, no email in progress, its pause over and quota left."""
    own = Email.workspace_id == Mailbox.workspace_id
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
    mailbox = db.scalar(ready(now))
    if mailbox is None:
        return False, None
    with workspace_scope(db, mailbox.workspace_id):
        if enabled(db, lock=True):
            return False, None
        email = db.scalar(
            select(Email)
            .where(Email.status == "queued", Email.next_attempt <= now)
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
            password = decrypt(mailbox)
        except CredentialError:
            mailbox.error = "Enter the mailbox password again."
            db.flush()
            return True, None
        email.status, email.attempted_at = "sending", now
        mailbox.next_send = now + SPACING
        db.flush()
        return True, {
            "email_id": email.id,
            "workspace_id": mailbox.workspace_id,
            "mailbox_id": mailbox.id,
            "host": mailbox.host,
            "port": mailbox.port,
            "username": mailbox.username,
            "password": password,
            "from_name": mailbox.from_name,
            "from_address": mailbox.from_address,
        }


def attempt(db, job):
    email = db.scalar(
        select(Email).filter_by(id=job["email_id"], status="sending").with_for_update()
    )
    if email is None:
        return None
    status, reason = transmit(
        job,
        email.address,
        build(
            job["from_name"],
            job["from_address"],
            email.address,
            email.subject,
            email.body,
            email.unsubscribe_url,
        ),
    )
    now = clock(db)
    email.status, email.reason, email.attempted_at = status, reason, now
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
