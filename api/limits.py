"""Limits on unauthenticated routes that send email or create records.

Counts live in this process. The production stack runs one API process; with
more, each process enforces its own share.
"""

import ipaddress
import os
import secrets
import threading
import time
from collections import Counter, defaultdict, deque
from contextlib import contextmanager

from fastapi import Depends, HTTPException, Request

from api.errors import error
from shared.db import get_session
from shared.workspaces import workspace_id

# path: (per client, for everyone, window in seconds)
LIMITS = {
    # Only addresses that may sign in get an email. SIGN_IN_EMAILS counts those.
    "/v1/auth/magic-link": (5, 1000, 600),
    "/v1/invite-requests": (5, 100, 600),
    "/register": (20, 1000, 3600),
}
SIGN_IN_EMAILS = (("sign-in emails",), 100, 600)
LONGEST = 3600  # No limit looks back further than this.
buckets: dict[tuple, deque] = defaultdict(deque)
cleaned = 0.0


# Requests that wait for another service hold a database connection or two.
EACH_WORKSPACE, EVERYONE = 4, 10
waiting: Counter = Counter()
# Returning from a company's login needs no session and holds no connection, so it
# has places of its own. People in one office share an address, so one address gets
# several, but fewer than a company, which it then cannot keep out.
EACH_VISITOR, EACH_COMPANY, EVERY_COMPANY = 4, 8, 20
returning: Counter = Counter()
visitors: Counter = Counter()
gate = threading.Lock()


@contextmanager
def place(who, waiting=waiting, each=EACH_WORKSPACE, everyone=EVERYONE):
    """Keep slow requests from using up what everyone shares."""
    with gate:
        if waiting[who] >= each or waiting.total() >= everyone:
            raise HTTPException(
                429, "Too many of these are running. Try again in a moment."
            )
        waiting[who] += 1
    try:
        yield
    finally:
        with gate:
            waiting[who] -= 1
            if not waiting[who]:
                del waiting[who]


def one_of_few(db=Depends(get_session)):
    with place(workspace_id(db)):
        yield


def client_ip(request: Request):
    """Caddy replaces X-Forwarded-For with the real peer, so trust it only from a private hop."""
    peer = request.client.host if request.client else ""
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    try:
        private = ipaddress.ip_address(peer).is_private
    except ValueError:
        private = False
    return forwarded if private and forwarded else peer


def visitor(request: Request):
    """Who is asking. Our own website passes its visitors' requests on, and names them."""
    token = os.getenv("OPENCLAY_WEBSITE_TOKEN", "")
    given = request.headers.get("x-website-token", "")
    if not token or not secrets.compare_digest(given.encode(), token.encode()):
        return client_ip(request)
    try:
        address = ipaddress.ip_address(request.headers.get("x-visitor", ""))
    except ValueError:
        return client_ip(request)
    # One home or office has a whole /64 of IPv6 addresses.
    if address.version == 6:
        address = ipaddress.ip_network((address, 64), strict=False)
    return str(address)


def forget(now):
    """Drop who has not come back, so that made-up names do not fill the memory."""
    global cleaned
    if now - cleaned < 60:
        return
    cleaned = now
    for key in [
        k for k, hits in buckets.items() if not hits or hits[-1] <= now - LONGEST
    ]:
        del buckets[key]


def wait_for(key, limit, window, now):
    """Seconds until this key has a free place, or 0. Takes no place."""
    hits = buckets[key]
    while hits and hits[0] <= now - window:
        hits.popleft()
    return int(hits[0] + window - now) + 1 if len(hits) >= limit else 0


def take(now, *limits):
    """Count a request only when every (key, limit, window) has room, or say how long to wait."""
    with gate:
        forget(now)
        for limit in limits:
            if wait := wait_for(*limit, now):
                return wait
        for key, _, _ in limits:
            buckets[key].append(now)
    return 0


def spend(key, limit, window, now):
    return take(now, (key, limit, window))


async def limit_requests(request: Request, call_next):
    rule = LIMITS.get(request.url.path) if request.method == "POST" else None
    if rule:
        each, everyone, window = rule
        path = request.url.path
        wait = take(
            time.monotonic(),
            ((path, "all"), everyone, window),
            ((path, visitor(request)), each, window),
        )
        if wait:
            return error(
                429,
                "Too many requests. Try again later.",
                headers={"Retry-After": str(wait)},
            )
    return await call_next(request)
