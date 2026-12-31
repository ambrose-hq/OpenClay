"""Look for replies and bounces to sent emails, for each campaign's results."""

from datetime import timedelta

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session, aliased

from shared.credentials import CredentialError
from shared.inbox import UNREADABLE, outcomes
from shared.mail import cancel, clock, opt_out
from shared.models import Email, Mailbox, Workspace
from shared.workspaces import workspace_scope
from worker.emails import login_for

EVERY = timedelta(minutes=30)
WINDOW = timedelta(days=30)


def open_threads(now):
    """First emails of threads that lately reached someone.

    One with an answer stays open, because the person can still ask to stop.
    """
    later = aliased(Email)
    return (
        Email.step == 0,
        Email.status.in_(("sent", "unknown")),
        ~Email.test_mode,
        Email.bounced_at.is_(None),
        Email.unsubscribed_at.is_(None),
        or_(
            Email.attempted_at > now - WINDOW,
            select(later.id)
            .where(
                later.workspace_id == Email.workspace_id,
                later.thread_id == Email.thread_id,
                later.attempted_at > now - WINDOW,
            )
            .exists(),
        ),
    )


def claim(db):
    """Return whether there was work, and what to look for in one mailbox."""
    now = clock(db)
    box = db.scalar(
        select(Mailbox)
        .join(Workspace, Workspace.id == Mailbox.workspace_id)
        .where(
            ~Workspace.test_mode,
            Mailbox.error.is_(None),
            Mailbox.imap_host.is_not(None),
            Mailbox.next_check <= now,
            select(Email.id)
            .where(
                Email.workspace_id == Mailbox.workspace_id,
                Email.from_address == Mailbox.from_address,
                *open_threads(now),
            )
            .exists(),
        )
        .order_by(Mailbox.next_check, Mailbox.id)
        .limit(1)
        .with_for_update(of=Mailbox, skip_locked=True)
    )
    if box is None:
        return False, None
    box.next_check = now + EVERY
    with workspace_scope(db, box.workspace_id):
        db.flush()
        try:
            login = login_for(box)
        except CredentialError:
            return True, None
        first = db.scalars(
            select(Email).where(
                Email.from_address == box.from_address, *open_threads(now)
            )
        ).all()
        ids = {email.id: [email.message_id] for email in first}
        for thread, message_id in db.execute(
            select(Email.thread_id, Email.message_id).where(
                Email.thread_id.in_(ids),
                Email.step > 0,
                Email.message_id.is_not(None),
            )
        ):
            ids[thread].append(message_id)
        return True, {
            "login": login,
            "own": set(db.scalars(select(Mailbox.from_address))),
            "started": now,
            "since": box.checked_at or min(email.attempted_at for email in first),
            "threads": {e.id: (e.address, e.attempted_at, ids[e.id]) for e in first},
        }


def check_one(db):
    def separate():
        return Session(db.get_bind(), join_transaction_mode="create_savepoint")

    with separate() as intent, intent.begin():
        worked, job = claim(intent)
    if job is None:
        return worked
    login = job["login"]
    try:
        found, stopped = outcomes(login, job["own"], job["since"], job["threads"])
    except UNREADABLE:
        return True  # The next check starts from the same moment.
    for address in sorted(stopped):
        with separate() as saving, workspace_scope(saving, login["workspace_id"]):
            opt_out(saving, address, "unsubscribed")
    with separate() as saving, saving.begin():
        with workspace_scope(saving, login["workspace_id"]):
            for what, reason in (
                ("replied", "They replied"),
                ("bounced", "The email bounced"),
            ):
                keys = [key for key, outcome in found.items() if outcome == what]
                if not keys:
                    continue
                noted = getattr(Email, what + "_at")
                people = saving.scalars(
                    update(Email)
                    .where(Email.id.in_(keys), noted.is_(None))
                    .values({noted: job["started"]})
                    .returning(Email.address)
                    .execution_options(synchronize_session=False)
                ).all()
                cancel(saving, reason, Email.address.in_(people))
            saving.execute(
                update(Mailbox)
                .where(Mailbox.id == login["mailbox_id"])
                .values(checked_at=job["started"])
            )
    return True
