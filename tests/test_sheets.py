import logging
from datetime import timedelta

import pytest
from sqlalchemy import select
from test_research import imported
from test_workspaces import account

from shared import hooks
from shared.models import SheetLink

SHEET = "1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms"
LINK = f"https://docs.google.com/spreadsheets/d/{SHEET}/edit?usp=sharing#gid=42"
FILE = "https://doc-08-sheets.googleusercontent.com/export/abc"
CSV = {"Content-Type": "text/csv"}


@pytest.fixture
def google(monkeypatch):
    sent, replies = [], []

    def request(method, url, body, headers, limit=0, timeout=10):
        sent.append(url)
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(hooks, "request", request)
    return sent, replies


def read(client, link=LINK):
    return client.post("/v1/sheets/read", json={"link": link})


def test_reads_the_tab_that_the_link_points_to(client, google):
    sent, replies = google
    replies += [(307, {"Location": FILE}, b""), (200, CSV, "site\né.com".encode())]
    assert read(client).json() == {"csv_text": "site\né.com"}
    address = f"https://docs.google.com/spreadsheets/d/{SHEET}/export?format=csv"
    assert sent == [address + "&gid=42", FILE]
    replies.append((200, CSV, b"site\na.com"))
    assert read(client, LINK.split("/edit")[0]).is_success
    assert sent[-1] == address


@pytest.mark.parametrize(
    "link",
    [
        "https://example.com/spreadsheets/d/" + SHEET,
        "https://docs.google.com.example.com/spreadsheets/d/" + SHEET,
        "https://docs.google.com@example.com/spreadsheets/d/" + SHEET,
        "https://docs.google.com/document/d/" + SHEET,
        "https://docs.google.com/spreadsheets/d/../../x",
        "https://[",
        "my sheet",
    ],
)
def test_only_asks_google_for_sheets(client, google, link):
    assert read(client, link).status_code == 422
    assert not google[0]


@pytest.mark.parametrize(
    "reply",
    [
        (302, {"Location": "https://accounts.google.com/ServiceLogin"}, b""),
        (302, {"Location": "http://169.254.169.254/"}, b""),
        (302, {"Location": "https://evilgoogleusercontent.com/"}, b""),
        (200, {"Content-Type": "text/html; charset=utf-8"}, b"<html>"),
        (404, {}, b""),
    ],
)
def test_explains_a_sheet_that_is_not_shared(client, google, reply):
    sent, replies = google
    replies.append(reply)
    refused = read(client)
    assert refused.status_code == 422 and "Anyone with the link" in refused.text
    assert len(sent) == 1


def test_explains_a_sheet_that_does_not_arrive(client, google):
    google[1].extend([ValueError(), OSError(), (429, {}, b"")])
    assert [read(client).status_code for _ in range(3)] == [422, 422, 503]


@pytest.fixture
def owner(client, db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    _, headers = account(db, "agency")
    client.headers.update(headers)
    return headers


def test_a_live_link_serves_the_current_rows_until_it_ends(client, db, owner):
    table = imported(client)
    path = f"/v1/tables/{table}/sheet-link"
    assert client.get(path).json() == {"created_at": None, "expires_at": None}
    made = client.post(path)
    assert made.status_code == 201 and made.headers["cache-control"] == "no-store"
    first = made.json()["link"]
    assert first.split("/")[-1].removesuffix(".csv") not in str(
        vars(db.scalar(select(SheetLink)))
    )
    assert client.get(path).json()["created_at"]

    def public(link):
        return client.get(link, headers={"Authorization": ""})

    page = public(first)
    assert page.is_success and page.headers["content-type"].startswith("text/csv")
    assert page.text == client.get(f"/v1/tables/{table}/export").text
    row = client.get(f"/v1/tables/{table}").json()["rows"][0]
    renamed = {"inputs": {"domain": "new.example"}}
    assert client.patch(f"/v1/tables/{table}/rows/{row['id']}", json=renamed).is_success
    assert "new.example" in public(first).text

    second = client.post(path).json()["link"]
    assert public(first).status_code == 404 and public(second).is_success
    assert client.delete(path).status_code == 204
    assert public(second).status_code == 404
    assert client.delete(path).status_code == 404


def test_a_live_link_ends_after_90_days(client, db, owner):
    table = imported(client)
    path = f"/v1/tables/{table}/sheet-link"
    link = client.post(path).json()["link"]
    saved = db.scalar(select(SheetLink))
    for days, status in ((89, 200), (2, 404)):
        saved.created_at -= timedelta(days=days)
        db.commit()
        assert client.get(link, headers={"Authorization": ""}).status_code == status
    state = client.get(path).json()
    assert state["created_at"] < state["expires_at"]
    fresh = client.post(path).json()["link"]
    assert client.get(fresh, headers={"Authorization": ""}).is_success


def test_only_an_owner_of_the_workspace_can_make_a_live_link(client, db, owner):
    table = imported(client)
    path = f"/v1/tables/{table}/sheet-link"
    _, other = account(db, "other")
    _, member = account(db, "staff", role="member")
    for headers, status in ((other, 404), (member, 403)):
        for method in ("GET", "POST", "DELETE"):
            assert client.request(method, path, headers=headers).status_code == status
    assert db.scalar(select(SheetLink)) is None


def test_deleting_the_table_ends_its_live_link(client, db, owner):
    table = imported(client)
    link = client.post(f"/v1/tables/{table}/sheet-link").json()["link"]
    name = client.get(f"/v1/tables/{table}").json()["name"]
    gone = client.delete(f"/v1/tables/{table}", params={"confirm": name})
    assert gone.status_code == 204, gone.text
    assert client.get(link).status_code == 404


def test_a_live_link_can_only_be_read_so_often(client, owner):
    table = imported(client)
    link = client.post(f"/v1/tables/{table}/sheet-link").json()["link"]
    codes = [client.get(link).status_code for _ in range(61)]
    assert codes == [200] * 60 + [429]


def test_the_server_log_never_shows_a_live_link(caplog):
    log = logging.getLogger("uvicorn.access")
    for path in ("/v1/sheets/secret.csv", "/v1/sheets/secret.csv?x=1"):
        record = log.makeRecord(log.name, 20, "", 0, "%s %s", ("GET", path), None)
        assert log.filter(record)
        assert "secret" not in record.getMessage()
