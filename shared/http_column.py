"""Fill in, send and read the web request behind an HTTP column."""

import json
import re
from decimal import Decimal
from urllib.parse import quote, urlsplit

from sqlalchemy import select
from urllib3.exceptions import HTTPError

from shared import hooks
from shared.credentials import CredentialError
from shared.integrations import decrypt
from shared.models import HttpSecret
from shared.provider_runtime import ProviderError, Result, Throttled, cached, stored

# Never goes back over what it has read, so a long text takes no longer than its length.
PLACE = re.compile(r"\{\{\s*+(secret\.)?+((?:[^{}\s]++|\s++(?!\}\}))*+)\s*+\}\}")
LIMIT = 500_000


class Blank(Exception):
    """A value the request needs is empty, so nothing was sent."""


def strings(item):
    """Every piece of text in a request that may hold a placeholder."""
    if isinstance(item, str):
        yield item
    elif isinstance(item, dict):
        for value in item.values():
            yield from strings(value)
    elif isinstance(item, list):
        for value in item:
            yield from strings(value)


def names(request):
    """The columns and the saved keys that a request uses."""
    found = [m for text in strings(request) for m in PLACE.findall(text)]
    return {n for secret, n in found if not secret}, {n for secret, n in found if secret}


def renamed(request, old, new):
    def swap(match):
        return "{{" + new + "}}" if match[2] == old and not match[1] else match[0]

    def walk(item):
        if isinstance(item, str):
            return PLACE.sub(swap, item)
        if isinstance(item, dict):
            return {k: walk(v) for k, v in item.items()}
        return [walk(v) for v in item] if isinstance(item, list) else item

    return walk(request)


def plain(value):
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def fill(request, values, secrets):
    """Put this row's values into the request. Values can never change its shape."""

    def look(match):
        if match[1]:
            return secrets[match[2]]
        value = values.get(match[2])
        if value is None or value in ("", [], {}) or not plain(value).strip():
            raise Blank
        return value

    def text(item, encode=str):
        return PLACE.sub(lambda m: encode(plain(look(m))), item)

    def walk(item):
        if isinstance(item, str):
            whole = PLACE.fullmatch(item)
            return look(whole) if whole else text(item)  # Keep numbers as numbers.
        if isinstance(item, dict):
            return {k: walk(v) for k, v in item.items()}
        return [walk(v) for v in item] if isinstance(item, list) else item

    url = text(request["url"], lambda v: quote(v, safe=""))
    if {".", ".."} & set(urlsplit(url).path.split("/")):
        raise Blank  # Such a value would reach a different address on this website.
    headers = {k: text(v) for k, v in request.get("headers", {}).items()}
    if any(not v.isascii() or not v.isprintable() for v in headers.values()):
        raise ProviderError("A header holds characters that cannot be sent")
    return {
        "method": request["method"],
        "url": url,
        "headers": headers,
        "body": walk(request["body"]) if "body" in request else None,
    }


def saved_keys(db, request):
    """The saved keys this request uses, only if they belong to its website."""
    wanted = names(request)[1]
    if not wanted:
        return []
    rows = db.scalars(select(HttpSecret).where(HttpSecret.name.in_(wanted))).all()
    host = urlsplit(request["url"]).hostname
    if len(rows) != len(wanted) or any(row.host != host for row in rows):
        raise CredentialError(
            "Save the key for this website first", why="no_key:http"
        )
    return rows


