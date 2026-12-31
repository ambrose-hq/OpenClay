"""Limits on unauthenticated routes that send email or create records.

Counts live in this process. The production stack runs one API process; with
more, each process enforces its own share.
"""

import ipaddress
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
    "/v1/auth/magic-link": (5, 100, 600),
    # The website passes requests on, so everyone may seem to be one client.
    "/v1/invite-requests": (100, 100, 600),
    "/register": (20, 300, 3600),
}
buckets: dict[tuple, deque] = defaultdict(deque)


# Requests that wait for another service hold a database connection or two.
EACH_WORKSPACE, EVERYONE = 4, 10
waiting: Counter = Counter()
# Returning from a company's login needs no session, so it has places of its own.
# One visitor gets fewer than a workspace, and cannot keep a whole company out.
EACH_VISITOR = 2
returning: Counter = Counter()
visitors: Counter = Counter()
gate = threading.Lock()


@contextmanager
def place(who, waiting=waiting, each=EACH_WORKSPACE):
    """Keep slow requests from using up what everyone shares."""
    with gate:
        if waiting[who] >= each or waiting.total() >= EVERYONE:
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


def wait_for(key, limit, window, now):
    """Seconds until this key has a free place, or 0. Takes no place."""
    hits = buckets[key]
    while hits and hits[0] <= now - window:
        hits.popleft()
    return int(hits[0] + window - now) + 1 if len(hits) >= limit else 0


def spend(key, limit, window, now):
    wait = wait_for(key, limit, window, now)
    if not wait:
        buckets[key].append(now)
    return wait


async def limit_requests(request: Request, call_next):
    rule = LIMITS.get(request.url.path) if request.method == "POST" else None
    if rule:
        each, everyone, window = rule
        now = time.monotonic()
        path = request.url.path
        shared, own = (path, "all"), (path, client_ip(request))
        # Count a request only when both limits have room for it.
        wait = wait_for(shared, everyone, window, now) or spend(own, each, window, now)
        if wait:
            return error(
                429,
                "Too many requests. Try again later.",
                headers={"Retry-After": str(wait)},
            )
        buckets[shared].append(now)
    return await call_next(request)
