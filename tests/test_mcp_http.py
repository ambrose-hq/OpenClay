import json

import httpx
import pytest

pytest.importorskip("mcp")

from starlette.testclient import TestClient  # noqa: E402

from clients import actions, server  # noqa: E402

GOOD = "ock_test_good_token"
HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
    "Host": "localhost:8001",
}


@pytest.fixture
def api(monkeypatch):
    """A stand-in API that knows one token and records what reaches it."""
    seen = []

    def handle(request):
        seen.append((request.url.path, request.headers.get("authorization")))
        if request.headers.get("authorization") != "Bearer " + GOOD:
            return httpx.Response(401, json={"detail": "Invalid token"})
        if request.url.path == "/v1/me":
            return httpx.Response(200, json={"workspace_id": 7, "scopes": []})
        return httpx.Response(200, json={"id": 3, "status": "completed"})

    transport = httpx.MockTransport(handle)
    real = httpx.Client
    monkeypatch.setattr(
        actions.httpx, "Client", lambda **kw: real(transport=transport, **kw)
    )
    monkeypatch.setattr(actions, "token_source", actions.token_source)
    monkeypatch.setenv("OPENCLAY_MCP_URL", "https://mcp.example.test/mcp")
    monkeypatch.delenv("OPENCLAY_AUTH", raising=False)
    app = server.build(http=True, verifier=server.ApiTokens(transport)).streamable_http_app()
    with TestClient(app, base_url="http://localhost:8001") as client:
        yield client, seen


def rpc(client, method, params, token=GOOD):
    headers = dict(HEADERS, Authorization="Bearer " + token) if token else HEADERS
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    return client.post("/mcp", headers=headers, json=body)


def result(response):
    assert response.status_code == 200, response.text
    text = response.text
    if text.startswith("event:") or "data:" in text:
        text = next(line[5:] for line in text.splitlines() if line.startswith("data:"))
    return json.loads(text)["result"]


def init(client, token=GOOD):
    return rpc(
        client,
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
        token,
    )


def test_rejects_missing_and_unknown_tokens(api):
    client, _ = api
    for token in (None, "ock_wrong"):
        response = init(client, token)
        assert response.status_code == 401
        assert "resource_metadata" in response.headers["www-authenticate"]


def test_publishes_protected_resource_metadata(api):
    client, _ = api
    meta = client.get("/.well-known/oauth-protected-resource/mcp").json()
    assert meta["resource"] == "https://mcp.example.test/mcp"


def test_lists_tools_and_forwards_the_callers_token(api):
    client, seen = api
    assert result(init(client))["serverInfo"]["name"] == "OpenClay"
    names = {t["name"] for t in result(rpc(client, "tools/list", {}))["tools"]}
    assert {"run", "simulate", "apply", "export"} <= names
    call = result(rpc(client, "tools/call", {"name": "status", "arguments": {"run_id": 3}}))
    assert not call["isError"]
    assert ("/v1/runs/3", "Bearer " + GOOD) in seen


def test_auth_off_refuses_a_public_address(monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "off")
    monkeypatch.setenv("OPENCLAY_MCP_BIND", "0.0.0.0")
    with pytest.raises(SystemExit):
        server.build(http=True)


def test_cli_sends_token_from_environment(monkeypatch):
    seen = []
    transport = httpx.MockTransport(
        lambda r: seen.append(r.headers.get("authorization"))
        or httpx.Response(200, json={})
    )
    real = httpx.Client
    monkeypatch.setattr(actions.httpx, "Client", lambda **kw: real(transport=transport, **kw))
    monkeypatch.setenv("OPENCLAY_TOKEN", GOOD)
    actions.status(1)
    monkeypatch.delenv("OPENCLAY_TOKEN")
    actions.status(1)
    assert seen == ["Bearer " + GOOD, None]


def test_crm_tools_call_the_workspace_routes(api):
    client, seen = api
    init(client)
    names = {t["name"] for t in result(rpc(client, "tools/list", {}))["tools"]}
    assert {"push_hubspot", "push_salesforce", "notify_slack"} <= names
    calls = [
        ("push_hubspot", {"table_id": 4, "mapping": {"fit": "icp_fit"}}),
        ("push_salesforce", {"table_id": 4, "mapping": {"fit": "ICP_Fit__c"}}),
        ("notify_slack", {"table_id": 4, "only": "fit"}),
    ]
    for name, arguments in calls:
        call = result(rpc(client, "tools/call", {"name": name, "arguments": arguments}))
        assert not call["isError"]
    for path in ("push/hubspot", "push/salesforce", "notify/slack"):
        assert ("/v1/tables/4/" + path, "Bearer " + GOOD) in seen


