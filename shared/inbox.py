"""Look in a workspace's own mailbox for answers to its emails. Nothing is changed or kept."""

import imaplib
import re
import socket
import ssl
import time
from contextlib import suppress
from datetime import timedelta
from email import message_from_bytes
from email.utils import getaddresses

from shared.mail import resolve

UNREADABLE = (imaplib.IMAP4.error, OSError, ValueError)
FOLDER = re.compile(rb'\(([^)]*)\) (?:"(?:[^"\\]|\\.)*"|NIL) (.+)', re.DOTALL)
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
HEADERS = "(INTERNALDATE BODY.PEEK[HEADER.FIELDS (FROM IN-REPLY-TO REFERENCES)])"
# A failure notice often names only the address, without linking to our email.
NOTICES = 'OR FROM "mailer-daemon" FROM "postmaster"'
WHOLE = "(INTERNALDATE BODY.PEEK[]<0.50000>)"
# The two mail servers' clocks can differ a little.
SLACK = timedelta(minutes=2)


class Inbox(imaplib.IMAP4_SSL):
    def _create_socket(self, timeout):
        # Connect to the checked address while verifying TLS against the original hostname.
        sock = socket.create_connection((resolve(self.host), self.port), timeout)
        return self.ssl_context.wrap_socket(sock, server_hostname=self.host)


def quoted(value):
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def ok(answer):
    status, data = answer
    if status != "OK":
        raise imaplib.IMAP4.error("refused")
    return data


def sign_in(login):
    if not login["imap_host"]:
        raise ValueError
    box = Inbox(
        login["imap_host"], 993, ssl_context=ssl.create_default_context(), timeout=20
    )
    try:
        box.login(login["username"], login["password"])
    except BaseException:
        box.shutdown()
        raise
    return box


def leave(box):
    with suppress(*UNREADABLE):
        box.logout()


def folders(box):
    """Return the folders an answer can be in, and whether each must be readable."""
    found = []
    for item in ok(box.list()):
        if isinstance(item, tuple):  # An unusual name arrives separately.
            item = item[0].rsplit(b" ", 1)[0] + b" " + quoted(item[1].decode()).encode()
        if item and (match := FOLDER.fullmatch(item)):
            flags = set(match[1].lower().split())
            if not flags & {b"\\noselect", b"\\nonexistent", b"\\sent", b"\\drafts"}:
                found.append((match[2].decode(), flags))
    everything = [name for name, flags in found if b"\\all" in flags]
    if everything:  # Gmail keeps all mail in one folder, except spam and deleted mail.
        rest = [name for name, flags in found if flags & {b"\\junk", b"\\trash"}]
        return [(everything[0], True)] + [(name, False) for name in rest]
    rest = [name for name, _ in found if name.strip('"').upper() != "INBOX"]
    return [("INBOX", True)] + [(name, False) for name in rest]


def answered(login, address, since, message_ids):
    """Whether the person wrote, or anything answered these emails, since then."""
    since -= SLACK
    day = since - timedelta(days=1)  # IMAP compares dates in the server's own zone.
    wanted = [f"FROM {quoted(address)}"]
    wanted += [f"HEADER {quoted('In-Reply-To')} {quoted(i)}" for i in message_ids]
    wanted += [f"HEADER References {quoted(i)}" for i in message_ids[:1]]
    query = "OR " * (len(wanted) - 1) + " ".join(wanted)
    recent = f"SINCE {day.day}-{MONTHS[day.month - 1]}-{day.year}"
    searches = [
        (f"{recent} {query}", HEADERS, lambda i: is_answer(i, *known)),
        (
            f"{recent} {NOTICES} TEXT {quoted(address)}",
            WHOLE,
            lambda i: is_bounce(i, address, since),
        ),
    ]
    known = login["from_address"], address, since, message_ids
    box = sign_in(login)
    try:
        for name, required in folders(box):
            status, _ = box.select(name, readonly=True)
            if status != "OK":
                if required:
                    raise imaplib.IMAP4.error("refused")
                continue
            for query, parts, matches in searches:
                hits = (ok(box.search(None, query))[0] or b"").split()
                if not hits:
                    continue
                for item in ok(box.fetch(b",".join(hits).decode(), parts)):
                    if isinstance(item, tuple) and matches(item):
                        return True
        return False
    finally:
        leave(box)


def is_recent(item, since):
    moment = imaplib.Internaldate2tuple(item[0])
    return moment is not None and time.mktime(moment) >= since.timestamp()


def is_bounce(item, address, since):
    """Whether a mail server says it could not deliver to exactly this address."""
    if not is_recent(item, since):
        return False
    notice = message_from_bytes(item[1])
    senders = getaddresses(notice.get_all("From", []))
    if not any(
        a.lower().split("@")[0] in ("mailer-daemon", "postmaster") for _, a in senders
    ):
        return False
    texts = [str(notice.get("X-Failed-Recipients", ""))]
    for part in notice.walk():
        if part.get_content_maintype() == "text":
            texts.append((part.get_payload(decode=True) or b"").decode("latin-1"))
        elif part.get_content_type() == "message/delivery-status":
            texts.append(part.as_string())
    whole = rf"(?<![\w.+-]){re.escape(address)}(?![\w-]|\.\w)"
    return any(re.search(whole, text, re.IGNORECASE) for text in texts)


def is_answer(item, own, address, since, message_ids):
    if not is_recent(item, since):
        return False
    headers = message_from_bytes(item[1])
    senders = {a.lower() for _, a in getaddresses(headers.get_all("From", []))}
    if address.lower() in senders:
        return True
    links = f"{headers.get('In-Reply-To', '')} {headers.get('References', '')}"
    # Our own follow-ups point at the first email too.
    return own.lower() not in senders and any(i in links for i in message_ids)
