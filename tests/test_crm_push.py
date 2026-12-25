import json

import pytest
from test_company_records import CREDS, CUSTOM, ROOT, TOKEN, response
from test_research import add, run
from test_workspace_integrations import save
from test_workspace_integrations import team as team  # noqa: PLC0414
from test_workspaces import account

from api.integrations import PushPage
from integrations import company_records, crm_fields, salesforce
from shared import hooks
from shared.models import Workspace


def pipe_fields():
    return response(
        {
            "success": True,
            "data": [
                {"field_code": "id", "field_type": "int", "field_name": "ID"},
                {
                    "field_code": CUSTOM,
                    "field_type": "varchar",
                    "field_name": "Good fit",
                },
                {
                    "field_code": "b" * 40,
                    "field_type": "text",
                    "field_name": "Secret",
                    "is_writable": False,
                },
            ],
        }
    )


def test_batched_push_continues_after_failures_and_retries_same_record(
    client, db, team, monkeypatch
):
    assert client.put(ROOT + "pipedrive", json=CREDS["pipedrive"]).is_success
    table = client.post(
        "/tables/import",
        json={
            "csv_text": "Site,ID,Good\n"
            + "".join(
                f"{i}.example.org,{i},{'true' if i % 2 else 'false'}\n"
                for i in range(1, 8)
            ),
            "mapping": {"Site": "domain", "ID": "pipedrive_id", "Good": "good"},
            "row_key_field": "domain",
        },
    ).json()["table_id"]
    assert add(
        client, table, source="input", name="fit", input_field="good", value_type="bool"
    ).is_success
    assert run(client, db, table)["done"] == 7
    db.commit()

    monkeypatch.setattr(PushPage, "limit", 5)
    waited, sent = [], []
    monkeypatch.setattr(company_records.time, "sleep", waited.append)

    def respond(method, url, body, headers, **kw):
        assert not db.in_transaction()
        if method == "GET":
            return pipe_fields()
        assert method == "PATCH"
        key = int(url.rsplit("/", 1)[1])
        assert json.loads(body) == {
            "custom_fields": {CUSTOM: "Yes" if key % 2 else "No"}
        }
        sent.append(key)
        if key == 3 and sent.count(3) == 1:
            return 429, {"Retry-After": "2"}, b""
        if key in (2, 4, 6):
            return {2: 404, 4: 422, 6: 400}[key], {}, TOKEN.encode()
        return response({"success": True, "data": {"id": key}})

    monkeypatch.setattr(hooks, "request", respond)
    path = f"/v1/tables/{table}/push/pipedrive"
    body = {"mapping": {"fit": CUSTOM}}
    result = client.post(path, json=body)
    assert result.is_success and TOKEN not in result.text
    page = result.json()
    assert page["updated"] == 3 and sent == [1, 2, 3, 3, 4, 5] and waited == [2]
    assert [f["record"] for f in page["failed"]] == ["2", "4"]
    assert "404" in page["failed"][0]["errors"][0]["message"]
    assert "422" in page["failed"][1]["errors"][0]["message"]
    assert page["next_cursor"]
    resume = body | {"cursor": page["next_cursor"]}
    assert client.post(path, json=resume | {"only": "fit"}).status_code == 422
    assert client.post(path, json=resume | {"cursor": "invalid"}).status_code == 422
    last = client.post(path, json=resume).json()
    assert last["updated"] == 1 and last["next_cursor"] is None
    assert [f["record"] for f in last["failed"]] == ["6"]
    assert sent == [1, 2, 3, 3, 4, 5, 6, 7]
    assert client.put(ROOT + "pipedrive", json=CREDS["pipedrive"]).is_success
    assert client.post(path, json=resume).status_code == 422


@pytest.mark.parametrize(
    "status, message", [(401, "refused"), (403, "refused"), (429, "request limit")]
)
def test_connection_refusal_is_not_a_row_error(
    client, team, monkeypatch, status, message
):
    monkeypatch.setattr(company_records.time, "sleep", lambda seconds: None)
    _, t, *_ = team
    assert client.put(ROOT + "pipedrive", json=CREDS["pipedrive"]).is_success

    def respond(method, *args, **kwargs):
        return pipe_fields() if method == "GET" else (status, {}, TOKEN.encode())

    monkeypatch.setattr(hooks, "request", respond)
    result = client.post(
        f"/v1/tables/{t}/push/pipedrive",
        json={"mapping": {"fit": CUSTOM}, "id_field": "count"},
    )
    assert (
        result.status_code == 502
        and message in result.text
        and TOKEN not in result.text
    )


