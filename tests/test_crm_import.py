import httpx
from sqlalchemy import select
from test_workspace_integrations import salesforce_sign_in as salesforce_sign_in  # noqa: PLC0414
from test_workspace_integrations import save
from test_workspace_integrations import team as team  # noqa: PLC0414
from test_workspaces import account

from integrations import hubspot, salesforce
from shared.models import Row, Workspace

BASE = "/v1/tables/import/crm/"


def test_hubspot_refresh_keeps_identity_missing_fields_and_absent_rows(
    client, db, team, monkeypatch
):
    _, _, alice, bob = team
    path = BASE + "hubspot"
    assert client.post(path, json={}).status_code == 422
    save(client, "hubspot")
    calls = []

    def respond(request):
        assert (
            request.method == "GET" and request.url.path == "/crm/v3/objects/companies"
        )
        assert request.headers["Authorization"] == "Bearer pat-test"
        calls.append(request.url)
        if len(calls) == 1:
            body = {
                "results": [
                    {
                        "id": "42",
                        "properties": {
                            "name": "Alpha",
                            "domain": "www.alpha.org",
                            "city": "Paris",
                            "numberofemployees": "0",
                        },
                    }
                ],
                "paging": {"next": {"after": "x&y", "link": "https://ignore.invalid/"}},
            }
        elif len(calls) == 2:
            assert request.url.params["after"] == "x&y"
            body = {
                "results": [
                    {"id": "43", "properties": {"name": "Beta", "domain": "alpha.org"}}
                ]
            }
        else:
            body = {
                "results": [
                    {
                        "id": "42",
                        "properties": {
                            "name": "New",
                            "website": "https://www.acme.org/home",
                            "city": None,
                        },
                    },
                    {"id": "44", "properties": {"name": "Delta"}},
                ]
            }
        return httpx.Response(200, json=body, request=request)

    make = hubspot.HubSpot
    monkeypatch.setattr(
        hubspot,
        "HubSpot",
        lambda token: make(token, transport=httpx.MockTransport(respond)),
    )
    created = client.post(path, json={"name": "Companies"})
    assert created.is_success, created.text
    t = created.json()["table_id"]
    assert created.json()["inserted"] == 2

    def rows():
        db.expire_all()
        return {
            r.row_key: (r.id, r.inputs)
            for r in db.scalars(select(Row).filter_by(table_id=t))
        }

    before = rows()
    assert before["42"][1]["domain"] == "alpha.org"
    client.headers.update(bob)
    assert client.post(path, json={"table_id": t}).status_code == 404
    client.headers.update(alice)
    assert client.post(BASE + "salesforce", json={"table_id": t}).status_code == 422
    assert client.post(path, json={"table_id": t}).json() == {
        "table_id": t,
        "next_cursor": None,
        "inserted": 1,
        "updated": 1,
    }
    assert client.post(path, json={"table_id": t}).json() == {
        "table_id": t,
        "next_cursor": None,
        "inserted": 0,
        "updated": 0,
    }
    after = rows()
    assert before["43"] == after["43"] and before["42"][0] == after["42"][0]
    assert after["42"][1] == before["42"][1] | {
        "domain": "acme.org",
        "name": "New",
        "website": "https://www.acme.org/home",
    }
    assert after["44"][1]["domain"] == "" and len(calls) == 4


def test_salesforce_read_only_and_atomic_paging(
    client, db, team, salesforce_sign_in, monkeypatch
):
    from integrations.salesforce import VERSION

    save(client, "salesforce")
    path = BASE + "salesforce"
    invalid = False

    def respond(request):
        assert (
            request.method == "GET"
            and request.headers["Authorization"] == "Bearer sf-test"
        )
        if request.url.path.endswith("/query"):
            assert "FROM Account ORDER BY Id" in request.url.params["q"]
            body = {
                "done": False,
                "records": [
                    {
                        "Id": "001A",
                        "Name": "New" if invalid else "First",
                        "Website": "https://a.example.org",
                        "NumberOfEmployees": 10,
                    }
                ],
                "nextRecordsUrl": "https://other.invalid/query/token"
                if invalid
                else f"/services/data/{VERSION}/query/abc-2",
            }
        else:
            assert request.url.path.endswith("/query/abc-2")
            body = {"done": True, "records": [{"Id": "001B", "Name": "Second"}]}
        return httpx.Response(200, json=body, request=request)

    make = salesforce.Salesforce
    monkeypatch.setattr(
        salesforce,
        "Salesforce",
        lambda url, token: make(url, token, transport=httpx.MockTransport(respond)),
    )
    created = client.post(path, json={})
    assert created.is_success, created.text
    t = created.json()["table_id"]
    assert created.json()["inserted"] == 2
    invalid = True
    failed = client.post(path, json={"table_id": t})
    assert (
        failed.status_code == 502
        and "token" not in failed.text
        and "sf-test" not in failed.text
    )
    a = db.scalar(select(Row).filter_by(table_id=t, row_key="001A"))
    assert (
        a.inputs["name"] == "First"
        and a.inputs["employees"] == "10"
        and a.inputs["domain"] == "a.example.org"
    )


def test_crm_permissions_and_test_mode(client, db, team):
    wid, *_ = team
    save(client, "hubspot")
    db.get(Workspace, wid).test_mode = True
    db.commit()
    assert client.post(BASE + "hubspot", json={}).status_code == 409
    _, member = account(db, "member", role="member")
    assert client.post(BASE + "hubspot", json={}, headers=member).status_code == 403


def test_bulk_import_cursor_survives_failure_and_replay(client, db, team, monkeypatch):
    from sqlalchemy import func

    save(client, "hubspot")
    path = BASE + "hubspot"
    pages = []

    def respond(request):
        start = int(request.url.params.get("after", 0))
        pages.append(start)
        if start == 5000 and len(pages) == 51:
            return httpx.Response(503, text="private upstream details")
        body = {
            "results": [
                {"id": str(i), "properties": {"name": f"Company {i}"}}
                for i in range(start, start + 100)
            ]
        }
        if start < 5000:
            body["paging"] = {"next": {"after": str(start + 100)}}
        return httpx.Response(200, json=body)

    make = hubspot.HubSpot
    monkeypatch.setattr(
        hubspot,
        "HubSpot",
        lambda token: make(token, transport=httpx.MockTransport(respond)),
    )
    first = client.post(path, json={}).json()
    t = first["table_id"]
    assert first["inserted"] == 5000 and len(pages) == 50
    cursor = first["next_cursor"]
    assert cursor
    assert client.post(path, json={"cursor": cursor}).status_code == 422
    assert (
        client.post(path, json={"table_id": t, "cursor": "invalid"}).status_code == 422
    )
    body = {"table_id": t, "cursor": cursor}
    failed = client.post(path, json=body)
    assert failed.status_code == 502 and "private" not in failed.text
    count = select(func.count()).select_from(Row).filter_by(table_id=t)
    assert db.scalar(count) == 5000
    last = client.post(path, json=body).json()
    assert last["inserted"] == 100 and last["next_cursor"] is None
    assert client.post(path, json=body).json()["inserted"] == 0
    assert db.scalar(count) == 5100
