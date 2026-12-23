from sqlalchemy import select
from test_research import imported
from test_workspaces import account


def test_large_grid_keeps_workspace_notes(client, db):
    from types import SimpleNamespace

    from api.notes import add_notes

    table = SimpleNamespace(key_type="domain", row_key_field="domain")
    rows = {i: {"inputs": {"domain": f"c{i}.example"}} for i in range(5001)}
    add_notes(db, table, rows)
    assert all(row["account_note"] is None for row in rows.values())
    for i in (0, 5000):
        assert client.put(
            f"/v1/account-notes/c{i}.example", json={"text": str(i)}
        ).is_success
    add_notes(db, table, rows)
    assert rows[0]["account_note"] == "0" and rows[5000]["account_note"] == "5000"
    assert rows[100]["account_note"] is None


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
