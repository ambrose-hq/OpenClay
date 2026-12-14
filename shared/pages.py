"""Keyless page retrieval with bounded downloads and origin-specific robots rules."""

import ipaddress
import socket
import time
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import urllib3
from sqlalchemy.orm import Session
from trafilatura import extract

from shared.provider_runtime import ProviderError, Result, Throttled, cached

AGENT = "OpenClayBot"
LIMIT = 2_000_000


def download(url: str, *, robots=False) -> Result:
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        secure = parsed.scheme == "https"
        port = 443 if secure else 80
        if (
            not host
            or parsed.scheme not in ("http", "https")
            or parsed.username is not None
            or parsed.port not in (None, port)
            or "%" in host
            or "\\" in parsed.netloc
        ):
            raise ProviderError("Unsupported URL")
        answers = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        addresses = [ipaddress.ip_address(item[4][0]) for item in answers]
        if not addresses or any(
            not ip.is_global or ip.is_multicast for ip in addresses
        ):
            raise ProviderError("Only public pages are allowed")
        # Connect directly to the validated IP. Retain hostname verification and SNI.
        ip = str(addresses[0])
        connections = (
            urllib3.HTTPSConnectionPool(ip, server_hostname=host, assert_hostname=host)
            if secure
            else urllib3.HTTPConnectionPool(ip)
        )
        target = parsed._replace(
            scheme="", netloc="", fragment="", path=parsed.path or "/"
        ).geturl()
        with (
            connections as pool,
            pool.urlopen(
                "GET",
                target,
                headers={
                    "Host": parsed.netloc,
                    "User-Agent": AGENT,
                    "Accept-Encoding": "identity",
                },
                redirect=False,
                retries=False,
                preload_content=False,
                timeout=urllib3.Timeout(total=10),
            ) as response,
        ):
            if response.status == 429:
                raise Throttled(response.headers.get("Retry-After"))
            if robots and response.status in (404, 410):
                return Result({"text": ""})
            if (
                response.status != 200
                or response.headers.get("Content-Encoding", "identity") != "identity"
            ):
                raise ProviderError("Page unavailable or redirected")
            kind = response.headers.get("Content-Type", "").split(";")[0].lower()
            if kind not in ("text/plain", "text/html", "application/xhtml+xml"):
                raise ProviderError("Unsupported content type")
            raw = bytearray()
            deadline = time.monotonic() + 10
            while chunk := response.read1(65536, decode_content=False):
                raw.extend(chunk)
                if len(raw) > LIMIT or time.monotonic() > deadline:
                    raise ProviderError("Page exceeded download limits")
        content = raw.decode("utf-8", errors="replace")
        if kind != "text/plain" and not robots:
            content = (
                extract(content, include_comments=False, include_tables=True) or ""
            )
        if not robots and not content.strip():
            raise ProviderError("Unfetchable page. No static text available")
        return Result({"text": content})
    except (ValueError, OSError, urllib3.exceptions.HTTPError):
        raise ProviderError("Page unavailable") from None


def fetch_page(db: Session, url: str) -> Result:
    try:
        target = urlsplit(url.strip())
        if not target.hostname or target.username is not None:
            raise ValueError
        url = target._replace(fragment="").geturl()
        robots_url = target._replace(path="/robots.txt", query="", fragment="").geturl()
    except ValueError:
        raise ProviderError("Invalid URL") from None
    rules = cached(
        db,
        "http",
        "robots",
        {"url": robots_url},
        target.hostname,
        lambda: download(robots_url, robots=True),
        ttl=3600,
    )
    parser = RobotFileParser()
    parser.parse(rules.data["text"].splitlines())
    if not parser.can_fetch(AGENT, url):
        raise ProviderError("Disallowed by robots.txt")
    return cached(
        db, "http", "page", {"url": url}, target.hostname, lambda: download(url)
    )
