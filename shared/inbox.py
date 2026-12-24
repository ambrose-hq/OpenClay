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
    query = f"SINCE {day.day}-{MONTHS[day.month - 1]}-{day.year} {query}"
    box = sign_in(login)
    try:
        for name, required in folders(box):
            status, _ = box.select(name, readonly=True)
            if status != "OK":
                if required:
                    raise imaplib.IMAP4.error("refused")
                continue
            hits = (ok(box.search(None, query))[0] or b"").split()
            if not hits:
                continue
            for item in ok(box.fetch(b",".join(hits).decode(), HEADERS)):
                if isinstance(item, tuple) and is_answer(
                    item, login["from_address"], address, since, message_ids
                ):
                    return True
        return False
    finally:
        leave(box)


def is_answer(item, own, address, since, message_ids):
    moment = imaplib.Internaldate2tuple(item[0])
    if moment is None or time.mktime(moment) < since.timestamp():
        return False
    headers = message_from_bytes(item[1])
    senders = {a.lower() for _, a in getaddresses(headers.get_all("From", []))}
    if address.lower() in senders:
        return True
    links = f"{headers.get('In-Reply-To', '')} {headers.get('References', '')}"
    # Our own follow-ups point at the first email too.
    return own.lower() not in senders and any(i in links for i in message_ids)
