"""Common accounting for every external request. The caller owns the transaction."""

import json
import math
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from functools import lru_cache

from sqlalchemy import func, select, text, tuple_, update
from sqlalchemy.orm import Session

from shared.hashing import request_hash
from shared.models import ResponseCache
from shared.prices import DEFAULTS


class ProviderError(Exception):
    """Only sanitized, locally written messages cross the adapter boundary."""

    why = None  # A code from shared.reasons, for the person who reads the cell.

    def __init__(self, message, cost=Decimal(0), why=None):
        super().__init__(message)
        self.cost = cost
        self.why = why


class InvalidModelContent(ProviderError):
    """The model responded and was billed but did not return a JSON object."""


class LostResponse(ProviderError):
    """Dispatch may have succeeded without a reply."""


class Disallowed(ProviderError):
    """The site asks automated readers to stay away. Never try another way in."""


class Throttled(ProviderError):
    def __init__(self, retry_after=None, why=None):
        self.delay = (
            int(retry_after)
            if retry_after and retry_after.isdecimal() and len(retry_after) < 8
            else 0
        )
        super().__init__("Rate limit reached", why=why)


@dataclass(frozen=True)
class Result:
    data: dict
    cost: Decimal = Decimal(0)
    hit: bool = False


def prices() -> dict:
    """The default prices, with whatever OPENCLAY_PRICES sets instead."""
    return DEFAULTS | json.loads(os.getenv("OPENCLAY_PRICES") or "{}")


def price(name: str) -> Decimal:
    try:
        amount = Decimal(str(prices()[name]))
        if amount.is_finite() and amount >= 0:
            return amount
    except (InvalidOperation, ValueError, TypeError, KeyError):
        pass
    # A price is named after its service, such as openai/MODEL/input or youcom.page.
    service = name.split("/")[0].split(".")[0]
    raise ProviderError(
        "Missing or invalid price in OPENCLAY_PRICES", why=f"no_price:{service}"
    )


class Bucket:
    """A one-token burst, replenished continuously per credential in this worker."""

    def __init__(self, rate: float):
        if not math.isfinite(rate) or rate <= 0:
            raise ProviderError("Invalid request rate")
        self.rate = rate
        self.tokens = 1.0
        self.last = time.monotonic()
        self.lock = threading.Lock()

    def take(self):
        with self.lock:
            while True:
                now = time.monotonic()
                self.tokens = min(1.0, self.tokens + (now - self.last) * self.rate)
                self.last = now
                if self.tokens >= 1:
                    self.tokens -= 1
                    return
                time.sleep((1 - self.tokens) / self.rate)


@lru_cache(maxsize=512)
def bucket(provider: str, identity: int | str):
    try:
        rate = os.getenv("OPENCLAY_REQUESTS_PER_SECOND", "2")
        if provider == "adaption":
            rate = os.getenv("OPENCLAY_ADAPTION_REQUESTS_PER_SECOND", "0.4")
        if provider == "fullenrich":
            rate = "0.9"  # It allows 60 requests a minute.
        return Bucket(float(rate))
    except ValueError:
        raise ProviderError("Invalid request rate") from None


def stored(db: Session, provider: str, endpoint: str, params: dict, identity):
    """A saved reply that is still fresh, without waiting for one on its way."""
    digest = request_hash(provider, endpoint, {"scope": identity, "params": params})
    entry = db.scalar(select(ResponseCache).filter_by(request_hash=digest))
    if (
        entry
        and entry.response
        and entry.fetched_at + timedelta(seconds=entry.ttl_seconds) > datetime.now(UTC)
    ):
        return Result(json.loads(entry.response), hit=True)
    return None


def cached(
    db: Session,
    provider: str,
    endpoint: str,
    params: dict,
    identity: int | str,
    send: Callable[[], Result],
    *,
    ttl: int = 86400,
) -> Result:
    # A database ID isolates rotated credentials without ever hashing their value.
    digest = request_hash(provider, endpoint, {"scope": identity, "params": params})
    lock_id = int.from_bytes(bytes.fromhex(digest[:16]), signed=True)
    db.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": lock_id})
    entry = db.scalar(
        select(ResponseCache)
        .filter_by(request_hash=digest)
        .execution_options(populate_existing=True)
    )
    now = datetime.now(UTC)
    cutoff = db.info.get("refresh_before")
    if (
        entry
        and entry.response
        and (not cutoff or entry.fetched_at > datetime.fromisoformat(cutoff))
        and entry.fetched_at + timedelta(seconds=entry.ttl_seconds) > now
    ):
        entry.hits += 1
        db.flush()
        return Result(json.loads(entry.response), hit=True)

    for attempt in range(4):
        bucket(provider, identity).take()
        try:
            result = send()
            break
        except Throttled as exc:
            if attempt == 3 or exc.delay > 60:
                raise
            time.sleep(max(2**attempt, exc.delay))

    if entry is None:
        entry = ResponseCache(request_hash=digest)
        db.add(entry)
    entry.provider = provider
    entry.model = params.get("model") if "input_tokens" in result.data else None
    entry.response = json.dumps(result.data, allow_nan=False).encode()
    entry.cost = result.cost
    entry.ttl_seconds = ttl
    entry.fetched_at = datetime.now(UTC)
    db.flush()
    return result


def clear_expired(db: Session) -> bool:
    """Empty saved responses past their expiry, for every workspace.

    The row stays because cost estimates average its price.
    """
    key = (ResponseCache.workspace_id, ResponseCache.request_hash)
    age = func.make_interval(0, 0, 0, 0, 0, 0, ResponseCache.ttl_seconds)
    expired = (
        select(*key)
        .where(
            ResponseCache.response != b"", ResponseCache.fetched_at + age <= func.now()
        )
        .limit(500)
        .with_for_update(skip_locked=True)
    )
    cleared = db.execute(
        update(ResponseCache)
        .where(tuple_(*key).in_(expired))
        .values(response=b"")
        .execution_options(synchronize_session=False)
    )
    return cleared.rowcount > 0
