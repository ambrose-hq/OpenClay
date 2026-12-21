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
