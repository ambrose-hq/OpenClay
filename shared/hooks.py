"""Validate the endpoint at registration and resolve it afresh for each delivery."""

import ipaddress
import socket
import time
from urllib.parse import urlsplit

import urllib3


def public(address):
    ip = ipaddress.ip_address(address)
    return (
        ip.is_global
        and not ip.is_multicast
        and not ip.is_reserved
        and not getattr(ip, "ipv4_mapped", None)
    )


def destination(url):
    target = urlsplit(url)
    host = target.hostname
    if (
        target.scheme != "https"
        or not host
        or target.username is not None
        or target.port not in (None, 443)
        or target.fragment
        or "%" in host
        or "\\" in url
        or not url.isascii()
        or any(ord(c) <= 32 or ord(c) == 127 for c in url)
        or target.path.startswith("//")
        or host.rstrip(".").lower() == "localhost"
    ):
        raise ValueError
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if "." not in host:
            raise ValueError from None
    else:
        if not public(host):
            raise ValueError
    return target


def request(method, url, body, headers, limit=0, timeout=10):
    """Send once to a public HTTPS address. Read the reply only up to `limit` bytes."""
    target = destination(url)
    host = target.hostname
    addresses = [
        entry[4][0] for entry in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    ]
    if not addresses or not all(public(addr) for addr in addresses):
        raise ValueError
    path = target._replace(scheme="", netloc="", path=target.path or "/").geturl()
    # Pin the validated address while verifying TLS against the original hostname.
    with (
        urllib3.HTTPSConnectionPool(
            addresses[0], server_hostname=host, assert_hostname=host
        ) as pool,
        pool.urlopen(
            method,
            path,
            body=body,
            headers={**headers, "Host": target.netloc},
            preload_content=False,
            redirect=False,
            retries=False,
            timeout=urllib3.Timeout(total=timeout),
        ) as response,
    ):
        if not limit:
            return response.status, {}, b""
        raw = bytearray()
        deadline = time.monotonic() + timeout
        while chunk := response.read1(65536, decode_content=False):
            raw.extend(chunk)
            if len(raw) > limit or time.monotonic() > deadline:
                raise ValueError
        return response.status, response.headers, bytes(raw)


def post(url, body, headers):
    return request("POST", url, body, headers)[0]
