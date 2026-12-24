"""Run the actual CLI and MCP tools against the same FastAPI app and database."""

import asyncio
import json
from contextlib import nullcontext
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select
from test_access import people as people  # noqa: PLC0414
from test_ask import model as model  # noqa: PLC0414
from test_research import add
from test_workspace_integrations import save

from clients import actions
from clients.__main__ import main
from integrations import hubspot
from shared.models import Event, Run
from worker.engine import work_one


@pytest.fixture(params=["cli", "mcp"])
def invoke(request, client, monkeypatch, capsys):
    # Keep URL, method, serialization and response handling in the real client.
    monkeypatch.setattr(
        actions,
        "httpx",
        SimpleNamespace(
            Client=lambda **kw: nullcontext(client), HTTPError=httpx.HTTPError
        ),
    )
    if request.param == "cli":

        def call(name, /, **kwargs):
            argv = ["--json", name.replace("_", "-")]
            for key, value in kwargs.items():
                argv.extend(
                    [
                        "--" + key.replace("_", "-"),
                        value if isinstance(value, str) else json.dumps(value),
                    ]
                )
            try:
                main(argv)
            except SystemExit as exc:
                raise ValueError(capsys.readouterr().err) from exc
            return json.loads(capsys.readouterr().out)
    else:
        pytest.importorskip("mcp")
        from mcp.server.fastmcp.exceptions import ToolError

        from clients.server import build

        server = build()

        def call(name, /, **kwargs):
            try:
                content = asyncio.run(server.call_tool(name, kwargs))
            except ToolError as exc:
                raise ValueError(str(exc)) from exc
            values = [json.loads(block.text) for block in content]
            if name.startswith("list_") or name == "find_duplicates":
                return values
            return values[0]

    return call


@pytest.fixture
def table(client):
    return client.post(
        "/v1/tables/import",
        json={
            "csv_text": "Domain,City,Size\na.org,A&B,10\nb.org,A&B,100\nc.org,Paris,20\n",
            "mapping": {"Domain": "domain", "City": "city", "Size": "staff"},
            "row_key_field": "domain",
        },
    ).json()["table_id"]


def test_ask_views_and_run_choices(invoke, table, client, db, model):
    model.answers.append({"answer": "count"})
    answer = invoke(
        "ask_table",
        table_id=table,
        question="How many?",
        budget="0.05",
        provider="openai",
        model="m",
        earlier=[{"question": "List rows", "plan": {"answer": "list"}}],
    )
    assert answer["matched"] == 3 and answer["plan"]["answer"] == "count"
    col = add(client, table, source="input", input_field="staff").json()["id"]
    filters = [{"field": "city", "op": "eq", "value": "A&B"}]
    query = {
        "filters": filters,
        "sort": [{"field": "staff", "numeric": True, "direction": "desc"}],
    }
    rows = invoke("read_table", table_id=table, **query)["rows"]
    assert [r["inputs"]["staff"] for r in rows] == ["100", "10"]
    view = invoke("save_view", table_id=table, name="Active", **query)["id"]
    invoke("save_view", table_id=table, name="Renamed", view_id=view, **query)
    assert invoke("list_views", table_id=table)[0]["name"] == "Renamed"
    assert (
        invoke("read_table", table_id=table, view_id=view, limit=1, offset=1)["rows"]
        == rows[1:]
    )
    invoke("delete_view", table_id=table, view_id=view)
    assert invoke("list_views", table_id=table) == []
    selection = {
        "table_id": table,
        "first": 1,
        "row_ids": [r["id"] for r in rows],
        "column_ids": [col],
        "only": "blank",
        "run_if": filters,
    }
    estimate = invoke("estimate_run", **selection)
    assert (
        estimate["cells"] == estimate["rows"] == 1
        and float(estimate["estimated_cost"]) == 0
    )
    assert db.scalar(select(Run)) is None
    queued = invoke("run", **selection, budget="0", cell_budget="0")
    assert queued["total"] == 1
    while work_one(db):
        pass
    # "first" applies after "blank", so a second run fills the remaining row.
    remaining = invoke("estimate_run", **selection)
    assert remaining["cells"] == 1
    second = invoke("run", **selection)
    assert second["total"] == 1
    while work_one(db):
        pass
    assert invoke("estimate_run", **selection)["cells"] == 0
    assert invoke("estimate_run", table_id=table, only="failed")["cells"] == 0