def test_partner_tools_call_the_client_routes(api):
    client, seen = api
    init(client)
    calls = [
        ("create_client", {"name": "Acme", "monthly_cap": "50"}),
        ("list_clients", {}),
        ("set_client_cap", {"client_id": 9, "monthly_cap": "75"}),
        ("client_usage", {"client_id": 9, "month": "2027-01"}),
    ]
    for name, arguments in calls:
        call = result(rpc(client, "tools/call", {"name": name, "arguments": arguments}))
        assert not call["isError"]
    for path in ("/v1/clients", "/v1/clients/9", "/v1/clients/9/usage"):
        assert (path, "Bearer " + GOOD) in seen
    bad = {"client_id": 9, "month": "2027-01&format=csv"}
    assert result(rpc(client, "tools/call", {"name": "client_usage", "arguments": bad}))["isError"]


def test_test_mode_and_webhook_tools(api):
    client, seen = api
    init(client)
    calls = [
        ("set_test_mode", {"enabled": True}),
        ("add_webhook", {"url": "https://example.org/hook", "events": ["run.finished"]}),
        ("list_webhooks", {}),
    ]
    for name, arguments in calls:
        call = result(rpc(client, "tools/call", {"name": name, "arguments": arguments}))
        assert not call["isError"]
    assert ("/v1/settings", "Bearer " + GOOD) in seen
    assert ("/v1/webhooks", "Bearer " + GOOD) in seen


def test_cli_parses_booleans_and_lists(monkeypatch):
    from clients import __main__ as cli
    from clients import actions

    sent = []
    monkeypatch.setattr(actions, "request", lambda *a: sent.append(a) or {})
    cli.main(["set-test-mode", "--enabled", "false"])
    cli.main(["add-webhook", "--url", "https://example.org/h", "--events", '["run.finished"]'])
    assert sent[0] == ("PUT", "/settings", {"test_mode": False})
    assert sent[1][2]["events"] == ["run.finished"]


def test_blame_tools(api):
    client, seen = api
    init(client)
    args = {"table_id": 2, "before_run_id": 5, "after_run_id": 6, "column_id": 3}
    for name, arguments in [("list_runs", {"table_id": 2}), ("explain_change", args)]:
        call = result(rpc(client, "tools/call", {"name": name, "arguments": arguments}))
        assert not call["isError"]
    assert ("/v1/tables/2/runs", "Bearer " + GOOD) in seen
    assert ("/v1/tables/2/blame", "Bearer " + GOOD) in seen


def test_contact_and_company_list_tools(api):
    client, seen = api
    init(client)
    search = {"industry": "software", "employees_min": 20}
    calls = [
        ("find_contacts", {"table_id": 4, "name": "sales", "input_field": "domain", "role": "Head of Sales"}),
        ("preview_company_search", search),
        ("build_company_list", {"search": search, "preview_id": "p", "budget": "1"}),
    ]
    for name, arguments in calls:
        call = result(rpc(client, "tools/call", {"name": name, "arguments": arguments}))
        assert not call["isError"]
    for path in ("/v1/tables/4/contacts", "/v1/company-search/preview", "/v1/company-search"):
        assert (path, "Bearer " + GOOD) in seen


def test_company_preview_sends_only_given_filters(monkeypatch):
    from clients import actions

    sent = []
    monkeypatch.setattr(actions, "request", lambda *a: sent.append(a) or {})
    actions.preview_company_search(location="London")
    assert sent[0] == ("POST", "/company-search/preview", {"location": "London", "page": 1, "limit": 25})


def test_schedule_alert_and_recipe_tools(api):
    client, seen = api
    init(client)
    calls = [
        ("schedule_refresh", {"table_id": 4, "frequency": "daily", "budget": "1"}),
        ("cancel_schedule", {"table_id": 4}),
        ("list_alerts", {"table_id": 4}),
        ("list_recipes", {}),
        ("import_recipe", {"table_id": 4, "yaml_text": "version: 1"}),
        ("export_recipe", {"table_id": 4}),
    ]
    for name, arguments in calls:
        call = result(rpc(client, "tools/call", {"name": name, "arguments": arguments}))
        assert not call["isError"]
    for path in ("/v1/tables/4/schedule", "/v1/tables/4/alerts", "/v1/recipes", "/v1/tables/4/recipe"):
        assert (path, "Bearer " + GOOD) in seen


def test_recipe_export_returns_yaml_text(monkeypatch):
    import httpx

    from clients import actions

    def handler(request):
        if request.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(200, text="version: 1\n")

    real = httpx.Client
    monkeypatch.setattr(
        actions.httpx,
        "Client",
        lambda **kw: real(**{**kw, "transport": httpx.MockTransport(handler)}),
    )
    assert actions.export_recipe(3) == "version: 1\n"
    assert actions.cancel_schedule(3) == {}


