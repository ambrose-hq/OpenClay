"""Provider-shaped fixtures, with no live credentials or network."""

import json
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select
from test_research import add, run
from test_workspace_integrations import team as team  # noqa: PLC0414
from test_workspaces import account

from integrations import company_records, crm_fields
from shared import hooks
from shared.models import Evidence, Integration, Row, Workspace

TOKEN = "test-company-token"
INSTANCE = "https://tenant.pipedrive.com"
ATTIO_ID = "a134db89-3225-4549-b525-59c127ab98ac"
CUSTOM = "12ab" * 10
CREDS = {
    "pipedrive": {"token": TOKEN, "instance_url": INSTANCE},
    "attio": {"token": TOKEN},
}
IMPORT = "/v1/tables/import/crm/"
ROOT = "/v1/integrations/"


@pytest.fixture(params=CREDS)
def provider(request, client, team):
    name = request.param
    saved = client.put(ROOT + name, json=CREDS[name])
    assert saved.json() == {"provider": name, "masked": "****oken", "events": []}
    return name


def response(data):
    return 200, {}, json.dumps(data).encode()


def test_round_trip_refresh_retry_and_proof(client, db, provider, monkeypatch):
    written = []
    name = "Acme"

    def respond(method, url, body, headers, **kwargs):
        assert TOKEN not in url
        if provider == "pipedrive":
            assert headers["x-api-token"] == TOKEN
            base = INSTANCE + "/api/v2/organizations"
            if "/organizationFields?" in url:
                return response(
                    {
                        "success": True,
                        "data": [
                            {
                                "field_code": CUSTOM,
                                "field_name": "Answer",
                                "field_type": "varchar",
                            }
                        ],
                    }
                )
            if method == "GET":
                assert url.startswith(base + "?")
                item = {
                    "id": 42,
                    "name": name,
                    "employee_count": 0,
                    "website": "https://www.acme.org/about",
                    "address": {"locality": "Lyon", "country": "France"},
                }
                return response(
                    {"success": True, "data": [item], "additional_data": {}}
                )
            assert method == "PATCH" and url == base + "/42"
            written.append(json.loads(body))
            return response({"success": True, "data": {"id": 42}})
        assert headers["Authorization"] == "Bearer " + TOKEN
        base = "https://api.attio.com/v2/objects/companies/records"
        identity = {"record_id": ATTIO_ID}
        if "/attributes?" in url:
            return response(
                {
                    "data": [
                        {
                            "api_slug": "openclay_answer",
                            "title": "Answer",
                            "type": "text",
                            "is_writable": True,
                        }
                    ]
                }
            )
        if method == "POST":
            assert url == base + "/query" and json.loads(body) == {
                "limit": 100,
                "offset": 0,
            }
            values = {
                "name": [{"value": name}],
                "domains": [{"domain": "acme.org"}],
                "primary_location": [{"locality": "Lyon", "country_code": "FR"}],
                "employee_range": [{"option": {"title": "1-10"}}],
            }
            return response({"data": [{"id": identity, "values": values}]})
        assert method == "PUT" and url == base + "/" + ATTIO_ID
        written.append(json.loads(body))
        return response({"data": {"id": identity}})

    monkeypatch.setattr(hooks, "request", respond)
    path = IMPORT + provider
    created = client.post(path, json={}).json()
    t = created["table_id"]
    assert created == {"table_id": t, "inserted": 1, "updated": 0, "next_cursor": None}
    name = "Acme Ltd"
    for expected in (1, 0):
        result = client.post(path, json={"table_id": t}).json()
        assert result["inserted"] == 0 and result["updated"] == expected
    row = db.scalars(select(Row).filter_by(table_id=t)).one()
    pipe = provider == "pipedrive"
    assert row.row_key == row.inputs[provider + "_id"] == ("42" if pipe else ATTIO_ID)
    assert row.inputs["domain"] == "acme.org" and row.inputs["city"] == "Lyon"
    assert row.inputs["employees"] == ("0" if pipe else "1-10")
    assert add(
        client,
        t,
        source="input",
        name="answer",
        input_field="name",
        value_type="string",
    ).is_success
    assert run(client, db, t)["done"] == 1
    db.commit()
    push = f"/v1/tables/{t}/push/{provider}"
    body = {"mapping": {"answer": CUSTOM if pipe else "openclay_answer"}}
    for _ in range(2):
        result = client.post(push, json=body)
        assert result.json() == {
            "updated": 1,
            "created": 0,
            "left_out": 0,
            "failed": [],
            "next_cursor": None,
        }
    expected = (
        {"custom_fields": {CUSTOM: name}}
        if pipe
        else {"data": {"values": {"openclay_answer": name}}}
    )
    assert written == [expected, expected]
    monkeypatch.setattr(
        "api.grid.rejected", lambda db, *_: set(db.scalars(select(Evidence.id)))
    )
    assert client.post(push, json=body).json()["updated"] == 0
    assert len(written) == 2
    db.get(Workspace, row.workspace_id).test_mode = True
    db.commit()
    assert client.post(push, json=body).json() == {"test_mode": True, "rows": 1}
    assert len(written) == 2


