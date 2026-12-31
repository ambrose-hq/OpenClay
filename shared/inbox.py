"""Look in a workspace's own mailbox for answers to its emails. Nothing is changed or kept."""

import imaplib
import re
import socket
import ssl
import time
from contextlib import suppress
from datetime import timedelta
from email import message_from_bytes
from email.policy import default
from email.utils import getaddresses
from html.parser import HTMLParser

from shared.hooks import ending
from shared.mail import resolve

UNREADABLE = (imaplib.IMAP4.error, OSError, ValueError)
FOLDER = re.compile(rb'\(([^)]*)\) (?:"(?:[^"\\]|\\.)*"|NIL) (.+)', re.DOTALL)
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
HEADERS = "(INTERNALDATE BODY.PEEK[HEADER.FIELDS (FROM SUBJECT IN-REPLY-TO REFERENCES AUTO-SUBMITTED)])"
# A failure notice often names only the address, without linking to our email.
NOTICES = 'OR FROM "mailer-daemon" FROM "postmaster"'
WHOLE = "(INTERNALDATE BODY.PEEK[]<0.50000>)"
ACTION = re.compile(r"^Action:\s*(\w+)", re.IGNORECASE | re.MULTILINE)
ADDRESS = re.compile(r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]+(?:\.[\w-]+)+")
# A line that only asks for no more emails, in lower case and without punctuation.
# One "stop" too many is the safer mistake, because an owner can take it back.
POLITE = (
    r"(please|pls|kindly|just|no|thanks|thank you|sorry"
    r"|((i am|i m|im|we are|we re) )?not interested"
    r"|(i|we)( would| d)? (want|wish|like)( you)? to|(can|could|would|will) you"
    r"|how (do|can) i)"
)
WHO = "(me|us|my (email|email address|address|name))"
STOP = re.compile(
    r"((hi|hello|hey|dear) ((?!(dont|never|not|cannot) )\w+ )??)?"
    rf"({POLITE} )*"
    rf"(stop|unsubscribe|opt (me |us )?out|remove {WHO}|take {WHO} off"
    r"|no more (emails|messages)|(do not|don t|dont) (email|contact|message|write))"
    r"( (me|us|it|stop|again|anymore|please|pls|now|thanks|thank you|immediately"
    r"|emailing|contacting|messaging|mailing|writing|sending"
    r"|to|from|off|of|in|the|these|those|this|your|any|all|more|further|future"
    r"|(this|your|any) (email|message)|emails|messages|mails|lists?))*"
)
ONLY_POLITE = re.compile(rf"{POLITE}( {POLITE})*")
GREETING = re.compile(r"(hi|hello|hey|dear)\b[^,!.:]{0,30}([,!.:]\s*|$)", re.IGNORECASE)
SENTENCE = re.compile(r"[.!?]\s")
BREAKS = {"br", "p", "div", "li", "tr", "blockquote"}
# The newest messages and notices read in one folder, and how many are asked for at once.
MOST, MOST_NOTICES, BATCH = 5000, 500, 500
# Seconds for one answer from the mail server, and for the whole visit.
STEP, VISIT = 20, 180
# The two mail servers' clocks can differ a little.
SLACK = timedelta(minutes=2)


class Inbox(imaplib.IMAP4_SSL):
    def _create_socket(self, timeout):
        # Connect to the checked address while verifying TLS against the original hostname.
        sock = socket.create_connection((resolve(self.host), self.port), timeout)
        sock = self.ssl_context.wrap_socket(sock, server_hostname=self.host)
        return ending(sock, time.monotonic() + VISIT, timeout)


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
        login["imap_host"], 993, ssl_context=ssl.create_default_context(), timeout=STEP
    )
    try:
        box.login(login["username"], login["password"])
    except BaseException:
        box.shutdown()
        raise
    return box


def leave(box):
    try:
        box.logout()
    except UNREADABLE:
        with suppress(OSError):
            box.shutdown()


def messages(box, query, parts, most):
    """Read the newest messages that match."""
    hits = (ok(box.search(None, query))[0] or b"").split()[-most:]
    for start in range(0, len(hits), BATCH):
        ids = b",".join(hits[start : start + BATCH]).decode()
        yield from (i for i in ok(box.fetch(ids, parts)) if isinstance(i, tuple))


def safely(read, *args):
    """Skip an email that cannot be read, so that it does not hide all the others."""
    try:
        return read(*args)
    except Exception:  # Anyone can write to this mailbox, and break the parser.
        return None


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


def since_day(moment):
    day = moment - timedelta(days=1)  # IMAP compares dates in the server's own zone.
    return f"SINCE {day.day}-{MONTHS[day.month - 1]}-{day.year}"