def test_builder_tools(api):
    client, seen = api
    init(client)
    calls = [
        ("preview_table_from_goal", {"goal": "software companies hiring engineers"}),
        ("create_table_from_goal", {"goal": "software companies hiring engineers", "preview_id": "p"}),
    ]
    for name, arguments in calls:
        call = result(rpc(client, "tools/call", {"name": name, "arguments": arguments}))
        assert not call["isError"]
    for path in ("/v1/builder/preview", "/v1/builder"):
        assert (path, "Bearer " + GOOD) in seen


def test_clay_import_tools(api):
    client, seen = api
    init(client)
    for name in ("preview_clay_import", "import_clay"):
        args = {"csv_text": "Company Domain\nexample.org\n"}
        call = result(rpc(client, "tools/call", {"name": name, "arguments": args}))
        assert not call["isError"]
    for path in ("/v1/import/clay/preview", "/v1/import/clay"):
        assert (path, "Bearer " + GOOD) in seen


def test_correction_tools(api):
    client, seen = api
    init(client)
    calls = [
        ("correct_answer", {"table_id": 4, "row_id": 7, "column_id": 2, "value": 150, "reason": "Confirmed by phone"}),
        ("remove_correction", {"table_id": 4, "row_id": 7, "column_id": 2}),
        ("column_accuracy", {"table_id": 4}),
    ]
    for name, arguments in calls:
        call = result(rpc(client, "tools/call", {"name": name, "arguments": arguments}))
        assert not call["isError"]
    for path in ("/v1/tables/4/cells/7/2/correction", "/v1/tables/4/accuracy"):
        assert (path, "Bearer " + GOOD) in seen


def test_goal_preview_sends_model_options_only_when_asked(monkeypatch):
    from clients import actions

    sent = []
    monkeypatch.setattr(actions, "request", lambda *a: sent.append(a) or {})
    actions.preview_table_from_goal("fintechs")
    actions.preview_table_from_goal("fintechs", use_model=True, budget="0.05")
    assert sent[0][2] == {"goal": "fintechs"}
    assert sent[1][2] == {"goal": "fintechs", "use_model": True, "budget": "0.05"}


def test_similar_judgments_tool(api):
    client, seen = api
    init(client)
    call = result(rpc(client, "tools/call", {"name": "similar_judgments", "arguments": {"table_id": 4, "row_id": 7, "column_id": 2}}))
    assert not call["isError"]
    assert ("/v1/tables/4/cells/7/2/similar", "Bearer " + GOOD) in seen


def test_simulate_sends_target_only_when_given(monkeypatch):
    from clients import actions

    sent = []
    monkeypatch.setattr(actions, "request", lambda *a: sent.append(a) or {})
    actions.simulate(4, "fit", {"name": "fit", "formula": "employees >= 200"})
    actions.simulate(4, "fit", {"name": "fit", "formula": "employees >= 200"}, target_count=50)
    assert "target_count" not in sent[0][2]
    assert sent[1][2]["target_count"] == 50


def test_report_and_note_tools(api):
    client, seen = api
    init(client)
    calls = [
        ("publish_report", {"table_id": 4, "column_id": 2}),
        ("list_reports", {"table_id": 4}),
        ("revoke_report", {"table_id": 4, "report_id": 9}),
        ("save_account_note", {"domain": "example.org", "text": "Call in March"}),
        ("read_account_note", {"domain": "example.org"}),
        ("remove_account_note", {"domain": "example.org"}),
    ]
    for name, arguments in calls:
        call = result(rpc(client, "tools/call", {"name": name, "arguments": arguments}))
        assert not call["isError"]
    for path in ("/v1/tables/4/reports", "/v1/tables/4/reports/9", "/v1/account-notes/example.org"):
        assert (path, "Bearer " + GOOD) in seen


def test_note_domain_cannot_escape_its_path(monkeypatch):
    from clients import actions

    sent = []
    monkeypatch.setattr(actions, "request", lambda *a: sent.append(a) or {})
    actions.read_account_note("../tables/4")
    assert sent[0][1] == "/account-notes/..%2Ftables%2F4"


def test_account_share_tools(api):
    client, seen = api
    init(client)
    calls = [
        ("share_accounts", {"table_id": 4, "target_workspace_id": 8, "row_ids": [1], "column_ids": [2]}),
        ("list_account_shares", {}),
        ("accept_account_share", {"share_id": 5}),
        ("read_account_share", {"share_id": 5}),
        ("withdraw_account_share", {"share_id": 5}),
    ]
    for name, arguments in calls:
        call = result(rpc(client, "tools/call", {"name": name, "arguments": arguments}))
        assert not call["isError"]
    for path in ("/v1/account-shares", "/v1/account-shares/5/accept", "/v1/account-shares/5"):
        assert (path, "Bearer " + GOOD) in seen