def test_pages(provider, client, monkeypatch):
    offsets = []
    monkeypatch.setattr(company_records, "PAGE_SIZE", 1)

    def respond(method, url, body, headers, **kwargs):
        if provider == "pipedrive":
            offsets.append(parse_qs(urlsplit(url).query).get("cursor"))
            if len(offsets) == 1:
                return response(
                    {
                        "success": True,
                        "data": [{"id": 4}],
                        "additional_data": {"next_cursor": "a&b=2"},
                    }
                )
            return response({"success": True, "data": []})
        offsets.append(json.loads(body)["offset"])
        if len(offsets) == 1:
            return response({"data": [{"id": {"record_id": ATTIO_ID}, "values": {}}]})
        return response({"data": []})

    monkeypatch.setattr(hooks, "request", respond)
    result = client.post(IMPORT + provider, json={}).json()
    assert result["inserted"] == 1 and result["next_cursor"] is None
    assert offsets == ([None, ["a&b=2"]] if provider == "pipedrive" else [0, 1])


def test_workspace_owner_and_sandbox(client, db, team, provider, monkeypatch):
    wid, t, alice, bob = team
    path = ROOT + provider
    push = f"/v1/tables/{t}/push/{provider}"
    payload = {"mapping": {"employees": "name"}, "id_field": "count"}
    monkeypatch.setattr(
        hooks, "request", lambda *a, **kw: pytest.fail("unexpected request")
    )
    saved = db.scalar(
        select(Integration).filter_by(workspace_id=wid, provider=provider)
    )
    assert (
        TOKEN.encode() not in saved.ciphertext
        and TOKEN not in client.get("/v1/integrations").text
    )
    access = client.post("/v1/access-keys", json={"name": "integration"}).json()[
        "token"
    ]
    _, member = account(db, "member", role="member")
    for headers in (member, {"Authorization": "Bearer " + access}):
        assert (
            client.put(path, headers=headers, json=CREDS[provider]).status_code == 403
        )
        assert client.delete(path, headers=headers).status_code == 403
        assert client.get("/v1/integrations", headers=headers).status_code == 403
        assert client.post(push, json=payload, headers=headers).status_code == 403
    assert client.post(IMPORT + provider, headers=member, json={}).status_code == 403
    client.headers.update(bob)
    assert client.get("/v1/integrations").json() == []
    assert client.delete(path).status_code == 404
    assert client.post(IMPORT + provider, json={}).status_code == 422
    assert client.put(
        path, json=CREDS[provider] | {"token": "different-token"}
    ).is_success
    assert client.post(IMPORT + provider, json={"table_id": t}).status_code == 404
    assert client.post(push, json=payload).status_code == 404
    client.headers.update(alice)
    db.get(Workspace, wid).test_mode = True
    db.commit()
    assert client.post(IMPORT + provider, json={}).status_code == 409
    assert client.post(push, json=payload | {"id_field": "missing"}).status_code == 422
    assert client.delete(path).status_code == 204


def test_push_selection():
    columns = ["gate", "zero", "off", "blank", "absent", "rejected", "old", "list"]
    row = {
        "inputs": {"record": "12"},
        "values": {
            "0": True,
            "1": 0,
            "2": False,
            "3": "  ",
            "5": "bad",
            "6": "stale",
            "7": [],
        },
        "weak": [5],
        "outdated": [6],
    }

    failed = []

    def updates(*rows):
        data = {
            "columns": [{"id": i, "name": name} for i, name in enumerate(columns)],
            "rows": rows,
        }
        return company_records.updates(
            "pipedrive", data, {c: c for c in columns[1:]}, "record", "gate", failed
        )

    assert updates(row, row) == {"12": {"zero": 0, "off": False}}
    assert not updates(
        row | {"weak": [0]}, row | {"outdated": [0]}, row | {"inputs": {}}
    )
    assert not updates(row | {"values": {"0": True, "3": None, "7": [""]}})
    assert not updates(row, row | {"values": {"0": True, "1": 1}})
    assert [item["record"] for item in failed] == ["12"]