def send(request, secrets):
    body = request["body"]
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode()
    headers = {
        "Accept": "application/json",
        "User-Agent": "OpenProspect",
        **({} if data is None else {"Content-Type": "application/json"}),
        **request["headers"],
        "Accept-Encoding": "identity",
    }
    try:
        status, received, raw = hooks.request(
            request["method"], request["url"], data, headers, LIMIT, 20
        )
    except (ValueError, OSError, HTTPError):
        raise ProviderError(
            "The website did not send a usable reply", why="no_answer:http"
        ) from None
    if status == 429:
        raise Throttled(received.get("Retry-After"), why="too_many:http")
    if status != 404 and not 200 <= status < 300:
        raise ProviderError(
            f"The website replied with error {status}",
            why="refused:http" if status in (401, 403) else "no_answer:http",
        )
    text = raw.decode("utf-8", errors="replace")
    try:
        # PostgreSQL cannot store a zero character.
        reply = None if status == 404 else json.loads(text.replace("\\u0000", ""))
        json.dumps(reply, allow_nan=False)
        return {"status": status, "reply": hidden(reply, secrets)}
    except (ValueError, RecursionError):
        raise ProviderError(
            "The website did not reply with JSON", why="no_answer:http"
        ) from None


def hidden(reply, secrets):
    """Some services repeat the key in their reply, so take it out. This reads the
    finished reply, because JSON can spell the same text in several ways."""
    forms = {f for s in secrets for f in (s, quote(s, safe=""), quote(s))}
    forms = sorted(forms, key=len, reverse=True)

    def clean(item):
        if isinstance(item, dict):
            return {clean(k): clean(v) for k, v in item.items()}
        if isinstance(item, list):
            return [clean(v) for v in item]
        if isinstance(item, bool) or item is None:
            return item
        text = str(item)
        for form in forms:
            text = text.replace(form, "****")
        return item if text == str(item) else text

    return clean(reply)


def prepare(db, request, values):
    """A label to save the reply under, and a way to send the request."""
    rows = saved_keys(db, request)
    # The saved copy is labelled with key ids, so a key never reaches the cache.
    label = fill(request, values, {r.name: f"secret-{r.id}" for r in rows})
    secrets = {r.name: decrypt(r) for r in rows}
    ready = fill(request, values, secrets)
    return label, lambda: send(ready, secrets.values())


def call_once(db, request, values, cost=Decimal(0)):
    """Like call, for a person who is waiting. It never waits to send again, and it
    gives its database connection back before it calls the website."""
    label, ask = prepare(db, request, values)
    host = urlsplit(request["url"]).hostname
    if found := stored(db, "http", "column", label, host):
        return found
    db.commit()
    try:
        result = Result(ask(), cost)
    except Throttled:
        raise ProviderError(
            "The website asked us to slow down. Try again in a minute"
        ) from None
    return cached(db, "http", "column", label, host, lambda: result)


def call(db, request, values, cost=Decimal(0)):
    """Send the request, or reuse the same request's reply from the last day."""
    label, ask = prepare(db, request, values)
    try:
        return cached(
            db,
            "http",
            "column",
            label,
            urlsplit(request["url"]).hostname,
            lambda: Result(ask(), cost),
        )
    except Throttled:
        raise
    except ProviderError as error:
        # Assume we were charged.
        raise ProviderError(str(error), cost, error.why) from None


def shown(request, values):
    """The filled request with every saved key hidden, safe to store and show."""
    return fill(request, values, dict.fromkeys(names(request)[1], "****"))


def pick(reply, path):
    """Follow a path such as company.offices[0].city. Missing parts give None."""
    for part in re.findall(r"[^.\[\]]+", path):
        if isinstance(reply, dict):
            reply = reply.get(part)
        elif isinstance(reply, list) and part.isdecimal() and int(part) < len(reply):
            reply = reply[int(part)]
        else:
            return None
    return reply


def convert(value, kind):
    """APIs often send numbers and yes or no answers as text."""
    if kind == "number" and isinstance(value, str):
        try:
            return json.loads(value.strip().replace(",", ""))
        except ValueError:
            return None
    if kind == "bool" and isinstance(value, str):
        return {"true": True, "yes": True, "false": False, "no": False}.get(
            value.strip().lower()
        )
    if kind == "date" and isinstance(value, str):
        return value.strip()[:10]
    if kind == "string" and value is not None and not isinstance(value, str):
        return plain(value)
    return value
