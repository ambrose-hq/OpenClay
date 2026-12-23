"""Paid services that read one public page when our own reader and You.com cannot."""

import logging
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select

from shared.credentials import READERS, credential, reveal
from shared.models import ProviderKey
from shared.pages import public_address
from shared.provider_runtime import (
    LostResponse,
    ProviderError,
    Result,
    Throttled,
    cached,
    price,
)

FIRECRAWL = "https://api.firecrawl.dev/v2/scrape"
ZENROWS = "https://api.zenrows.com/v1/"
# Firecrawl answers these from data vendors, at up to 40 times the price of a page.
RESOLD = ("linkedin.com", "instagram.com", "tiktok.com", "x.com", "twitter.com")


def safe_request_log(record):
    # httpx logs the whole outbound URL at INFO. ZenRows accepts its key only there.
    return not any(
        isinstance(arg, httpx.URL) and arg.host == "api.zenrows.com"
        for arg in record.args or ()
    )


logging.getLogger("httpx").addFilter(safe_request_log)


def usable_readers(db, meter):
    """Name the services that have both a saved key and a price, in the order to try them."""
    if meter.test_mode:
        return []
    saved = set(
        db.scalars(
            select(ProviderKey.provider).where(ProviderKey.provider.in_(READERS))
        )
    )
    usable = []
    for reader in READERS:
        try:
            price(reader + ".page")
        except ProviderError:
            continue  # No price, so nothing is ever sent to it.
        if reader in saved:
            usable.append(reader)
    return usable


class PageReaders:
    def read_with(self, reader, url):
        public_address(url)
        try:
            return self.firecrawl(url) if reader == "firecrawl" else self.zenrows(url)
        except LostResponse:
            # One slow page must not pause a run. Assume we were charged for it.
            raise ProviderError("Page unavailable", price(reader + ".page")) from None

    def firecrawl(self, url):
        target = urlsplit(url)
        # Long PDFs are billed per page, so their cost has no limit we could reserve.
        if target.path.lower().endswith(".pdf") or any(
            ("." + target.hostname).endswith("." + site) for site in RESOLD
        ):
            raise ProviderError("Not an ordinary page")

        def prepare():
            cost = price("firecrawl.page")

            def decode(body):
                if not body["success"]:
                    raise ProviderError("Page unavailable")
                page = body["data"]
                status = (page.get("metadata") or {}).get("statusCode", 200)
                if status in (401, 403, 429):  # Documented as free.
                    raise ProviderError("Page unavailable")
                text = page.get("markdown") or ""
                if not (200 <= status < 300 or status == 304) or not text.strip():
                    raise ProviderError("Page has no text", cost)
                return Result({"text": text}, cost)

            return decode

        return self._call(
            "firecrawl",
            FIRECRAWL,
            {
                "url": url,
                "formats": ["markdown"],
                "proxy": "basic",  # The default retries through anti-bot proxies.
                "parsers": [],
                "maxAge": 0,
                "timeout": 25000,  # Give up, uncharged, before we stop listening.
            },
            prepare,
        )

    def zenrows(self, url):
        row = credential(self.db, "zenrows")
        if row is None:
            raise ProviderError("Missing provider credential")
        payload = {
            "url": url,
            "js_render": "true",
            "premium_proxy": "false",
            "response_type": "markdown",
            "include": "credits",  # Also marks files such as PDFs as base64.
        }

        def send():
            cost = price("zenrows.page")
            secret = reveal(row)
            try:
                with httpx.Client(
                    transport=self.transport, timeout=30, trust_env=False
                ) as client:
                    response = client.get(ZENROWS, params={**payload, "apikey": secret})
            except httpx.HTTPError:
                raise LostResponse("No provider response") from None
            if response.status_code == 429:
                raise Throttled(response.headers.get("Retry-After"))
            if response.status_code in (404, 410):  # Documented as charged.
                raise ProviderError("Page not found", cost)
            if not response.is_success:
                raise ProviderError("Page unavailable")
            try:
                body = response.json()
                text = body["content"] if body["encoding"] == "utf8" else ""
                if secret in text:
                    raise ProviderError("Unsafe provider response", cost)
                if not text.strip():
                    raise ProviderError("Page has no text", cost)
            except (KeyError, ValueError, TypeError, AttributeError):
                raise ProviderError("Invalid provider response", cost) from None
            return Result({"text": text}, cost)

        # The key is added only when sending, so it never reaches the cache.
        return cached(self.db, "zenrows", ZENROWS, payload, row.id, send)
