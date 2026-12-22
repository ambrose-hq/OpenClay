from sqlalchemy import select
from test_research import imported
from test_workspaces import account


def test_notes_are_explicit_and_workspace_scoped(client, db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    _, alice = account(db, "alice")
    _, bob = account(db, "bob")
    client.headers.update(alice)
    t = imported(client)
    other = client.post(
        "/v1/import/clay",
        json={"csv_text": "Company Domain,Contact\nhttps://www.example.org/home,A"},
    ).json()["table_id"]
    url = "/v1/account-notes/example.org"
    assert client.get(url).status_code == 404
    assert client.put(
        "/v1/account-notes/WWW.EXAMPLE.ORG", json={"text": "Call in March"}
    ).is_success
    assert client.get(url, headers=bob).status_code == 404
    assert client.get(url).json()["text"] == "Call in March"
    for i in (t, other):
        root = f"/v1/tables/{i}"
        row = client.get(root).json()["rows"][0]
        assert (row["domain"], row["account_note"]) == ("example.org", "Call in March")
        assert "Call in March" not in client.get(root + "/export").text
    assert client.delete(url, headers=bob).status_code == 404
    assert client.delete(url).status_code == 204
    from shared.models import AccountNote

    assert not db.scalar(select(AccountNote))
    assert client.get(f"/v1/tables/{t}").json()["rows"][0]["account_note"] is None