def answered(login, address, since, message_ids):
    """Whether the person wrote, or anything answered these emails, since then."""
    since -= SLACK
    # One question each: joined with OR, Gmail needs over 30 seconds in a large mailbox.
    wanted = [f"FROM {quoted(address)}"]
    wanted += [f"HEADER {quoted('In-Reply-To')} {quoted(i)}" for i in message_ids]
    wanted += [f"HEADER References {quoted(i)}" for i in message_ids[:1]]
    recent = since_day(since)
    searches = [
        (f"{recent} {query}", HEADERS, MOST, lambda i: is_answer(i, *known))
        for query in wanted
    ] + [
        (
            f"{recent} {NOTICES} TEXT {quoted(address)}",
            WHOLE,
            MOST_NOTICES,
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
            for query, parts, most, matches in searches:
                for item in messages(box, query, parts, most):
                    if safely(matches, item):
                        return True
        return False
    finally:
        leave(box)


def arrival(item):
    return time.mktime(imaplib.Internaldate2tuple(item[0]))


def is_recent(item, since):
    return arrival(item) >= since.timestamp()


def from_mail_server(headers):
    senders = getaddresses(headers.get_all("From", []))
    return any(
        a.lower().split("@")[0] in ("mailer-daemon", "postmaster") for _, a in senders
    )


def notice_text(raw):
    """What a mail server says about an email it gave up on. Empty for anything else."""
    notice = message_from_bytes(raw)
    if not from_mail_server(notice):
        return ""
    texts = [str(notice.get("X-Failed-Recipients", ""))]
    for part in notice.walk():
        if part.get_content_maintype() == "text":
            texts.append((part.get_payload(decode=True) or b"").decode("latin-1"))
        elif part.get_content_type() == "message/delivery-status":
            status = part.as_string()
            # It arrived, or the server is still trying and says so if it gives up.
            actions = {action.lower() for action in ACTION.findall(status)}
            if actions and "failed" not in actions:
                return ""
            texts.append(status)
    return "\n".join(texts)


def is_bounce(item, address, since):
    """Whether a mail server says it could not deliver to exactly this address."""
    if not is_recent(item, since):
        return False
    whole = rf"(?<![\w.+-]){re.escape(address)}(?![\w-]|\.\w)"
    return bool(re.search(whole, notice_text(item[1]), re.IGNORECASE))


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


class Words(HTMLParser):
    """The visible text of an HTML email, with its line breaks."""

    def __init__(self):
        super().__init__()
        self.text, self.hidden = "", False

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script", "title"):
            self.hidden = True
        elif tag in BREAKS:
            self.text += "\n"

    def handle_endtag(self, tag):
        if tag in ("style", "script", "title"):
            self.hidden = False
        elif tag in BREAKS:
            self.text += "\n"

    def handle_data(self, data):
        if not self.hidden:
            self.text += " ".join(data.split("\n"))


def plain(line):
    return " ".join(re.findall(r"[^\W_]+", line.lower()))


def says_stop(line):
    return bool(STOP.fullmatch(plain(line)))


def asks_to_stop(raw):
    """Whether a reply begins with nothing but a request to stop, maybe after a greeting."""
    part = message_from_bytes(raw, policy=default).get_body(("plain", "html"))
    if part is None:
        return False
    text = part.get_content()
    if part.get_content_subtype() == "html":
        words = Words()
        words.feed(text)
        text = words.text
    for line in text.splitlines():
        line = line.strip()
        if line.startswith(">"):  # Our own words, quoted.
            continue
        if says_stop(line):
            return True
        line = GREETING.sub("", line, count=1) if GREETING.match(line) else line
        if line and not ONLY_POLITE.fullmatch(plain(line)):
            return says_stop(line) or says_stop(SENTENCE.split(line)[0])
    return False


def outcomes(login, own, since, threads):
    """Return "replied" or "bounced" for each thread that something came back to, and
    the addresses of everyone who asked for no more emails.

    `threads` maps an id to its address, the time it was sent and its message ids.
    `own` holds the workspace's sending addresses. Automatic replies are not answers.
    """
    links = {i: key for key, (_, _, ids) in threads.items() for i in ids if i}
    sent = sorted(threads, key=lambda key: threads[key][1])
    found, stopped = {}, set()

    def last_to(addresses, moment):
        """The last thread sent to one of these addresses before that moment."""
        for key in reversed(sent):
            address, at, _ = threads[key]
            if address in addresses and (at - SLACK).timestamp() <= moment:
                return key
        return None

    def read(item):
        """Return whose answer it is, when only its text can tell what it asks for."""
        moment = arrival(item)
        headers = message_from_bytes(item[1])
        if from_mail_server(headers):
            return
        senders = {a.lower() for _, a in getaddresses(headers.get_all("From", []))}
        if senders & own:
            return
        linked = f"{headers.get('In-Reply-To', '')} {headers.get('References', '')}"
        key = next((links[i] for i in linked.split() if i in links), None)
        key = key or last_to(senders, moment)
        if not key:
            return
        # A mail program's own unsubscribe button sends only this subject.
        if says_stop(str(headers.get("Subject") or "")):
            stop(key, senders)
        elif str(headers.get("Auto-Submitted") or "no").strip().lower() == "no":
            return key, senders

    def stop(key, senders):
        # The address is gone when its row was deleted. Then only the sender is known.
        stopped.update({threads[key][0]} | senders)

    def weigh(item, key, senders):
        whole = ok(box.fetch(item[0].split()[0].decode(), WHOLE))
        if any(safely(asks_to_stop, i[1]) for i in whole if isinstance(i, tuple)):
            stop(key, senders)
        else:
            found[key] = "replied"

    def read_notice(item):
        moment = arrival(item)
        text = notice_text(item[1])
        key = next(
            (links[i] for i in re.findall(r"<[^<>\s]+>", text) if i in links), None
        )
        key = key or last_to({a.lower() for a in ADDRESS.findall(text)}, moment)
        if key:
            found.setdefault(key, "bounced")

    recent = since_day(since - SLACK)
    box = sign_in(login)
    try:
        for name, required in folders(box):
            status, _ = box.select(name, readonly=True)
            if status != "OK":
                if required:
                    raise imaplib.IMAP4.error("refused")
                continue
            for query, parts, most, take in (
                (recent, HEADERS, MOST, read),
                (f"{recent} {NOTICES}", WHOLE, MOST_NOTICES, read_notice),
            ):
                for item in messages(box, query, parts, most):
                    if safely(is_recent, item, since - SLACK):
                        # Outside `safely`, so a lost connection cannot hide a "stop".
                        if answer := safely(take, item):
                            weigh(item, *answer)
        return found, {address for address in stopped if "@" in address}
    finally:
        leave(box)
