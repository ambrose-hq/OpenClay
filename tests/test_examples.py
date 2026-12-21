"""Generate an API walkthrough by executing the demo under test isolation."""

import json
import os
from pathlib import Path

from sqlalchemy import select
from test_workspaces import account

from shared.models import Job, Workspace
from shared.workspaces import workspace_scope
from worker.engine import evaluate, process_job


def test_generate_examples(client, db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    wid, owner = account(db, "suppliers-demo")
    db.get(Workspace, wid).test_mode = True
    db.commit()
    client.headers.update(owner)
    examples = {}

    def call(name, method, path, body=None):
        path = "/v1" + path
        response = client.request(method, path, json=body)
        assert response.is_success, (name, response.text)
        data = response.json() if response.content else None
        examples[name] = {
            "request": {"method": method, "path": path, "body": body},
            "response": {"status": response.status_code, "body": data},
        }
        return data

    def finish(rid):
        with workspace_scope(db, wid):
            while job := db.scalar(
                select(Job).filter_by(run_id=rid, status="pending").order_by(Job.id)
            ):
                process_job(db, job, evaluate)
            db.commit()

    call(
        "create-table",
        "POST",
        "/tables",
        {"name": "Backlog", "row_key_field": "domain", "key_type": "domain"},
    )
    upload = {
        "name": "Regional suppliers",
        "csv_text": "Domain,Count\nnorth.example,430\nsouth.example,150",
        "mapping": {"Domain": "domain", "Count": "count"},
        "row_key_field": "domain",
    }
    t = call("import", "POST", "/tables/import", upload)["table_id"]
    table = f"/tables/{t}"
    call("tables", "GET", "/tables")
    col = call(
        "research",
        "POST",
        table + "/research",
        {
            "name": "employees",
            "input_field": "count",
            "source": "input",
            "prompt": "Employee count",
        },
    )["id"]
    fit = call(
        "reasoning",
        "POST",
        table + "/reasoning",
        {"name": "fit", "formula": "employees >= 200"},
    )["id"]
    call(
        "contacts",
        "POST",
        table + "/contacts",
        {"name": "contacts", "input_field": "domain", "role": "Head of Sales"},
    )
    limits = {"budget": "0", "cell_budget": "0"}
    rid = call("start-run", "POST", table + "/runs", limits)["id"]
    finish(rid)
    assert call("run", "GET", f"/runs/{rid}")["status"] == "completed"
    call("runs", "GET", table + "/runs")
    grid = call("grid", "GET", table)
    row = grid["rows"][0]["id"]
    cell = table + f"/cells/{row}/{col}"
    call(
        "correct",
        "PUT",
        cell + "/correction",
        {"value": 420, "reason": "Supplier confirmed the count"},
    )
    call("history", "GET", cell)
    call("accuracy", "GET", table + "/accuracy")
    call("restore", "DELETE", cell + "/correction")
    s = call(
        "simulate",
        "POST",
        table + "/simulate",
        {
            "name": "Broader list",
            "criterion": {"name": "fit", "formula": "employees >= 175"},
            "target_count": 2,
        },
    )
    assert s["summary"]["options"][0]["value"] == 150
    path = "/scenarios/" + str(s["id"])
    call("scenario", "GET", path)
    call("apply", "POST", path + "/apply", {})
    call("undo", "POST", path + "/undo")
    call("similar", "GET", table + f"/cells/{row}/{fit}/similar")
    call("schedule", "PUT", table + "/schedule", {**limits, "frequency": "weekly"})
    call("read-schedule", "GET", table + "/schedule")
    call("cancel", "DELETE", table + "/schedule")
    note = "/account-notes/north.example"
    call("save-note", "PUT", note, {"text": "Arrange follow-up in March."})
    call("read-note", "GET", note)
    call("remove-note", "DELETE", note)
    assert len(examples) == 25
    if os.getenv("OPENCLAY_WRITE_EXAMPLES") == "1":
        folder = Path("docs/examples")
        folder.mkdir(parents=True, exist_ok=True)
        for key, payload in examples.items():
            (folder / (key + ".json")).write_text(json.dumps(payload, indent=2) + "\n")
