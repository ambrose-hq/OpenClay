from starlette.requests import Request

from api import limits


def request(peer, forwarded=None):
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded else []
    return Request({"type": "http", "client": (peer, 1), "headers": headers})


def test_forwarded_address_is_trusted_only_from_a_private_hop():
    assert limits.client_ip(request("172.18.0.5", "203.0.113.9, 172.18.0.4")) == "203.0.113.9"
    assert limits.client_ip(request("198.51.100.7", "203.0.113.9")) == "198.51.100.7"
    assert limits.client_ip(request("172.18.0.5")) == "172.18.0.5"


def test_magic_links_are_limited_per_client(client, monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "off")  # The route answers 404, after the limiter counts it.
    statuses = [
        client.post("/v1/auth/magic-link", json={"email": "a@example.org"}).status_code
        for _ in range(6)
    ]
    assert statuses[:5] == [404] * 5
    assert statuses[5] == 429
    assert client.get("/health").status_code == 200


def test_everyone_shares_a_global_cap(monkeypatch):
    limits.buckets.clear()
    monkeypatch.setitem(limits.LIMITS, "/register", (20, 3, 3600))
    waits = [limits.spend(("/register", "all"), 3, 3600, 100.0) for _ in range(4)]
    assert waits[:3] == [0, 0, 0] and waits[3] > 0
    assert limits.spend(("/register", "all"), 3, 3600, 3701.0) == 0
