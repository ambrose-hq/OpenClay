from sqlalchemy import select
from test_reasoning import setup
from test_research import run
from test_workspaces import account

from shared.models import Row


def test_sharing_requires_two_owners_and_revokes(client, db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    a, alice = account(db, "source")
    b, bob = account(db, "target")
    _, other = account(db, "outsider")
    _, member = account(db, "member", role="member")
    client.headers.update(alice)
    t, fact, fit, _ = setup(client)
    run(client, db, t)
    row = db.scalar(select(Row.id).filter_by(table_id=t))
    assert client.put(
        "/v1/account-notes/example.org", json={"text": "internal"}
    ).is_success
    assert client.put(
        f"/v1/tables/{t}/cells/{row}/{fit['id']}/correction",
        json={"value": False, "reason": "private"},
    ).is_success
    root = "/v1/account-shares"
    body = {
        "table_id": t,
        "target_workspace_id": b,
        "row_ids": [row],
        "column_ids": [fact["id"], fit["id"]],
    }
    assert client.post(root, json=body, headers=member).status_code == 403
    assert client.post(root, json=body, headers=other).status_code == 404
    assert client.post(root, json={**body, "row_ids": [row + 1]}).status_code == 404
    assert client.post(root, json={**body, "target_workspace_id": a}).status_code == 422
    result = client.post(root, json=body)
    assert result.status_code == 201, result.text
    url = root + "/" + str(result.json()["id"])
    assert client.get(url, headers=bob).status_code == 404
    assert "example.org" not in client.get(root, headers=bob).text
    assert client.post(url + "/accept").status_code == 404
    assert client.post(url + "/accept", headers=member).status_code == 403
    assert client.post(url + "/accept", headers=other).status_code == 404
    assert client.post(url + "/accept", headers=bob).is_success
    response = client.get(url, headers=bob)
    assert response.headers["cache-control"] == "no-store"
    answers = response.json()["accounts"][0]["answers"]
    assert answers["employees"]["value"] == 430 and answers["employees"]["evidence"]
    assert answers["fit"]["value"] is False
    assert all(
        word not in response.text
        for word in (
            "internal",
            "private",
            "user_id",
            "cost",
            "prompt",
            "provider",
            "model",
            "threshold",
            '"count":',
        )
    )
    assert client.get(url, headers=other).status_code == 404
    assert client.get(f"/v1/tables/{t}", headers=bob).status_code == 404
    assert client.delete(url, headers=other).status_code == 404
    assert client.delete(url).is_success
    assert client.get(url, headers=bob).status_code == 404
    assert client.post(url + "/accept", headers=bob).status_code == 404
    record = client.get(root).json()[0]
    assert record["revoked_at"] and record["revoked_by"] and record["accepted_at"]
    assert client.get(root, headers=other).json() == []
    from shared.models import AccountShare

    assert db.scalar(select(AccountShare)).accounts == []


def test_deleting_source_withdraws_accepted_share(client, db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    _, alice = account(db, "origin")
    b, bob = account(db, "recipient")
    client.headers.update(alice)
    t, fact, *_ = setup(client)
    run(client, db, t)
    row = db.scalar(select(Row.id).filter_by(table_id=t))
    root = "/v1/account-shares"
    result = client.post(
        root,
        json={
            "table_id": t,
            "target_workspace_id": b,
            "row_ids": [row],
            "column_ids": [fact["id"]],
        },
    )
    url = root + "/" + str(result.json()["id"])
    assert client.post(url + "/accept", headers=bob).is_success
    assert client.delete(
        f"/v1/tables/{t}", params={"confirm": "Imported table"}
    ).is_success
    assert client.get(url, headers=bob).status_code == 404
    assert client.get(root).json()[0]["revoked_at"]


def test_recipient_can_decline_and_contacts_are_projected(client, db, monkeypatch):
    from test_contacts import add
    from test_research import imported

    from shared.models import Workspace

    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    a, alice = account(db, "origin")
    b, bob = account(db, "recipient")
    db.get(Workspace, a).test_mode = True
    db.commit()
    client.headers.update(alice)
    t = imported(client)
    col = add(client, t).json()["id"]
    run(client, db, t)
    row = db.scalar(select(Row.id).filter_by(table_id=t))
    root = "/v1/account-shares"
    body = {
        "table_id": t,
        "target_workspace_id": b,
        "row_ids": [row],
        "column_ids": [col],
    }
    grant = client.post(root, json=body).json()
    url = root + "/" + str(grant["id"])
    assert client.delete(url, headers=bob).is_success
    assert client.post(url + "/accept", headers=bob).status_code == 404
    grant = client.post(root, json=body).json()
    url = root + "/" + str(grant["id"])
    assert client.post(url + "/accept", headers=bob).is_success
    data = client.get(url, headers=bob).json()
    person = data["accounts"][0]["answers"]["sales"]["value"][0]
    assert person["email"].endswith(".invalid") and set(person) <= {
        "email",
        "name",
        "title",
        "confidence",
    }
    assert client.delete(url, headers=bob).is_success
    assert client.get(url, headers=bob).status_code == 404