def test_retry_cap_and_exhaustion(monkeypatch):
    waits = []
    monkeypatch.setattr(company_records.time, "sleep", waits.append)
    monkeypatch.setattr(
        hooks, "request", lambda *args, **kw: (429, {"Retry-After": "9999"}, b"")
    )
    failed = []
    # The limit holds for every company, so the second one is never tried.
    with pytest.raises(company_records.RequestError) as stopped:
        company_records.push(
            "pipedrive",
            CREDS["pipedrive"],
            {"42": {"name": "Acme"}, "43": {"name": "Bolt"}},
            {"name": crm_fields.Field("Name", "varchar")},
            failed,
        )
    assert stopped.value.status == 429 and waits == [5, 5] and not failed


def test_owner_fields_all_providers_and_sandbox(client, db, team, monkeypatch):
    wid, _, alice, bob = team
    monkeypatch.setattr(
        salesforce,
        "sign_in",
        lambda **kw: ("https://acme-dev.my.salesforce.com", "fake"),
    )
    for p in CREDS:
        assert client.put(ROOT + p, json=CREDS[p]).is_success
    save(client, "hubspot")
    save(client, "salesforce")
    _, member = account(db, "helper", role="member")
    access = client.post("/v1/access-keys", json={"name": "api"}).json()["token"]

    def respond(method, url, body, headers, **kwargs):
        assert not db.in_transaction()
        if "organizationFields?" in url:
            return pipe_fields()
        if "/companies/attributes?" in url:
            field = {
                "api_slug": "fit",
                "title": "Good fit",
                "type": "checkbox",
                "is_writable": True,
            }
            return response(
                {
                    "data": [
                        field,
                        field | {"api_slug": "secret", "is_writable": False},
                        field | {"api_slug": "old", "is_archived": True},
                    ]
                }
            )
        if url.endswith("/crm/v3/properties/companies"):
            field = {
                "name": "fit",
                "type": "bool",
                "label": "Good fit",
                "modificationMetadata": {"readOnlyValue": False},
            }
            return response(
                {
                    "results": [
                        field,
                        field | {"name": "old", "archived": True},
                        field
                        | {
                            "name": "secret",
                            "modificationMetadata": {"readOnlyValue": True},
                        },
                    ]
                }
            )
        if url.endswith("/services/oauth2/token"):
            assert method == "POST" and b"grant_type=client_credentials" in body
            return response({"access_token": "scoped"})
        assert (
            url.endswith("/sobjects/Account/describe")
            and headers["Authorization"] == "Bearer scoped"
        )
        field = {
            "name": "Fit__c",
            "label": "Good fit",
            "type": "boolean",
            "updateable": True,
        }
        return response(
            {"fields": [field, field | {"name": "Id", "updateable": False}]}
        )

    db.commit()
    monkeypatch.setattr(hooks, "request", respond)
    expected = {
        "pipedrive": (CUSTOM, "varchar"),
        "attio": ("fit", "checkbox"),
        "hubspot": ("fit", "bool"),
        "salesforce": ("Fit__c", "boolean"),
    }
    for provider, (key, kind) in expected.items():
        path = ROOT + provider + "/fields"
        assert client.get(path, headers=member).status_code == 403
        assert (
            client.get(path, headers={"Authorization": "Bearer " + access}).status_code
            == 403
        )
        assert client.get(path, headers=bob).status_code == 422
        assert client.get(path, headers=alice).json() == [
            {"key": key, "label": "Good fit", "type": kind}
        ]
    db.get(Workspace, wid).test_mode = True
    db.commit()
    monkeypatch.setattr(hooks, "request", lambda *a, **kw: pytest.fail("external call"))
    for p in expected:
        sample = client.get(ROOT + p + "/fields").json()
        assert sample and set(sample[0]) == {"key", "label", "type"}


def test_destination_types():
    assert crm_fields.Field("Enabled", "checkbox").convert("No") is False
    assert crm_fields.Field("Count", "double").convert("0") == 0
    assert crm_fields.Field("Note", "text").convert(42) == "42"
    assert (
        crm_fields.Field("Fit", "enum", [{"id": 8, "label": "Yes"}]).convert(True) == 8
    )
    with pytest.raises(ValueError):
        crm_fields.Field("Number", "double").convert("unknown")
