from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from test_reasoning import setup
from test_research import run
from test_workspaces import account


def test_report_grant_scope_redaction_and_revocation(client, db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    _, owner = account(db, "agency")
    _, outsider = account(db, "other")
    client.headers.update(owner)
    t, _, fit, _ = setup(client)
    run(client, db, t)
    root = f"/v1/tables/{t}/reports"
    body = {"column_id": fit["id"], "expires_in_hours": 1}
    assert client.post(root, headers=outsider, json=body).status_code == 404
    issued = client.post(root, json=body)
    assert issued.status_code == 201, issued.text
    from shared.models import ClientReport

    grant = issued.json()
    token = grant["link"].split("#")[1]
    saved = db.scalar(select(ClientReport))
    assert token not in str(vars(saved))
    path = "/v1/reports/read"
    assert client.post(path, json={"token": "wrong"}).status_code == 404
    client.headers.clear()
    response = client.post(path, json={"token": token})
    assert response.is_success and response.headers["cache-control"] == "no-store"
    item = response.json()["accounts"][0]
    assert item["domain"] == "example.org" and item["reason"] and item["sources"]
    assert set(item) == {"domain", "reason", "sources"}
    assert all(
        secret not in response.text
        for secret in (
            "prompt",
            "provider",
            "user_id",
            "model",
            "cost",
            "@",
            "threshold",
        )
    )
    link = root + "/" + str(grant["id"])
    assert client.delete(link, headers=outsider).status_code == 404
    assert client.delete(link, headers=owner).is_success
    assert client.post(path, json={"token": token}).status_code == 404
    second = client.post(root, headers=owner, json=body).json()
    db.get(ClientReport, second["id"]).expires_at = datetime.now(UTC) - timedelta(
        seconds=1
    )
    db.commit()
    assert (
        client.post(path, json={"token": second["link"].split("#")[1]}).status_code
        == 404
    )


def test_rejected_proof_is_marked_and_kept_out_of_reports(client, db, monkeypatch):
    from test_research import add, imported

    from shared.models import Row, Workspace

    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    wid, owner = account(db, "agency")
    db.get(Workspace, wid).test_mode = True
    db.commit()
    client.headers.update(owner)
    verdict = {"flagged": True, "reason": "The quote is about something else."}
    monkeypatch.setattr("worker.research.check_quote", lambda *_, **__: verdict)
    t = imported(client)
    fact = add(client, t, checker=True).json()["id"]
    fit = client.post(
        f"/tables/{t}/reasoning", json={"name": "fit", "formula": "employees >= 0"}
    ).json()["id"]
    assert run(client, db, t)["done"] == 2
    row = db.scalar(select(Row.id).filter_by(table_id=t))

    def weak(query=""):
        (item,) = client.get(f"/v1/tables/{t}{query}").json()["rows"]
        assert item["values"][str(fit)] is True
        return sorted(item["weak"])

    def report():
        made = client.post(f"/v1/tables/{t}/reports", json={"column_id": fit}).json()
        return made["count"], made["left_out"]

    assert weak() == weak("?limit=1") == sorted([fact, fit])
    assert report() == (0, 1)
    # A person's own answer needs no quote, and neither does a rule built on it.
    path = f"/v1/tables/{t}/cells/{row}/{fact}/correction"
    assert client.put(path, json={"value": 10}).is_success
    assert run(client, db, t)["done"] == 1
    assert weak() == []
    assert report() == (1, 0)