def test_groups_and_columns(invoke, table, client):
    col = add(client, table, source="input", input_field="staff").json()["id"]
    group = invoke("save_column_group", table_id=table, name="Sizes", column_ids=[col])
    assert invoke("list_column_groups", limit=1) == [group] and group["fields"] == [
        "staff"
    ]
    target = invoke("create_table", name="New", row_key_field="count")["table_id"]
    installed = invoke(
        "install_column_group",
        table_id=target,
        group_id=group["id"],
        mapping={"staff": "count"},
    )
    invoke("delete_column_group", group_id=group["id"])
    assert invoke("list_column_groups") == []
    cid = installed["columns"][0]["id"]
    add(client, target, name="second", source="input", input_field="count")
    ref = {"table_id": target, "column_id": cid}
    assert (
        invoke("update_column", **ref, name="size", hidden=True, position=1)["position"]
        == 1
    )
    assert invoke("update_column", **ref, hidden=False, position=0)["hidden"] is False
    assert invoke("column_dependencies", **ref)["columns"] == []
    with pytest.raises(ValueError, match="409"):
        invoke("delete_column", **ref, confirm="employees")
    assert len(invoke("read_table", table_id=target)["columns"]) == 2
    invoke("delete_column", **ref, confirm="size")
    assert len(invoke("read_table", table_id=target)["columns"]) == 1


def test_rows_require_fresh_approval_and_confirmation(invoke, table):
    group = invoke("find_duplicates", table_id=table, field="city", match="text")[0]
    ids = group["row_ids"]
    choice = {"table_id": table, "row_ids": ids, "field": "city", "keep_id": ids[0]}
    preview = invoke("preview_row_merge", **choice)
    assert preview["remove_ids"] == ids[1:]
    invoke(
        "edit_row", table_id=table, row_id=ids[0], inputs={"staff": "20"}, tags=["west"]
    )
    with pytest.raises(ValueError, match="409"):
        invoke("merge_rows", **choice, approval=preview["approval"])
    fresh = invoke("preview_row_merge", **choice)
    assert fresh["tags"] == ["west"]
    assert invoke("merge_rows", **choice, approval=fresh["approval"])["deleted"] == 1
    with pytest.raises(ValueError, match="Confirm"):
        invoke("delete_rows", table_id=table, row_ids=[ids[0]], confirm=False)
    assert len(invoke("read_table", table_id=table)["rows"]) == 2
    assert (
        invoke("delete_rows", table_id=table, row_ids=[ids[0]], confirm=True)["deleted"]
        == 1
    )


def test_signals(invoke, table, db, client):
    col = add(client, table, source="pdl").json()["id"]
    signals = [{"column_id": col, "kind": "funding"}]
    schedule = invoke(
        "schedule_refresh",
        table_id=table,
        frequency="weekly",
        budget="1",
        cell_budget="0.1",
        signals=signals,
    )
    assert schedule["signals"] == signals
    for kind in ("news", "funding"):
        db.add(
            Event(
                workspace_id=1,
                type="alert.raised",
                payload={
                    "table_id": table,
                    "signal": kind,
                    "previous_result": 1,
                    "current_result": 2,
                },
            )
        )
    db.commit()
    assert [
        a["signal"] for a in invoke("list_alerts", table_id=table, signal="funding")
    ] == ["funding"]


def test_crm_import_uses_owner_access_and_continues_batches(
    invoke, client, people, monkeypatch
):
    client.headers.update(people["owner"])
    save(client, "hubspot")
    calls = []

    def respond(req):
        assert req.method == "GET"
        after = int(req.url.params.get("after", 0))
        calls.append(after)
        body = {
            "results": [{"id": str(after), "properties": {"name": f"Company {after}"}}]
        }
        if after < 50:
            body["paging"] = {"next": {"after": str(after + 1)}}
        return httpx.Response(200, json=body)

    make = hubspot.HubSpot
    monkeypatch.setattr(
        hubspot,
        "HubSpot",
        lambda token: make(token, transport=httpx.MockTransport(respond)),
    )
    for role in ("member", "member key"):
        client.headers.update(people[role])
        with pytest.raises(ValueError, match="403"):
            invoke("import_crm", provider="hubspot")
    client.headers.update(people["owner key"])
    assert client.get("/v1/integrations").status_code == 403
    result = invoke("import_crm", provider="hubspot", name="Companies")
    assert (
        calls == list(range(51))
        and result["inserted"] == 51
        and result["next_cursor"] is None
    )
    assert (
        invoke("import_crm", provider="hubspot", table_id=result["table_id"])[
            "inserted"
        ]
        == 0
    )
