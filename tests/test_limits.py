import pytest
from starlette.requests import Request

from api import limits

SIGN_IN = "/v1/auth/magic-link"


def request(peer, forwarded=None):
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded else []
    return Request({"type": "http", "client": (peer, 1), "headers": headers})


def test_forwarded_address_is_trusted_only_from_a_private_hop():
    assert limits.client_ip(request("172.18.0.5", "203.0.113.9, 172.18.0.4")) == "203.0.113.9"
    assert limits.client_ip(request("8.8.8.8", "203.0.113.9")) == "8.8.8.8"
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


def test_the_wait_ends_when_the_oldest_request_leaves_the_window():
    limits.buckets.clear()
    times = (100.0, 200.0, 300.0, 400.0, 699.5, 700.0, 701.0)
    waits = [limits.spend("key", 3, 600, now) for now in times]
    assert waits == [0, 0, 0, 301, 1, 0, 100]


@pytest.fixture
def ask(client, monkeypatch):
    """Ask for a sign-in link from this address. 404 means that the limiter let it through."""
    from fastapi.testclient import TestClient

    monkeypatch.setenv("OPENCLAY_AUTH", "off")
    return lambda address, headers=None: TestClient(
        client.app, client=(address, 50000)
    ).post(SIGN_IN, json={"email": "a@example.org"}, headers=headers)


def test_each_client_has_its_own_limit(ask):
    first = [ask("203.0.113.9") for _ in range(8)]
    assert [r.status_code for r in first] == [404] * 5 + [429] * 3
    assert all(0 < int(r.headers["retry-after"]) <= 600 for r in first[5:])
    assert [ask("203.0.113.10").status_code for _ in range(6)] == [404] * 5 + [429]
    # Only the requests that got through are counted.
    assert len(limits.buckets[SIGN_IN, "203.0.113.9"]) == 5
    assert len(limits.buckets[SIGN_IN, "all"]) == 10


def test_the_shared_limit_counts_every_client(ask, monkeypatch):
    monkeypatch.setitem(limits.LIMITS, SIGN_IN, (5, 100, 600))
    assert {ask(f"203.0.113.{n}").status_code for n in range(100)} == {404}
    late = ask("198.51.100.1")
    assert late.status_code == 429 and 0 < int(late.headers["retry-after"]) <= 600
    # It keeps all of its own places for when there is room again.
    assert (SIGN_IN, "198.51.100.1") not in limits.buckets
    limits.buckets[SIGN_IN, "all"].clear()
    assert [ask("198.51.100.1").status_code for _ in range(6)] == [404] * 5 + [429]


def test_requests_passed_on_by_the_proxy_count_for_each_visitor(ask):
    replies = [
        ask("172.18.0.5", {"X-Forwarded-For": f"203.0.113.{n}"}) for n in range(6)
    ]
    assert [r.status_code for r in replies] == [404] * 6


def passed_on(token, visitor, peer="172.18.0.5"):
    headers = {"x-website-token": token, "x-visitor": visitor}
    headers = [(k.encode(), v.encode()) for k, v in headers.items()]
    return Request({"type": "http", "client": (peer, 1), "headers": headers})


def test_only_our_website_may_name_its_visitor(monkeypatch):
    peer = "172.18.0.5"
    monkeypatch.delenv("OPENCLAY_WEBSITE_TOKEN", raising=False)
    assert limits.visitor(passed_on("", "203.0.113.9")) == peer
    monkeypatch.setenv("OPENCLAY_WEBSITE_TOKEN", "secret")
    assert limits.visitor(passed_on("secret", "203.0.113.9")) == "203.0.113.9"
    for token, visitor in [("wrong", "203.0.113.9"), ("", "203.0.113.9"), ("secret", "x")]:
        assert limits.visitor(passed_on(token, visitor)) == peer
    # One home has many IPv6 addresses.
    homes = [limits.visitor(passed_on("secret", f"2001:db8:0:{n}")) for n in ("1::1", "1::2", "2::1")]
    assert homes[0] == homes[1] != homes[2]


def test_one_visitor_cannot_take_every_invitation_place(client, monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "off")
    monkeypatch.setenv("OPENCLAY_WEBSITE_TOKEN", "secret")

    def ask(visitor):
        headers = {"X-Website-Token": "secret", "X-Visitor": visitor}
        path = "/v1/invite-requests"
        return client.post(path, json={"email": "a@example.org"}, headers=headers).status_code

    assert [ask("203.0.113.9") for _ in range(7)] == [404] * 5 + [429] * 2
    assert ask("203.0.113.10") == 404


def test_names_that_do_not_come_back_are_forgotten(monkeypatch):
    limits.buckets.clear()
    monkeypatch.setattr(limits, "cleaned", 0.0)
    for n in range(50):
        limits.spend(("made up", n), 5, 60, 100.0)
    limits.spend("regular", 5, 3600, 3000.0)
    assert len(limits.buckets) == 51
    limits.spend("new", 5, 60, 3800.0)
    assert set(limits.buckets) == {"regular", "new"}