def test_provider_errors_do_not_echo_or_follow_redirects(
    provider, client, db, team, monkeypatch
):
    _, t, *_ = team
    calls = []

    def redirect(method, url, body, headers, **kwargs):
        calls.append(url)
        return 307, {"Location": "https://other.example/"}, TOKEN.encode()

    monkeypatch.setattr(hooks, "request", redirect)
    result = client.post(IMPORT + provider, json={})
    assert result.status_code == 502 and TOKEN not in result.text
    row = db.scalar(select(Row).filter_by(table_id=t))
    row.inputs = row.inputs | {"domain": "42" if provider == "pipedrive" else ATTIO_ID}
    db.commit()
    path = f"/v1/tables/{t}/push/{provider}"
    body = {"mapping": {"employees": "name"}, "id_field": "domain"}
    assert (
        client.post(path, json=body | {"mapping": {"employees": "../id"}}).status_code
        == 422
    )
    result = client.post(path, json=body)
    assert result.status_code == 502 and TOKEN not in result.text
    assert len(calls) == 2 and all("other.example" not in url for url in calls)


def test_private_resolution_rejected_before_request(provider, client, monkeypatch):
    monkeypatch.setattr(
        hooks.socket,
        "getaddrinfo",
        lambda *a, **kw: [
            (None, None, None, None, ("8.8.8.8", 443)),
            (None, None, None, None, ("10.0.0.1", 443)),
        ],
    )
    monkeypatch.setattr(
        hooks.urllib3, "HTTPSConnectionPool", lambda *a, **kw: pytest.fail("connected")
    )
    assert client.post(IMPORT + provider, json={}).status_code == 502


def test_destination_restrictions(client, team):
    for url in (
        "http://tenant.pipedrive.com",
        "https://127.0.0.1",
        "https://x.pipedrive.com.evil.org",
        "https://tenant.pipedrive.com/path",
        "https://token@tenant.pipedrive.com",
        "https://a.pipedrive.com:8443",
    ):
        result = client.put(
            ROOT + "pipedrive", json={"token": TOKEN, "instance_url": url}
        )
        assert result.status_code == 422 and TOKEN not in result.text
    assert client.put(ROOT + "attio", json=CREDS["pipedrive"]).status_code == 422


def test_failed_second_page_does_not_commit_first(provider, client, db, monkeypatch):
    from shared.models import Table

    monkeypatch.setattr(company_records, "PAGE_SIZE", 1)
    original = set(db.scalars(select(Table.id)))
    pages = iter(
        [
            {
                "success": True,
                "data": [{"id": 1}],
                "additional_data": {"next_cursor": "more"},
            }
            if provider == "pipedrive"
            else {"data": [{"id": {"record_id": ATTIO_ID}, "values": {}}]},
            {"success": True, "data": {}, "error": TOKEN},
        ]
    )
    monkeypatch.setattr(hooks, "request", lambda *a, **kw: response(next(pages)))
    result = client.post(IMPORT + provider, json={})
    assert result.status_code == 502 and TOKEN not in result.text
    assert set(db.scalars(select(Table.id))) == original


def test_retry_after_lost_acknowledgement(provider, monkeypatch):
    pipe = provider == "pipedrive"
    key = "17" if pipe else ATTIO_ID
    saved = {"untouched": "keep"}
    requests = []

    def update(method, url, body, headers, **kwargs):
        assert method == ("PATCH" if pipe else "PUT") and url.endswith("/" + key)
        data = json.loads(body)
        saved.update(data if pipe else data["data"]["values"])
        requests.append((method, url, body))
        if len(requests) == 1:
            raise TimeoutError
        return response(
            {"success": True, "data": {"id": 17 if pipe else {"record_id": key}}}
        )

    monkeypatch.setattr(hooks, "request", update)
    values = {"employee_count": 0} if pipe else {"labels": ["Qualified", "Active"]}
    definitions = {
        "employee_count": crm_fields.Field("Employees", "int"),
        "labels": crm_fields.Field("Labels", "select", multiple=True),
    }
    failed = []
    assert (
        company_records.push(
            provider, CREDS[provider], {key: values}, definitions, failed
        )
        == 0
    )
    assert failed[0]["record"] == key
    assert (
        company_records.push(provider, CREDS[provider], {key: values}, definitions, [])
        == 1
    )
    assert requests[0] == requests[1]
    assert saved == {"untouched": "keep", **values}


def test_a_slow_crm_ends_the_send(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(company_records.time, "monotonic", lambda: now[0])

    def slow(provider, fields, key, values):
        now[0] += company_records.LONGEST * 0.6

    monkeypatch.setattr(company_records, "update", slow)
    definitions = {"employee_count": crm_fields.Field("Employees", "int")}
    pending = {str(key): {"employee_count": key} for key in (1, 2, 3, 4)}
    failed = []
    sent = company_records.push("pipedrive", {}, pending, definitions, failed)
    assert sent == 2 and [f["record"] for f in failed] == ["3", "4"]
    assert "too slowly" in failed[0]["errors"][0]["message"]
