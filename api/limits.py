"""Limits on unauthenticated routes that send email or create records.

Counts live in this process. The production stack runs one API process; with
more, each process enforces its own share.
"""

import ipaddress
import time
from collections import defaultdict, deque

from fastapi import Request
from fastapi.responses import JSONResponse

# path: (per client, for everyone, window in seconds)
LIMITS = {
    "/v1/auth/magic-link": (5, 100, 600),
    "/register": (20, 300, 3600),
}
buckets: dict[tuple, deque] = defaultdict(deque)


def client_ip(request: Request):
    """Caddy replaces X-Forwarded-For with the real peer, so trust it only from a private hop."""
    peer = request.client.host if request.client else ""
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    try:
        private = ipaddress.ip_address(peer).is_private
    except ValueError:
        private = False
    return forwarded if private and forwarded else peer


def spend(key, limit, window, now):
    hits = buckets[key]
    while hits and hits[0] <= now - window:
        hits.popleft()
    if len(hits) >= limit:
        return int(hits[0] + window - now) + 1
    hits.append(now)
    return 0


async def limit_requests(request: Request, call_next):
    rule = LIMITS.get(request.url.path) if request.method == "POST" else None
    if rule:
        each, everyone, window = rule
        now = time.monotonic()
        path = request.url.path
        wait = spend((path, "all"), everyone, window, now) or spend(
            (path, client_ip(request)), each, window, now
        )
        if wait:
            return JSONResponse(
                {"detail": "Too many requests. Try again later."},
                429,
                headers={"Retry-After": str(wait)},
            )
    return await call_next(request)
