"""Text, files and websites that are slow on purpose must not hold up anyone else."""

import random
import re
import socket
import ssl
import threading
import time
from datetime import UTC, datetime, timedelta

import anyio
import pytest
import urllib3
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from test_research import imported
from test_sheets import owner  # noqa: F401

from api import sheets
from api.csv_io import Download
from shared import hooks
from shared.calculation import calculate, parse
from shared.http_column import PLACE, send
from shared.provider_runtime import ProviderError


@pytest.mark.parametrize(
    "text",
    [
        "{{" + " " * 200_000,
        "{{a" + " " * 200_000,
        "{{a " * 50_000,
        "{{" + "a " * 100_000,
        "{{secret." + " " * 200_000 + "}",
        "{" * 200_000,
    ],
)
def test_reading_placeholders_takes_no_longer_than_the_text(text):
    began = time.monotonic()
    assert not PLACE.search(text)
    assert time.monotonic() - began < 1


def test_placeholders_are_read_as_before():
    before = re.compile(r"\{\{\s*(secret\.)?([^{}]+?)\s*\}\}")
    letters = random.Random(7)
    pieces = ["{{", "}}", "{", "}", " ", "\n", "a", "b c", "secret.", "é", "."]
    for _ in range(20_000):
        text = "".join(letters.choices(pieces, k=letters.randint(1, 9)))
        found = before.findall(text)
        # A placeholder without a name used to be read as one named by a space.
        if all(name.strip() and name != "secret." for _, name in found):
            blank = re.search(r"\{\{\s*(secret\.)?\s*\}\}", text)
            assert blank or PLACE.findall(text) == found, text


@pytest.mark.parametrize(
    "formula",
    [
        '"zzcolumn9q" & {{a}}',
        "zzcolumn1q + {{a}}",
        "\uff5azcolumn1q + {{a}}",
        '"\\x7azcolumn9q" & {{a}}',
        '"zzcolumn" "9q" & {{a}}',
        '"zzcolumn' + "9" * 3000 + 'q" & {{a}}',
    ],
)
def test_a_formula_cannot_name_a_column_that_is_not_there(formula):
    with pytest.raises(ValueError, match="cannot contain"):
        parse(formula)


@pytest.mark.parametrize(
    "formula",
    [
        '"' + "{{a}}" * 700 + '"',
        "LEN([" + ", ".join(["{{a}}"] * 100) + "])",
        "JOIN({{a}}, {{a}}, {{a}}, {{a}})",
    ],
)
def test_a_formula_cannot_fill_the_memory(formula):
    assert calculate(formula, {"a": "x" * 400_000}) is None
    assert calculate(formula, {"a": "x"}) is not None


def test_a_deeply_nested_reply_is_refused(monkeypatch):
    raw = b"[" * 5000 + b"]" * 5000
    monkeypatch.setattr(hooks, "request", lambda *a: (200, {}, raw))
    request = {"method": "GET", "url": "https://a.example", "body": None, "headers": {}}
    with pytest.raises(ProviderError, match="JSON"):
        send(request, [])


@pytest.fixture
def website(tmp_path):
    """A website that sends one byte at a time and never finishes."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    pem = tmp_path / "site.pem"
    pem.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + cert.public_bytes(serialization.Encoding.PEM)
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pem)
    server = socket.create_server(("127.0.0.1", 0))
    stop = threading.Event()
    begin = []

    def serve():
        try:
            with context.wrap_socket(server.accept()[0], server_side=True) as reader:
                reader.recv(4096)
                reader.sendall(begin[0])
                while not stop.wait(0.05):
                    reader.sendall(b"a")
        except OSError:
            pass

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    yield server.getsockname()[1], begin
    stop.set()
    server.close()
    thread.join(5)


@pytest.mark.parametrize(
    "start",
    [
        b"HTTP/1.1 200 OK\r\nX-Slow: ",
        b"HTTP/1.1 200 OK\r\nContent-Length: 90000\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n",
    ],
)
def test_a_website_cannot_stretch_the_time_limit(website, monkeypatch, start):
    port, begin = website
    begin.append(start)
    pool = urllib3.HTTPSConnectionPool
    monkeypatch.setattr(
        hooks.urllib3,
        "HTTPSConnectionPool",
        lambda ip, **_: pool("127.0.0.1", port, cert_reqs="CERT_NONE"),
    )
    monkeypatch.setattr(hooks, "public", lambda address: True)
    here = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))
    monkeypatch.setattr(hooks.socket, "getaddrinfo", lambda *a, **kw: [here])
    began = time.monotonic()
    with pytest.raises((ValueError, OSError, urllib3.exceptions.HTTPError)):
        hooks.request("GET", "https://slow.example", None, {}, 500_000, 1)
    assert time.monotonic() - began < 2


class Database:
    released = False

    def commit(self):
        self.released = True


def test_a_slow_download_holds_no_connection_and_ends():
    db = Database()
    reply = Download(db, iter(["a,b\n"] * 100_000), {})
    assert db.released
    reply.longest = 0.2

    async def read():
        async def send(message):
            await anyio.sleep_forever()

        await reply({"type": "http", "asgi": {"spec_version": "2.4"}}, None, send)

    began = time.monotonic()
    anyio.run(read)
    assert time.monotonic() - began < 2 and reply.file.closed


def test_a_live_link_is_read_before_it_is_sent(client, owner, monkeypatch):  # noqa: F811
    link = client.post(f"/v1/tables/{imported(client)}/sheet-link").json()["link"]
    seen = []

    class Watched(Download):
        def __init__(self, session, rows, headers):
            super().__init__(session, rows, headers)
            seen.append(session.in_transaction())

    monkeypatch.setattr(sheets, "Download", Watched)
    page = client.get(link, headers={"Authorization": ""})
    assert page.text.count("\n") == 2 and seen == [False]
