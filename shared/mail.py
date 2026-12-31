"""Send from a workspace's own mailbox over a pinned, verified connection."""

import json
import smtplib
import socket
import ssl
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import EmailPolicy
from email.utils import make_msgid
from urllib.parse import quote

from cryptography.fernet import InvalidToken
from sqlalchemy import case, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import aliased

from shared.credentials import cipher
from shared.hooks import public
from shared.integrations import encrypt
from shared.models import Email, OptOut
from shared.workspaces import workspace_id

SPACING = timedelta(seconds=60)
UNSURE = "The connection was lost while sending. The email may have been delivered, so it will not be sent again."


def clock(db):
    """One clock for every worker process."""
    return db.scalar(select(func.clock_timestamp()))


def resolve(host):
    addresses = [
        entry[4][0] for entry in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    ]
    if not addresses or not all(public(address) for address in addresses):
        raise ValueError
    return addresses[0]


def unsubscribe_link(origin, wid, address):
    token = encrypt(wid, "unsubscribe", address).decode()
    return f"{origin}/api/v1/unsubscribe/{token}"


def read_token(token):
    """Return the workspace and address, or None for a forged or damaged token."""
    try:
        wid, purpose, address = json.loads(cipher().decrypt(token))
    except (InvalidToken, ValueError, TypeError):
        return None
    return (wid, address) if purpose == "unsubscribe" else None


def footer(postal_address, link):
    """How to opt out, at the end of an email. Without a link, by replying "stop"."""
    how = f"Unsubscribe: {link}" if link else 'Reply "stop" and I won\'t email you again.'
    return f"\n\n--\n{postal_address}\n{how}\n"


class Policy(EmailPolicy):
    def fold_binary(self, name, value):
        # Default folding encodes a long URL, which breaks one-click unsubscribe.
        if name == "List-Unsubscribe":
            return f"{name}: {value}{self.linesep}".encode("ascii")
        return super().fold_binary(name, value)


def build(from_name, from_address, to, subject, body, link, earlier=()):
    message = EmailMessage(policy=Policy(cte_type="7bit"))
    message["From"] = Address(from_name, addr_spec=from_address)
    message["To"] = to
    message["Subject"] = subject
    message["Date"] = datetime.now(UTC)
    message["Message-ID"] = make_msgid(domain=from_address.split("@")[1])
    if earlier:
        message["In-Reply-To"] = earlier[-1]
        message["References"] = " ".join(earlier)
    if link:
        message["List-Unsubscribe"] = f"<{link}>"
        message["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    else:
        stop = f"mailto:{quote(from_address, safe='@')}?subject=stop"
        message["List-Unsubscribe"] = f"<{stop}>"
    message.set_content(body)
    return message


def connect(login):
    context = ssl.create_default_context()
    if login["port"] == 465:
        smtp = smtplib.SMTP_SSL(timeout=20, context=context)
    else:
        smtp = smtplib.SMTP(timeout=20)
    # Connect to the checked address while verifying TLS against the original hostname.
    smtp._host = login["host"]
    try:
        code, _ = smtp.connect(resolve(login["host"]), login["port"])
        if code != 220:
            raise smtplib.SMTPConnectError(code, "")
        if login["port"] == 587:
            smtp.starttls(context=context)
        smtp.login(login["username"], login["password"])
    except BaseException:
        smtp.close()
        raise
    return smtp


def not_connected(error):
    if isinstance(error, smtplib.SMTPAuthenticationError) and error.smtp_code >= 500:
        return "blocked", "The mail server refused the username or password."
    if isinstance(error, smtplib.SMTPResponseException):
        temporary = 400 <= error.smtp_code < 500
    elif isinstance(error, smtplib.SMTPException):
        temporary = isinstance(error, smtplib.SMTPServerDisconnected)
    else:
        temporary = isinstance(error, OSError) and not isinstance(
            error, ssl.SSLCertVerificationError
        )
    if temporary:
        return "retry", "The mail server could not be reached."
    return "blocked", "A secure sign-in to this mail server is not possible."


def refused(code, what):
    if 400 <= code < 500:
        return "retry", f"The mail server asked to try again later ({code})."
    if 500 <= code < 600:
        return "failed", f"The mail server refused the {what} ({code})."
    return "unknown", UNSURE


def transmit(login, to, message):
    """Return an outcome and a safe reason, never the server's own words.

    sent, failed: final. retry: certainly not accepted. unknown: possibly accepted.
    blocked: the mailbox itself needs attention, so no email can go out.
    """
    try:
        smtp = connect(login)
    except (OSError, ValueError) as error:
        return not_connected(error)
    try:
        smtp.send_message(message, login["from_address"], [to])
    except smtplib.SMTPRecipientsRefused as error:
        return refused(error.recipients[to][0], "recipient")
    except smtplib.SMTPSenderRefused as error:
        return refused(error.smtp_code, "from address")
    except smtplib.SMTPDataError as error:
        return refused(error.smtp_code, "message")
    except OSError:
        return "unknown", UNSURE
    finally:
        # The outcome is already decided. A failed goodbye must not change it.
        with suppress(OSError):
            smtp.quit()
        smtp.close()
    return "sent", None


def end_threads(db):
    """Cancel follow-ups to an email that was cancelled, refused or perhaps never sent."""
    earlier = aliased(Email)
    db.execute(
        update(Email)
        .where(
            Email.status == "queued",
            Email.step > 0,
            select(earlier.id)
            .where(
                earlier.workspace_id == Email.workspace_id,
                earlier.thread_id == Email.thread_id,
                earlier.step < Email.step,
                earlier.status.in_(("failed", "unknown", "cancelled")),
            )
            .exists(),
        )
        .values(status="cancelled", reason="The email before it did not go out")
        .execution_options(synchronize_session=False)
    )


def cancel(db, reason, *conditions):
    """Cancel queued emails, waiting for one being sent in case it goes back to the queue."""
    states = db.scalars(
        update(Email)
        .where(Email.status.in_(("queued", "sending")), *conditions)
        .values(
            # Still "sending" once unlocked means its worker died part way.
            status=case((Email.status == "queued", "cancelled"), else_="unknown"),
            reason=case((Email.status == "queued", reason), else_=UNSURE),
        )
        .returning(Email.status)
        .execution_options(synchronize_session=False)
    ).all()
    end_threads(db)
    return states.count("cancelled")


def record(db, address, what):
    """Note what a person did on the last email that reached them."""
    last = (
        select(Email.id)
        .where(
            Email.workspace_id == workspace_id(db),
            Email.address == address,
            Email.step == 0,
            Email.status == "sent",
            ~Email.test_mode,
        )
        .order_by(Email.attempted_at.desc())
        .limit(1)
    )
    db.execute(
        update(Email)
        .where(Email.id == last.scalar_subquery(), getattr(Email, what).is_(None))
        .values({what: func.now()})
        .execution_options(synchronize_session=False)
    )


def opt_out(db, address, source):
    db.execute(
        insert(OptOut)
        .values(workspace_id=workspace_id(db), address=address, source=source)
        .on_conflict_do_nothing()
    )
    # Record it first. Cancelling can wait for an email that is being sent.
    db.commit()
    if source == "unsubscribed":
        record(db, address, "unsubscribed_at")
    cancel(db, "Opted out", Email.address == address)
    db.commit()
