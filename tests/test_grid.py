from test_reasoning import setup
from test_research import run


def test_grid(client, db):
    t, *_ = setup(client)
    assert client.post("/csv/headers", json={"csv_text": 'Site,"A,B"\na,b'}).json() == [
        "Site",
        "A,B",
    ]
    run(client, db, t)
    assert client.get("/tables").json()[0]["id"] == t
    table = client.get(f"/tables/{t}").json()
    row = table["rows"][0]
    assert [c["value_type"] for c in table["columns"]] == ["number", "bool"]
    col = table["columns"][1]["id"]
    assert row["values"][str(col)] is True
    history = client.get(f"/tables/{t}/cells/{row['id']}/{col}").json()
    assert history[0]["current"] and history[0]["evidence"][0]["quote"] == "430"


def test_grid_shows_resumed_run(client):
    t, *_ = setup(client)
    path = f"/tables/{t}"
    limits = {"budget": 0, "cell_budget": 0}
    ids = []
    for _ in range(2):
        rid = client.post(path + "/runs", json=limits).json()["id"]
        ids.append(rid)
        assert client.post(f"/runs/{rid}/stop").is_success
    assert client.post(f"/runs/{ids[0]}/resume").is_success
    assert client.get(path).json()["run"]["id"] == ids[0]
