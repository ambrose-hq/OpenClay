"""Paid provider calls. Authentication is applied only after a cache miss."""

import json
import os
from decimal import Decimal
from typing import Protocol, get_args
from urllib.parse import urlsplit

import httpx
from sqlalchemy.orm import Session

from shared import reasons
from shared.contact_checks import ContactChecks
from shared.contacts import ContactProviders
from shared.credentials import DEFAULT_MODEL, ModelProvider, credential, reveal
from shared.page_readers import PageReaders
from shared.pages import fetch_page, public_address
from shared.provider_runtime import (
    Disallowed,
    InvalidModelContent,
    LostResponse,
    ProviderError,
    Result,
    Throttled,
    cached,
    price,
)


YOUCOM_URL = "https://ydc-index.io/v1/"
ADAPTION_URL = "https://api.prod.adaptionlabs.ai/api/v1/chat/completions"


class Chat(Protocol):
    def chat(
        self, provider: ModelProvider, model: str, prompt: str
    ) -> Result: ...


class Search(Protocol):
    def search(self, query: str) -> Result: ...


class Page(Protocol):
    def fetch(self, url: str) -> Result: ...


class CompanyData(Protocol):
    def company(self, domain: str) -> Result: ...


def openai_url():
    base = os.getenv("OPENCLAY_OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip(
        "/"
    )
    parts = urlsplit(base)
    if (
        not parts.hostname
        or parts.username is not None
        or parts.query
        or parts.fragment
        or not (
            parts.scheme == "https"
            or (
                parts.scheme == "http"
                and parts.hostname
                in {"localhost", "127.0.0.1", "::1", "host.docker.internal"}
            )
        )
    ):
        raise ProviderError("Invalid OpenAI-compatible base URL")
    return base + "/chat/completions"


def hidden(link: str) -> bool:
    parts = urlsplit(link)
    return parts.path == "/goto" and (
        not parts.hostname or "google" in parts.hostname.split(".")
    )


