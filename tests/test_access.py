"""Who may do what, checked against the real API."""

import inspect
import socket
import types
import typing

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select
from test_workspaces import account

from clients import actions
from shared.auth import issue_token
from shared.models import Membership, User
from shared.pages import download
from shared.provider_runtime import ProviderError


@pytest.fixture
def people(db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    monkeypatch.setenv("OPENCLAY_ENCRYPTION_KEY", Fernet.generate_key().decode())
    wid, owner = account(db, "agency")
    uid = db.scalar(select(User.id).filter_by(email="agency@example.org"))
    user = User(email="member@example.org")
    db.add(user)
    db.flush()
    db.add(Membership(workspace_id=wid, user_id=user.id, role="member"))
    db.flush()

    def token(who, kind):
        return {"Authorization": "Bearer " + issue_token(db, wid, who, kind=kind)}

    return {
        "owner": owner,
        "owner key": token(uid, "access"),
        "member": token(user.id, "session"),
        "member key": token(user.id, "access"),
    }


def test_only_owners_change_provider_keys(client, people):
    body = {"provider": "openai", "key": "owner-secret-1"}
    for who in ("member", "member key"):
        assert client.post("/v1/keys", json=body, headers=people[who]).status_code == 403
    key = client.post("/v1/keys", json=body, headers=people["owner"]).json()
    for who in ("member", "member key"):
        for path in (f"/v1/keys/{key['id']}", f"/keys/{key['id']}"):
            assert client.delete(path, headers=people[who]).status_code == 403
        listed = client.get("/v1/keys", headers=people[who]).json()
        assert listed == [{**key, "masked": "****et-1"}]
    # Partners set up a client workspace with its owner's access key.
    path = f"/v1/keys/{key['id']}"
    assert client.delete(path, headers=people["owner key"]).status_code == 204


def example(name, kind):
    known = {"kind": "research", "key_type": "text", "domain": "example.org"}
    if typing.get_origin(kind) is typing.Literal:
        return typing.get_args(kind)[0]
    if name in known:
        return known[name]
    if isinstance(kind, types.UnionType):
        kind = typing.get_args(kind)[0]
    base = typing.get_origin(kind) or kind
    return {int: 1, float: 1, str: "x", bool: True, dict: {}, list: []}[base]


def test_an_owners_key_can_use_every_tool(client, people, monkeypatch):
    """A tool the API always refuses would only waste an agent's time."""
    refused = []

    def request(method, path, body=None):
        path = path if path.startswith("/v1/") else "/v1" + path
        response = client.request(method, path, json=body, headers=people["owner key"])
        missing = response.status_code == 404 and "Not Found" in response.text
        if response.status_code in (401, 403, 405) or missing:
            refused.append((method, path, response.status_code))
        return {}

    monkeypatch.setattr(actions, "request", request)
    for tool in actions.operations:
        hints = typing.get_type_hints(tool)
        required = [
            name
            for name, p in inspect.signature(tool).parameters.items()
            if p.default is p.empty
        ]
        tool(**{name: example(name, hints[name]) for name in required})
    assert refused == []


@pytest.mark.parametrize(
    "address",
    ["127.0.0.1", "10.0.0.5", "169.254.169.254", "::1", "::ffff:10.0.0.5", "64:ff9b::7f00:1"],
)
def test_pages_never_reach_a_private_address(monkeypatch, address):
    answer = [(0, 0, 0, "", (address, 80))]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: answer)
    with pytest.raises(ProviderError, match="Only public pages"):
        download("http://example.org/")