class Providers(ContactProviders, ContactChecks, PageReaders):
    def __init__(self, db: Session, *, transport=None):
        self.db = db
        self.transport = transport

    def _call(
        self,
        provider,
        url,
        payload,
        prepare,
        *,
        ttl=86400,
        method="POST",
        read_errors=False,
        timeout=30,
    ):
        local = provider == "openai" and urlsplit(url).scheme == "http"
        row = None if local else credential(self.db, provider)
        if row is None and not local:
            raise ProviderError("Missing provider credential", why=f"no_key:{provider}")

        def send():
            decode = prepare()
            response = None
            headers = {}
            params = payload
            secret = reveal(row) if row else None
            if secret:
                if provider in ("openai", "adaption", "firecrawl", "fullenrich"):
                    headers["Authorization"] = "Bearer " + secret
                elif provider == "reoon":
                    params = {**payload, "key": secret}
                else:
                    headers["X-Api-Key"] = secret
            if provider == "anthropic":
                headers["anthropic-version"] = "2023-06-01"
            try:
                with httpx.Client(
                    transport=self.transport, timeout=timeout, trust_env=False
                ) as client:
                    if provider == "pdl" or method == "GET":
                        response = client.get(url, params=params, headers=headers)
                        if response.status_code == 404 and not read_errors:
                            return Result({"match": False})
                    else:
                        response = client.post(url, json=payload, headers=headers)
                if response.status_code == 429:
                    raise Throttled(
                        response.headers.get("Retry-After"),
                        why=reasons.refusal(provider, response),
                    )
                if not read_errors:
                    response.raise_for_status()
                body = response.json()
                if secret and secret in json.dumps(body, ensure_ascii=False):
                    raise ProviderError("Unsafe provider response")
                return decode(body)
            except httpx.TransportError:
                raise LostResponse(
                    "No provider response", why=f"no_answer:{provider}"
                ) from None
            except ProviderError as error:
                error.why = error.why or f"no_answer:{provider}"
                raise
            except (
                httpx.HTTPError,
                KeyError,
                IndexError,
                ValueError,
                TypeError,
                AttributeError,
            ):
                raise ProviderError(
                    "Provider request failed or returned invalid data",
                    why=reasons.refusal(provider, response),
                ) from None

        return cached(
            self.db, provider, url, payload, row.id if row else "local", send, ttl=ttl
        )

    def chat(
        self, provider: ModelProvider, model: str, prompt: str
    ) -> Result:
        if provider not in get_args(ModelProvider):
            raise ProviderError("Unsupported model provider")
        anthropic = provider == "anthropic"
        url = {
            "anthropic": "https://api.anthropic.com/v1/messages",
            "adaption": ADAPTION_URL,
        }.get(provider) or openai_url()
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 1024,
        }
        if anthropic:
            payload["system"] = (
                "Return one valid JSON object, without Markdown or commentary."
            )
        else:
            payload["response_format"] = {"type": "json_object"}
            payload["messages"].insert(
                0, {"role": "system", "content": "Return a JSON object."}
            )
        if provider == "openai" and urlsplit(url).hostname == "api.openai.com":
            # OpenAI's newer models reject max_tokens. Compatible servers may need it.
            payload["max_completion_tokens"] = payload.pop("max_tokens")
            if model == DEFAULT_MODEL:
                payload["reasoning_effort"] = "none"
        if provider == "adaption":
            # Thinking counts towards the limit and could cut the JSON short.
            payload["reasoning_effort"] = "none"

        def prepare():
            rates = [
                price(f"{provider}/{model}/{side}") for side in ("input", "output")
            ]

            def decode(body):
                fields = (
                    ("input_tokens", "output_tokens")
                    if anthropic
                    else ("prompt_tokens", "completion_tokens")
                )
                tokens = [body["usage"][field] for field in fields]
                if any(type(n) is not int or n < 0 for n in tokens):
                    raise ProviderError("Invalid token counts")
                cost = (rates[0] * tokens[0] + rates[1] * tokens[1]) / Decimal(
                    1_000_000
                )
                try:
                    message = (
                        next(
                            (
                                part["text"]
                                for part in body["content"]
                                if part["type"] == "text"
                            ),
                            "",
                        )
                        if anthropic
                        else body["choices"][0]["message"]["content"]
                    )
                    value = json.loads(message)
                    if not isinstance(value, dict):
                        raise TypeError
                except (ValueError, KeyError, TypeError, IndexError):
                    raise InvalidModelContent("Invalid model content", cost) from None
                return Result(
                    {
                        "json": value,
                        "input_tokens": tokens[0],
                        "output_tokens": tokens[1],
                    },
                    cost,
                )

            return decode

        return self._call(provider, url, payload, prepare)

    def search(self, query: str) -> Result:
        def prepare():
            cost = price("serper")

            def decode(body):
                # Google hides some addresses behind links only it can open.
                return Result(
                    {
                        "results": [
                            {"url": item["link"], "snippet": item.get("snippet", "")}
                            for item in body["organic"]
                            if not hidden(item["link"])
                        ],
                        "hidden": [
                            item["link"]
                            for item in body["organic"]
                            if hidden(item["link"])
                        ],
                    },
                    cost,
                )

            return decode

        return self._call(
            "serper",
            "https://google.serper.dev/search",
            {"q": " ".join(query.split())},
            prepare,
            ttl=3600,
        )

    def resolve(self, links: list[str]) -> Result:
        """Ask Serper for the real addresses behind Google's links. It is free but slow."""
        return self._call(
            "serper",
            "https://google.serper.dev/resolve",
            {"organic": [{"link": link} for link in links]},
            lambda: lambda body: Result(
                {
                    "results": [
                        {"url": item["link"]}
                        for item in body["organic"]
                        if not hidden(item["link"])
                    ]
                }
            ),
            ttl=3600,
        )

    def search_youcom(self, query: str) -> Result:
        def prepare():
            cost = price("youcom")
            return lambda body: Result(
                {
                    "results": [
                        {
                            "url": item["url"],
                            "snippet": " ".join(item.get("snippets") or [])
                            or item.get("description")
                            or "",
                        }
                        for item in (body.get("results") or {}).get("web") or []
                    ]
                },
                cost,
            )

        try:
            return self._call(
                "youcom",
                YOUCOM_URL + "search",
                {"query": " ".join(query.split()), "count": 10},
                prepare,
                ttl=3600,
            )
        except LostResponse:
            # Serper can still answer. Assume we were charged and carry on.
            raise ProviderError(
                "No search response", price("youcom"), "no_answer:youcom"
            ) from None

    def fetch(self, url: str) -> Result:
        """Read the page ourselves. Pay You.com to read it only when that fails."""
        try:
            return fetch_page(self.db, url)
        except Disallowed:
            raise
        except ProviderError:
            if not self.reads_pages():
                raise
        public_address(url)  # Never send a private address to an outside service.

        def prepare():
            cost = price("youcom.page")

            def decode(body):
                text = body[0].get("markdown") or ""
                if not text.strip():
                    raise ProviderError("Page has no text", cost)
                return Result({"text": text}, cost)

            return decode

        try:
            return self._call(
                "youcom",
                YOUCOM_URL + "contents",
                {"urls": [url], "formats": ["markdown"]},
                prepare,
            )
        except LostResponse:
            # One slow page must not pause a run. Assume we were charged for it.
            raise ProviderError("Page unavailable", price("youcom.page")) from None

    def reads_pages(self) -> bool:
        return credential(self.db, "youcom") is not None

    def company(self, domain: str) -> Result:
        def prepare():
            cost = price("pdl")

            def decode(body):
                if body.get("status", 200) != 200 or not body.get("id"):
                    raise ProviderError("Unexpected enrichment response")
                fields = (
                    "employee_count",
                    "industry",
                    "total_funding_raised",
                    "location",
                    "website",
                    "id",
                )
                return Result({"match": True, **{k: body.get(k) for k in fields}}, cost)

            return decode

        return self._call(
            "pdl",
            "https://api.peopledatalabs.com/v5/company/enrich",
            {"website": domain.lower().strip().removeprefix("www.").rstrip("/")},
            prepare,
        )

    def companies(self, filters):
        def prepare():
            cost = price("apollo.search")

            def decode(body):
                results = body.get("organizations") or body.get("accounts") or []
                companies = [
                    {
                        "domain": c.get("primary_domain") or c.get("website_url"),
                        "name": c.get("name"),
                        "industry": c.get("industry"),
                        "location": c.get("raw_address")
                        or c.get("city")
                        or c.get("country"),
                        "employees": c.get("estimated_num_employees"),
                        "funding": c.get("total_funding"),
                    }
                    for c in results
                ]
                return Result({"companies": companies}, cost)

            return decode

        return self._call(
            "apollo",
            "https://api.apollo.io/api/v1/mixed_companies/search",
            filters,
            prepare,
        )

    def enrich(self, provider, domain):
        if provider not in ("apollo", "hunter"):
            raise ProviderError("Unknown company provider")

        def prepare():
            cost = price(provider)

            def decode(body):
                record = body["data" if provider == "hunter" else "organization"]
                if not record:
                    return Result({"match": False})
                if provider == "hunter":
                    metrics = record.get("metrics") or {}
                    values = {
                        "employee_count": metrics.get("employeesCount"),
                        "total_funding_raised": metrics.get("raised"),
                        "industry": (record.get("category") or {}).get("industry"),
                        "location": record.get("location"),
                    }
                else:
                    values = {
                        "employee_count": record.get("estimated_num_employees"),
                        "total_funding_raised": record.get("total_funding"),
                        "industry": record.get("industry"),
                        "location": record.get("raw_address")
                        or record.get("city")
                        or record.get("country"),
                    }
                return Result({"match": True, **values}, cost)

            return decode

        return self._call(
            provider,
            COMPANY_URLS[provider],
            {"domain": domain.strip().lower().removeprefix("www.").rstrip("/")},
            prepare,
            method="GET",
        )


COMPANY_URLS = {
    "pdl": "https://api.peopledatalabs.com/v5/company/enrich",
    "apollo": "https://api.apollo.io/api/v1/organizations/enrich",
    "hunter": "https://api.hunter.io/v2/companies/find",
}


FINDERS = {"hunter": "hunter.contacts", "apollo": "apollo.contact"}


def priced(key):
    try:
        price(key)
    except ProviderError:
        return False
    return True


def usable_sources(sources, saved, test_mode):
    """Skip waterfall steps with no saved key or no price, unless that leaves nothing."""
    if len(sources) == 1 or test_mode:
        return sources
    usable = [
        source
        for source in sources
        if source not in COMPANY_URLS or (source in saved and priced(source))
    ]
    return usable or sources


def usable_finders(providers, saved, test_mode):
    """The same for the services that find people."""
    if len(providers) == 1 or test_mode:
        return providers
    usable = [p for p in providers if p in saved and priced(FINDERS[p])]
    return usable or providers
